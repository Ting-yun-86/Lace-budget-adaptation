"""Offline checks of the M3 terminal record, independent of the OS runner."""
from pathlib import Path
import tempfile
import unittest

from src.m1 import Executor, Unresolved
from src.m2 import Surrogates
from src.m3_metrics import feedback, replay
from src.m3_runner import Runner
from test_m2 import Backend


class Policy:
    response = ({"type": "STOP", "reason": "strategy_stop"}, {})
    proposals = []

    def initialize(self, *args):
        return {}

    def step(self, *args):
        return self.response

    def finalize(self, *args):
        if isinstance(self.proposals, Exception):
            raise self.proposals
        return self.proposals


class TerminalTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.backend = Backend()

    def open_run(self, name, resume=False):
        e = Executor(self.root / name, self.backend, dict(F=21, M=100, E=100))
        self.addCleanup(e.close)
        s = Surrogates(e, 101)
        if not resume:
            e.initialize([[i / 20] for i in range(20)])
        return e, s, Runner(e, s, {"fixture": "terminal"}, 101)

    def assert_no_score(self, e, s):
        timeline = replay(e)
        self.assertFalse(timeline["completed"])
        self.assertIsNone(timeline["final_hv"])
        self.assertEqual(timeline["checkpoints"], [])
        for arm in ("F0", "F1"):
            with self.assertRaisesRegex(Unresolved, "feedback_requires_completed_run"):
                feedback(e, s, arm)
            with self.assertRaisesRegex(Unresolved, "managed_feedback_requires_replay"):
                s.feedback(arm, 99.)
        self.assertEqual(e.db.execute("SELECT COUNT(*) FROM m2_feedback").fetchone()[0], 0)

    def test_termination_needs_seal_even_after_restart(self):
        for mode in ("stop", "clip"):
            with self.subTest(mode=mode):
                e, s, r = self.open_run(mode)
                policy = Policy()
                if mode == "clip":
                    policy.response = ({"type": "EVALUATE", "group": "F", "points": [[.21], [.22]]}, {})
                r.initialize(policy)
                self.assertFalse(r.step(policy))
                self.assertEqual(e.get("status"), "stopped" if mode == "stop" else "budget_terminated")
                self.assertGreater(replay(e)["events"][-1]["HV"], 0)
                self.assert_no_score(e, s)
                calls = self.backend.calls
                e.close()
                e, s, r = self.open_run(mode, resume=True)
                self.assert_no_score(e, s)
                result = r.run(policy)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(r.run(policy), result)
                self.assertEqual(self.backend.calls, calls)
                self.assertEqual(feedback(e, s, "F0"), {"final_hv": result["raw_hv"]})
                self.assertEqual(e.db.execute("SELECT COUNT(*) FROM m3_attempts").fetchone()[0], 2)

    def test_faults_keep_audit_history_but_cannot_export(self):
        cases = [
            (["point_999999"], "algorithm_failed", 0),
            ([[]], "algorithm_failed", 0),
            (Unresolved("lost_finalize"), "unresolved", None),
            (ValueError("checkpoint_integrity"), "implementation_error", None),
        ]
        for i, (proposals, state, utility) in enumerate(cases):
            with self.subTest(state=state, case=i):
                e, s, r = self.open_run(str(i))
                before = e.accounting()
                policy = Policy()
                policy.proposals = proposals
                result = r.run(policy)
                self.assertEqual((result["status"], result["U"]), (state, utility))
                self.assertIsNone(result["raw_hv"])
                self.assertGreater(replay(e)["events"][-1]["HV"], 0)
                self.assert_no_score(e, s)
                e.close()
                e, s, r = self.open_run(str(i), resume=True)
                self.assertEqual(r.run(Policy()), result)
                with self.assertRaisesRegex(Unresolved, "terminal_fault"):
                    r.finalize(Policy())
                self.assertEqual(e.accounting(), before)
                self.assert_no_score(e, s)

    def test_empty_archive_is_a_valid_zero(self):
        self.backend.constant = 1.
        e, s, r = self.open_run("empty")
        self.assertEqual(r.run(Policy())["status"], "completed")
        self.assertTrue(replay(e)["completed"])
        with self.assertRaisesRegex(Unresolved, "managed_feedback_requires_replay"):
            s.feedback("F0", 99.)
        self.assertEqual(feedback(e, s, "F0"), {"final_hv": 0.})

    def test_inconsistent_seals_and_foreign_feedback_are_rejected(self):
        e, s, r = self.open_run("one")
        result = r.run(Policy())
        other, service, _ = self.open_run("two")
        with self.assertRaisesRegex(ValueError, "runner_service_mismatch"):
            Runner(e, service, {"fixture": "terminal"}, 101)
        with self.assertRaisesRegex(ValueError, "feedback_run_mismatch"):
            feedback(e, service, "F0")
        self.assertEqual(other.db.execute("SELECT COUNT(*) FROM m2_feedback").fetchone()[0], 0)
        cp = r.get("checkpoint")
        cases = [
            ("result", dict(result, raw_hv=0.), "result"),
            ("result", dict(result, accounting={}), "cost"),
            ("checkpoint", dict(cp, identity={}), "identity"),
            ("checkpoint", dict(cp, terminal_binding="other"), "binding"),
            ("policy_binding", "other", "binding"),
        ]
        for key, changed, reason in cases:
            with self.subTest(key=key, mismatch=reason):
                original = r.get(key)
                with e.db:
                    r.put(key, changed)
                with self.assertRaisesRegex(ValueError, f"terminal_{reason}_mismatch"):
                    feedback(e, s, "F0")
                with e.db:
                    r.put(key, original)
        self.assertEqual(e.db.execute("SELECT COUNT(*) FROM m2_feedback").fetchone()[0], 0)

    def test_invalid_commands_are_durable_candidate_failures(self):
        cases = [({"type": kind}, {}) for kind in ([], {}, None, "unknown")]
        cases += [({"type": "STOP", "reason": []}, {}), None, []]
        for i, response in enumerate(cases):
            with self.subTest(response=response):
                e, s, r = self.open_run(str(i))
                policy = Policy()
                policy.response = response
                calls = self.backend.calls
                before = e.accounting()
                result = r.run(policy)
                self.assertEqual((result["status"], result["U"]), ("algorithm_failed", 0))
                self.assertEqual(r.get("fault"), result)
                self.assert_no_score(e, s)
                e.close()
                e, s, r = self.open_run(str(i), resume=True)
                self.assertEqual(r.run(Policy()), result)
                with self.assertRaisesRegex(Unresolved, "terminal_fault"):
                    r.step(Policy())
                self.assertEqual(self.backend.calls, calls)
                self.assertEqual(e.accounting(), before)

    def test_trusted_type_error_is_not_turned_into_a_failed_candidate(self):
        class BrokenFixture(Policy):
            def step(self, *args):
                raise TypeError("trusted fixture fault")

        e, s, r = self.open_run("trusted")
        result = r.run(BrokenFixture())
        self.assertEqual(result["status"], "unresolved")
        self.assertIsNone(result["U"])
        self.assertEqual(r.get("fault"), result)
        self.assert_no_score(e, s)
