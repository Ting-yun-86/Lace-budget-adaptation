"""Synthetic wire checks. The opt-in Linux case requires an enforcing Docker VM."""
from io import BytesIO
import json
import os
import random
import time
import unittest
from unittest.mock import Mock, patch

from src import m3_isolated as wire
from src.m1 import Unresolved
from src.m3_contracts import json_memory
from src.m3_sdk import list_state


SOURCE = '''
def initialize(spec, observations, budget, rng):
    return {}
def step(spec, observations, budget, memory, tools, rng):
    expected = sum(budget[k]["total"] for k in "FME") - 40
    if len(observations["points"]) != expected:
        return {}, None
    return {"type":"STOP","reason":"strategy_stop"}, memory
def finalize(observations, memory):
    return [observations[-1]["point_id"]]
#'''.ljust(128 * 1024, '"')
MEMORY = 'm' * (1024 * 1024 - 2)  # the JSON quotes count toward the quota
STOP = {"type": "STOP", "reason": "strategy_stop"}


def step_args(e):
    totals = dict(F=3600, M=5*e, E=e)
    budget = {g: dict(total=n, settled=n, reserved=0, remaining=0) for g, n in totals.items()}
    # Twenty shared points and all remaining purchases at distinct coordinates.
    groups = ['FME'] * 20
    for g, n in totals.items():
        groups.extend([g] * (n - 20))
    points = []
    for i, present in enumerate(groups, 1):
        points.append(dict(point_id=f'point_{i:06d}',
                           x=[i / len(groups)] + [2.2250738585072014e-308] * 9,
                           mask={g: g in present for g in totals},
                           values={g: [-1.7976931348623157e308] * (2 if g == 'F' else 1)
                                   for g in present}))
    spec = dict(dimension=10, bounds=[[0., 1.]] * 10, objectives=2, directions=['min', 'min'],
                constraints_per_group=1, cost_ratio=5, feasibility='g<=0', api_version='m3-v1')
    models = [dict(model=f'model_{i:06d}', group='E', mode='independent', kind='network')
              for i in range(1, 41)]
    obs = dict(points=points, snapshot='snapshot_020000', models=models,
               previous=dict(status='evaluated', group='E', executed_count=1, terminal=False))
    return [spec, obs, budget, MEMORY]


class TransportTests(unittest.TestCase):
    def setUp(self):
        # Only the actual bootstrap's trusted framing code, without any policy.
        self.reader = {"json": json}
        exec(wire._WIRE_READER, self.reader)

    def test_all_tiers_complete_history_source_and_memory(self):
        compile(wire.BOOTSTRAP, "bootstrap", "exec")
        source = wire.validate_source(SOURCE)
        self.assertEqual(len(source.encode()), 128 * 1024)
        rng = random.Random(101)
        for e, count in [(150, 4460), (300, 5360), (600, 7160)]:
            with self.subTest(E=e):
                args = step_args(e)
                self.assertEqual(len(args[1]["points"]), count)
                packet = wire._entry_frame(source, "step", args, rng)
                self.assertGreater(len(packet), 2 * 1024 * 1024)
                self.assertLessEqual(len(packet), self.reader["ENTRY_BYTES"])
                response = wire._encode_frame({"values": [0.5]}, wire.RPC_BYTES)
                stream = BytesIO(packet + response)
                request = self.reader["read_frame"](stream, self.reader["ENTRY_BYTES"])
                self.assertEqual(request["source"], source)
                self.assertEqual(request["args"], args)
                self.assertEqual(request["rng"], list_state(rng.getstate()))
                self.assertEqual(self.reader["read_frame"](stream, self.reader["RPC_BYTES"]),
                                 {"values": [0.5]})
                self.assertEqual(stream.read(), b"")

    def test_step_result_memory_quota_excludes_command(self):
        self.assertEqual(wire._entry_result("step", [STOP, MEMORY]), [STOP, MEMORY])
        with self.assertRaisesRegex(ValueError, "memory_size"):
            wire._entry_result("step", [STOP, MEMORY + "x"])
        nested = {}
        for _ in range(32):
            nested = [nested]
        self.assertEqual(wire._entry_result("step", [STOP, nested])[1], json_memory(nested))
        with self.assertRaisesRegex(ValueError, "step_result"):
            wire._entry_result("step", [STOP])

    def test_boundary_and_missing_terminator(self):
        read = self.reader["read_frame"]
        line = wire._encode_frame("abcd", 7)
        self.assertEqual(read(BytesIO(line), 7), "abcd")
        for bad in (line[:-1], b'""', line + b'\n', b''):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "rpc_frame"):
                read(BytesIO(bad), 6)
        with self.assertRaisesRegex(Unresolved, "frame_limit"):
            wire._encode_frame("abcd", 6)

    def test_invalid_or_oversize_host_input_does_not_launch(self):
        policy = wire.IsolatedPolicy(SOURCE)
        with patch.object(wire.subprocess, "Popen") as launch:
            for bad in (float('nan'), 'a' * wire.ENTRY_BYTES):
                with self.assertRaises(Unresolved):
                    policy.initialize({}, [bad], None, random.Random(101))
            launch.assert_not_called()

    def test_ready_before_request_with_split_header(self):
        header=wire._ready_frame(wire.expected_profile())
        ready=Mock()
        ready.select.return_value=[True]
        with patch.object(wire.os,'read',side_effect=[header[:7],header[7:]]):
            self.assertEqual(wire._wait_ready(Mock(),ready,time.monotonic()+2),len(header))
        self.assertEqual(ready.select.call_count,2)
        for bad,reason in [(b'','closed'),(b'0'*2049,'size'),(b'{}\n','attestation'),
                           (header+header,'framing'),(header+b'x','framing'),
                           (header.replace(b'"uid":65534',b'"uid":0'),'attestation')]:
            with self.subTest(reason=reason),patch.object(wire.os,'read',return_value=bad), \
                    self.assertRaisesRegex(Unresolved, 'startup_'+reason):
                wire._wait_ready(Mock(),ready,time.monotonic()+2)
        with self.assertRaisesRegex(Unresolved,'startup_watchdog'):
            wire._wait_ready(Mock(),ready,time.monotonic()-1)

    def test_actual_bootstrap_attestation_round_trip(self):
        import contextlib
        from io import StringIO
        from types import SimpleNamespace
        os_stub=SimpleNamespace(getuid=lambda:65534,getgid=lambda:65534,environ={},
                                statvfs=lambda path:SimpleNamespace(f_flag=1),ST_RDONLY=1,
                                listdir=lambda path:['lo'])
        resource=SimpleNamespace(RLIMIT_CPU=2,RLIMIT_AS=536870912,RLIMIT_NPROC=1,
                                 RLIMIT_NOFILE=16,RLIMIT_FSIZE=1048576,getrlimit=lambda x:(x,x))
        a=wire.BOOTSTRAP.index('def attestation():')
        b=wire.BOOTSTRAP.index('request=read_frame',a)
        capture=StringIO()
        with contextlib.redirect_stdout(capture):
            exec(wire.BOOTSTRAP[a:b],dict(os=os_stub,resource=resource,json=json))
        packet=capture.getvalue().encode('ascii')
        self.assertEqual(packet,wire._ready_frame(wire.expected_profile()))
        self.assertEqual(packet,wire._ready_frame(dict(reversed(wire.expected_profile().items()))))
        ready=Mock()
        ready.select.return_value=[True]
        with patch.object(wire.os,'read',return_value=packet):
            self.assertEqual(wire._wait_ready(Mock(),ready,time.monotonic()+1),len(packet))
        with patch.object(wire.os,'read',return_value=packet.replace(b'"uid":',b'"uid":0,"uid":')), \
                self.assertRaisesRegex(Unresolved,'startup_attestation'):
            wire._wait_ready(Mock(),ready,time.monotonic()+1)

    def test_no_payload_sent_before_attestation(self):
        process=Mock()
        process.poll.return_value=1
        selector=Mock()
        selector.select.return_value=[]
        with patch.object(wire.subprocess,'Popen',return_value=process), \
                patch.object(wire.selectors,'DefaultSelector',return_value=selector), \
                patch.object(wire,'_write_frame') as send:
            with self.assertRaisesRegex(Unresolved,'startup_watchdog'):
                wire.IsolatedPolicy(SOURCE).finalize([], {})
            send.assert_not_called()
            process.stdin.write.assert_not_called()

    def test_partial_writes_and_backpressure(self):
        frame = b'{"abc":42}\n'
        sent = bytearray()
        def short_write(fd, pending):
            sent.extend(pending[:3])
            return min(3, len(pending))
        with patch.object(wire.selectors, 'DefaultSelector') as selector, \
                patch.object(wire.os, 'set_blocking'), patch.object(wire.os, 'write', short_write):
            available = selector.return_value.__enter__.return_value.select
            available.return_value = [True]
            wire._write_frame(Mock(), frame, time.monotonic() + 5)
            self.assertEqual(sent, frame)
            available.return_value = []
            with self.assertRaisesRegex(Unresolved, "watchdog"):
                wire._write_frame(Mock(), frame, time.monotonic() + 5)

    @unittest.skipUnless(os.environ.get("M3_TEST_ISOLATED") == "1", "requires Linux Docker profile")
    def test_isolated_step_and_finalize_at_tier_limits(self):
        policy = wire.IsolatedPolicy(SOURCE)
        for e in (150, 300, 600):
            with self.subTest(E=e):
                spec, obs, budget, memory = step_args(e)
                command, returned = policy.step(spec, obs, budget, memory, None, random.Random(101))
                self.assertEqual((command, returned), (STOP, memory))
                self.assertEqual(policy.finalize(obs["points"], memory),
                                 [obs["points"][-1]["point_id"]])
        self.assertTrue(all(0 < row['startup_s'] <= row['request_sent_s'] <= row['wall']
                            and 0 < row['ready_bytes'] <= 2048 for row in policy.transport))
        folder = os.environ.get("M3_ACCEPTANCE_ARTIFACTS_ROOT")
        if folder:
            from pathlib import Path
            path = Path(folder) / "transport-probes.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf8") as out:
                json.dump(policy.transport, out)
