import copy
from fractions import Fraction as F
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from design import graded_bridge as bridge, proposal_space as rules
from scripts import graded_gpt as api
from src.m3_contracts import json_memory


def receipt():
    child = dict(rules.SEEDS[1], M=[2,2,1,1,2,0])
    return dict(status="completed", model=api.MODEL, usage=dict(input_tokens=3,output_tokens=4,total_tokens=7),
                output=[dict(type="message",status="completed",role="assistant",
                             content=[dict(type="output_text",text=rules.encode(child).decode())])])


class PolicyBridge(unittest.TestCase):
    def test_unreachable_branch_is_legal_but_redundant(self):
        parent = rules.SEEDS[0]
        child = copy.deepcopy(parent)
        child['E']['lo'] = dict(field='feasible',quarter=2,lo=parent['E']['lo'],hi=[0,4,2,2,0,0])
        rules.accept(parent, rules.encode(child))
        self.assertEqual(len(list(bridge.branch_states())),160)
        self.assertEqual(bridge.changed_regions(parent,child),0)

    def test_binding_and_64_plus_10_recovery(self):
        config = dict(schedule="medium", feature_version=1)
        identity = bridge.binding(rules.SEEDS[0], True, config, 3101)
        ids = list(range(21,95))
        first = bridge.checkpoint(identity,"M",1,ids[::-1])
        a = bridge.next_slice(first,identity)
        self.assertEqual(len(a),64)
        saved = json_memory(bridge.checkpoint(identity,"M",1,ids,64))
        self.assertEqual(a+bridge.next_slice(saved, identity),ids)
        self.assertEqual(bridge.next_slice(bridge.checkpoint(identity,"M",1,ids,74),identity),[])
        for changed in (bridge.binding(rules.SEEDS[0],False,config,3101),
                        bridge.binding(rules.SEEDS[1],True,config,3101),
                        bridge.binding(rules.SEEDS[0],True,config,3102),
                        bridge.binding(rules.SEEDS[0],True,dict(config, feature_version=2),3101)):
            self.assertRaises(ValueError,bridge.next_slice,saved,changed)
        for bad in (F(1,4), 2**255):
            self.assertRaises(ValueError,json_memory,dict(feature=bad))
        self.assertRaises(ValueError,bridge.checkpoint,identity,"M",1,ids,13)
        self.assertRaises(ValueError,bridge.checkpoint,identity,"E",1,ids)
        self.assertEqual(bridge.next_slice(bridge.checkpoint(identity,"E",1,[]),identity),[])

    def test_valid_synthetic_response(self):
        result=api.parse_response(receipt())
        self.assertTrue(result['changed'])
        self.assertEqual((result['parent_ids'],result['child_ids']),([1],[2]))
        self.assertFalse(result['formal_sample'])
        self.assertFalse(result['dispatch_enabled'])

    def test_refusal_incomplete_unexpected_and_duplicate(self):
        for patch in (dict(status='incomplete'),dict(model='different'),dict(output=[]),
                      dict(output=receipt()['output']*2),dict(usage={})):
            self.assertRaises(ValueError,api.parse_response,dict(receipt(),**patch))
        for value in (dict(type='refusal'),dict(type='output_text',text='{"M":1,"M":2}'),
                      dict(type='output_text',text=rules.encode(rules.SEEDS[1]).decode())):
            r=receipt()
            r['output'][0]['content']=[value]
            self.assertRaises(ValueError,api.parse_response,r)

    def test_atomic_reservation_no_retry(self):
        with tempfile.TemporaryDirectory() as d:
            for index, (response, status) in enumerate([
                ((200, receipt()), 'verified_synthetic'), ((429, None),'http_error'),
                ((500, None),'unresolved'), ((200, {}),'invalid_response'),
                (TimeoutError(), 'unresolved')]):
                send=Mock(side_effect=[response])
                slot=Path(d)/str(index)
                report=api.submit_once(slot,'dummy-test-value',send)
                self.assertEqual(report['status'],status)
                self.assertRaises(FileExistsError,api.submit_once,slot,'dummy-test-value',send)
                self.assertEqual(send.call_count,1)
                self.assertNotIn('dummy-test-value',''.join(p.read_text() for p in slot.iterdir()))
                request=json.loads(send.call_args.args[1])
                self.assertFalse(request['store'])
                self.assertEqual(request['max_output_tokens'],384)
                self.assertNotIn("previous_response_id",request)
                self.assertNotIn("tools",request)
                self.assertNotIn("MW7",request['input'])
                if status == 'verified_synthetic':
                    self.assertEqual(api.verify_local(slot)['rule'], report['rule'])
                    path = slot / "reserved.json"
                    ticket = json.loads(path.read_bytes())
                    path.write_text(json.dumps(dict(ticket, dispatch_enabled=True)), encoding='utf8')
                    self.assertRaises(ValueError, api.verify_local, slot)
