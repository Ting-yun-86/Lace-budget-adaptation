"""Synthetic gate records, no benchmark, optimization or model calls."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from design.pilot_gate import evaluate_pilot, evaluate_rehearsal


def config():
    return {
        "PIL": dict(tasks=32, problems=["a", "b"], seeds=[11, 12, 13, 14],
                    arms={"G00": [], "G10": [], "G01": [], "G11": []},
                    schedule=dict(initial_full=20, rounds=20, F_by_source=[45, 67, 67],
                                  M=74, E_release=14, carry_over=True),
                    gate=dict(arm="G00", all_records_resolved=True, raw_reference=[2, 2],
                              min_qualifying_problems=1, min_qualifying_seeds_within_same_problem=2,
                              min_strict_rounds_per_seed=4, shadow_E="adaptive",
                              min_shadow_switch_rounds_per_qualifying_seed=1,
                              min_qualifying_seeds_with_HV_gain=1,
                              gain_if="terminal_raw_HV > initial_raw_HV")),
        "rehearsal": dict(slots_per_arm=8, common_starts=2, generations=3,
                          proposals_per_generation=2, edits_per_slot=1, problems=["a", "b"],
                          min_new_rules_changing_selection_per_arm=1,
                          comparison="child_vs_parent_on_identical_development_snapshot",
                          dev_seeds=[21, 22], mock_validation_seeds=[31, 32], mock_test_seeds=[41, 42])
    }


def digest(i):
    return f"{i:064x}"


def cell(p, s, g, *, choices=0, gain=False, switch=True):
    # Four rounds with surplus, then a zero-arrival round consumes the backlog.
    pool, paid, rows = [], 0, []
    for t in range(1, 21):
        first = 21 + (t-1)*179
        arrivals = list(range(first, first+15)) if t <= choices else []
        pool.extend(arrivals)
        k = min(len(pool), 14*t-paid)
        row = dict(t=t, m_pass=arrivals, e_selected=pool[:k], raw_hv=0.3 if gain else 0.2)
        if g == "G00":
            row["shadow_e"] = pool[1:k+1] if switch and t == 1 and k < len(pool) else pool[:k]
        rows.append(row)
        pool, paid = pool[k:], paid+k
    return dict(problem=p, seed=s, group=g, status="completed", replay_verified=True,
                initial_design=digest(s), initial_hv=0.2, rounds=rows)


def panel():
    return [cell(p, s, g, choices=4 if p == "a" and s in (11, 12) else 0,
                 gain=p == "a" and s == 11)
            for p in ("a", "b") for s in (11, 12, 13, 14)
            for g in ("G00", "G10", "G01", "G11")]


def arm(name):
    slots = [dict(slot=i, parent=digest(i-1), child=digest(i+1),
                  status="accepted", probe=None) for i in range(1, 7)]
    slots[0]["probe"] = dict(problem="a", seed=21, t=1, stage="E", pool=list(range(21, 36)),
                             parent_ids=list(range(21, 35)), child_ids=list(range(22, 36)))
    return dict(arm=name, status="completed", ledger_verified=True, isolation_verified=True,
                starts=[digest(0), digest(1)], delivered=digest(7), slots=slots)


class PilotTests(unittest.TestCase):
    def test_complete_panel_and_config_path(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "protocol.json"
            path.write_text(json.dumps(config()), encoding="utf8")
            report = evaluate_pilot(panel()[::-1], path)
            self.assertTrue(report["passed"])
            self.assertFalse(report["dispatch_enabled"])
            self.assertEqual(report["by_problem"]["a"]["gain_seeds"], [11])
            self.assertEqual(report["by_problem"]["a"]["qualifying_seeds"], [11, 12])
            path.write_text('{"PIL": {}, "PIL": {}}', encoding="utf8")
            self.assertRaises(ValueError, evaluate_pilot, panel(), path)

    def test_only_gain_on_a_qualifying_seed_counts(self):
        cells = panel()
        cells[0] = cell("a", 11, "G00", choices=4)
        # Positive initialization, positive gain in G10 and gain in another
        # problem's sole qualifying seed must not lend evidence to G00 in a.
        cells[16] = cell("b", 11, "G00", choices=4, gain=True)
        cells[8] = cell("a", 13, "G00", choices=3, gain=True)
        self.assertFalse(evaluate_pilot(cells, config())["passed"])

    def test_thresholds_and_shadow_order(self):
        for key in ("min_qualifying_problems", "min_qualifying_seeds_within_same_problem",
                    "min_strict_rounds_per_seed", "min_shadow_switch_rounds_per_qualifying_seed",
                    "min_qualifying_seeds_with_HV_gain"):
            cfg = config()
            gate = cfg["PIL"]["gate"]
            gate[key] = gate.get(key, 1) + 1
            with self.subTest(key=key):
                self.assertFalse(evaluate_pilot(panel(), cfg)["passed"])
        cells = panel()
        first = cells[4]["rounds"][0]
        first["shadow_e"] = first["e_selected"][::-1]
        self.assertFalse(evaluate_pilot(cells, config())["passed"])

    def test_bad_cell_identity_or_status_is_not_an_outcome(self):
        self.assertRaises(ValueError, evaluate_pilot, panel()[:-1], config())
        for patch in (dict(group="G01"), dict(status="unknown"), dict(replay_verified=False),
                      dict(seed=11.0), dict(initial_design=digest(50)), dict(initial_hv=0.15)):
            cells = panel()
            cells[0].update(patch)
            with self.subTest(patch=patch):
                self.assertRaises(ValueError, evaluate_pilot, cells, config())

    def test_bad_round_or_invented_purchase(self):
        for pos, patch in ((0, dict(t=True)), (1, dict(t=1)), (0, dict(m_pass=[20])),
                           (0, dict(e_selected=[])), (0, dict(shadow_e=[21]*14)),
                           (0, dict(shadow_e=list(range(23, 37)))), (1, dict(m_pass=[21])),
                           (1, dict(raw_hv=0.2)), (19, dict(raw_hv=0.4)),
                           (0, dict(raw_hv=float("nan")))):
            cells = panel()
            cells[0]["rounds"][pos].update(patch)
            with self.subTest(pos=pos, patch=patch):
                self.assertRaises(ValueError, evaluate_pilot, cells, config())


class RehearsalTests(unittest.TestCase):
    def test_two_arms_and_public_winner(self):
        a, b = arm("gpt"), arm("mutation")
        b["slots"][0]["probe"] = dict(problem="a", seed=21, t=1, stage="M",
            pool=list(range(21, 200)), parent_ids=list(range(21, 95)), child_ids=list(range(22, 96)))
        b["delivered"] = digest(0)
        b["slots"][5].update(status="duplicate", child=digest(0))
        b["slots"][4].update(status="invalid", child=None)
        report = evaluate_rehearsal([a,b], config())
        self.assertTrue(report["passed"])
        self.assertTrue(report["by_arm"]["mutation"]["delivered_start"])
        self.assertFalse(report["dispatch_enabled"])

    def test_one_arm_or_reordering_is_insufficient(self):
        for i in (0,1):
            arms = [arm("gpt"),arm("mutation")]
            probe = arms[i]["slots"][0]["probe"]
            probe["child_ids"] = probe["parent_ids"][::-1]
            self.assertFalse(evaluate_rehearsal(arms, config())["passed"])

    def test_missing_unresolved_and_cross_generation(self):
        self.assertRaises(ValueError, evaluate_rehearsal, [arm("gpt")], config())
        for patch in (dict(arm="mutation"), dict(delivered=digest(99)), dict(status="pending"),
                      dict(ledger_verified=1), dict(isolation_verified=False)):
            a = arm("gpt")
            a.update(patch)
            with self.subTest(patch=patch):
                self.assertRaises(ValueError, evaluate_rehearsal, [a,arm("mutation")], config())
        for patch in (dict(status="unknown"), dict(slot=1), dict(child=digest(0)),
                      dict(parent=digest(0)), dict(parent=digest(2))):
            a = arm("gpt")
            a["slots"][1].update(patch)
            with self.subTest(patch=patch):
                self.assertRaises(ValueError, evaluate_rehearsal, [a,arm("mutation")], config())

    def test_reject_non_development_probe_or_mismatched_selection(self):
        for patch in (dict(seed=31), dict(seed=42), dict(child_ids=[]), dict(stage="M"),
                      dict(parent_ids=list(range(22,36))+[35]), dict(pool=[]),
                      dict(t=2, pool=list(range(21,37)), parent_ids=list(range(21,36)),
                           child_ids=list(range(22,37)))):
            a = arm("gpt")
            a["slots"][0]["probe"].update(patch)
            with self.subTest(patch=patch):
                self.assertRaises(ValueError, evaluate_rehearsal, [a,arm("mutation")], config())
        cfg = config()
        cfg["rehearsal"]["mock_test_seeds"] = [31, 32]
        self.assertRaises(ValueError, evaluate_rehearsal, [arm("gpt"),arm("mutation")], cfg)


if __name__ == "__main__":
    unittest.main()
