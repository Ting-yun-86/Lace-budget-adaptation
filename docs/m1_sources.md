# M1 numerical sources and attribution

The scalar Python adapters implement MW7 and LIRCMOP1 mathematical definitions.
Source snapshots and SHA256 identifiers are registered as M0 R10/R11, with the local NNML adapter as E4.

- MW: Z. Ma and Y. Wang, Evolutionary constrained multiobjective optimization: Test suite construction and performance comparisons, IEEE TEVC 23(6), 972–986 (2019).
- LIRCMOP: Z. Fan et al., An improved epsilon constraint-handling method in MOEA/D for CMOPs with large infeasible regions, Soft Computing 23, 12491–12510 (2019).
- Formula reference: PlatEMO, BIMK Group; LIRCMOP1 source credits Wenji Li. We acknowledge Ye Tian, Ran Cheng, Xingyi Zhang, and Yaochu Jin, PlatEMO: A MATLAB platform for evolutionary multi-objective optimization, IEEE Computational Intelligence Magazine 12(4), 73–87 (2017).

The inspected source headers permit research use with acknowledgment. Original MATLAB files, paper full text, and archived private reports are not redistributed here. No broader relicensing of those materials is asserted.

Explicit D=10 overrides upstream defaults. All variables lie in [0,1]. Constraints use raw g<=0. M/E correspond to first/second inequality. Service prices are simulated, not measured physical latencies.

The private numerical fixture in ignored artifacts/m1 contains 64 points per problem from the first saved initialization batch of the already-used EoH development run (FE2000, seed 101). Public verification summaries record its SHA256; points and labels are not published. These points have no unseen-test status. Closed-form anchor expectations are separately checked in tests/test_m1.py. Reproducing the historical comparison requires authorized local source access.
