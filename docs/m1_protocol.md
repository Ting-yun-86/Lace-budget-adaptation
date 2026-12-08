# M1 v1.1 implementation contract

Scope: trusted single-owner evaluation service for MW7/LIRCMOP1, explicit D=10. No optimizer or LLM loop. The reviewed v1.1 decisions are implemented as follows.

- Commands: `execute(request_id, group, points)` with F/M/E; whole-command validation before reservation. Exact float64-compatible Python float coordinates, signed zero canonicalized; invalid/empty/non-finite/out-of-bounds requests rejected. Original point order preserved.
- One purchase per logical run / implementation / point / group. Duplicate positions share a purchase. Prefix ends at first unaffordable new purchase, including zero-length prefix. Exact exhaustion alone does not stop another group or a cached query.
- Separate run purchase state and optional trusted physical cache. Physical cache cannot waive logical cost; cache on/off is frozen in run identity. Default cache disabled. Shared cache is currently in-process and non-authoritative; loss only causes recomputation, not free logical observations.
- Budgets F/M/E must be explicit nonnegative integers. Initialization requires 20 distinct points and at least 20 per group; no policy view until initialization completes. `require_initialization=False` is reserved for synthetic acceptance fixtures and recorded in identity.
- Prices: integer ticks = NM + 5*NE. Counts are per point/group, not per API call. Actual known backend attempts, unknown backend attempts and cache receipts are reported separately. Extra replay attempts do not add logical purchases.
- SQLite WAL/FULL, foreign keys and exclusive OS run lock; local filesystems only. Same logical run ID is bound to one directory within the trusted run catalog. The future scheduler must supply stable IDs and one trusted catalog root; an untrusted strategy cannot create a new catalog or Executor.
- Commands: prepared → executing → committed; receipts become durable per purchase. `RESULTS_READY` is represented by all purchases being ready, not a separate mutable state. No labels are exposed before atomic command commit.
- Attempts: dispatched → receipt_saved, or invalid_receipt; unknown after an explicitly authorized replay. Dispatched without receipt blocks continuation. Interrupted prepared/ready commands can resume; valid committed requests are idempotent.
- Default unknown replay is disabled. Engineering replay requires frozen allowance=1 and backend `safe_to_repeat=True`; old unknown attempt remains in the ledger. Run lock must be acquired before recovery. No TTL takeover.
- Backend contract violation pauses the implementation; operational backend exceptions record infrastructure interruption and preserve uncertain dispatched attempts. Invalid policy requests are logged then raised for upper-layer classification; this module does not assign scientific U.
- Raw constraints use g<=0, unknown labels absent, no prediction fields. Archive requires committed F/M/E; first feasible event uses whole batch commit and cumulative logical ticks. A0 excludes budgets; A1 receives them. Process/file/timing isolation remains M3 work.
- `audit()` checks database integrity, budget invariants and observation provenance; `export()` creates a SQLite backup plus hash-bound JSON, never overwriting snapshots. Legacy trace_run.py is not the evaluator or authority for M1 balances.

APIs: `Benchmark(name)`, `Executor(directory, backend, budgets, ...)`, `initialize(points)`, `execute(...)`, `resume(request_id)`, `replay_unknown(request_id)`, `view(aware=False)`, `archive()`, `accounting()`, `audit()`, `export()`, `stop()`, `close()`.

Resource gates: no joint simulation backend, distributed takeover, automatic unknown replay, official HV normalization, generated code sandbox or full solver checkpointing in this stage. Formal settings and test eligibility remain governed by v2.2/M0. Dedicated numeric checks use 64 historical development points per problem and 16 reference witnesses per problem; no optimization loops are executed.
