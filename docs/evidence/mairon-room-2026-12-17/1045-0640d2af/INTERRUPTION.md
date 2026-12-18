# Supplemental exact transaction-boundary proof

Candidate `0640d2affd60a05623499ee307c5453cc2da0a69`, no production code or branch-head change. [Synthetic instrumented fault driver](interruption-driver.py) lets each real private checkpoint write and fsync succeed, verifies the exact written value, then raises a local OSError before SQLite commit. This exercises Python/SQLite transaction unwinding and fail-closed checks after the two files disagree, not a power-loss schedule. Fixture connections and simulated workers only.

- Registry checkpoint shows 1 while rolled-back registration table has 0 rows, prior fixture lane ledger still present. Existing resolve and attempted alias at cold reopen fail; no alias ledger and no worker dispatch.
- Reservations checkpoint shows 1 while rolled-back turns table has 0 rows. Active ping fails, repeated current work ID is rejected and reopening the registered lane fails. No worker dispatch.

[Same-execution share-safe log](interruption-run-redacted.txt) records both cases and complete suite: 31 tests and eight subtests passed. Original unredacted bytes retained in private custody. Exact product source SHA and driver SHA included in original. This is not proof for stale contents with identical checked identity/count, coordinated store/checkpoint replacement, all-copy loss, external delivery, owner recovery or power-loss guarantees. Earlier snapshots used different checked counts; that is the basis of those rejections. No live route, reset, deployment, merged state, or independent verdict is claimed here.
