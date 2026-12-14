import random
import unittest
from design.proposal_space import (SEEDS, accept, decode, encode, neighborhood, propose)


class ProposalChecks(unittest.TestCase):
    def test_reject_unsafe_or_malformed(self):
        for value in (b'{}', b'?'*4097, b'\x80', b'{"a":3,"a":0}', b'{"a":NaN}',
                      b'{"M": [3,1,1,1,2,0], "E": [0,4,1,1,2,0], "extra":0}',
                      b'{"M": [3,1,1,1,2,0], "E": [0,4,1,1,2,0.0]}'):
            self.assertRaises(ValueError, decode, value)

    def test_one_step(self):
        parent = SEEDS[1]
        example = dict(parent, M=[3,1,1,1,1,1])
        self.assertEqual(len(accept(parent, encode(example))), 64)
        self.assertRaises(ValueError,accept,parent,encode(SEEDS[0]))
        self.assertRaises(ValueError,accept,parent,encode(parent))
        altered = dict(parent, M=[3,1,1,1,0,2])
        self.assertRaises(ValueError,accept,parent,encode(altered))

    def test_counts_and_identity(self):
        # 5 donors x 5 alternatives in M; 4 donors x 3 alternatives in E.
        for group, n in [('M',25),('E',12)]:
            changes = neighborhood(SEEDS[1])[group]
            self.assertEqual(len(changes['transfer']), n)
            self.assertEqual(len(changes['split']), n*2*11)
        parent = SEEDS[0]
        raw = encode(parent)
        for seed in range(6):
            value = propose(parent, random.Random(seed))
            self.assertEqual(value, propose(parent,random.Random(seed)))
            self.assertEqual(len(accept(parent,value)),64)
            self.assertEqual(encode(parent),raw)
            self.assertEqual(encode(decode(value)),value)
        for root in SEEDS:
            options = neighborhood(root)
            for edits in options.values():
                for candidates in edits.values():
                    for key in candidates:
                        self.assertEqual(encode(decode(key)),key)


if __name__ == '__main__':
    unittest.main()
