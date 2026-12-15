# Mairon #988: correlated tombstone delivery footer

Candidate source `05d6f19bfa3ed4c1204440c706d1ab2d4993b490`. RED source `639864d58326b82f1b7e698b15ade53f9beea3d6` plus Debug fixture and native test only. Original iPhone 17 simulator frames from the Mairon app, Debug fixture relay only. A single outgoing send is simulated; no real user device or live Messages send.

| Ledger attached to the outgoing retraction | Before | After |
|---|---|---|
| `pending` | [Message unsent plus Sent · awaiting reply](red-pending.png) | [Message unsent only](green-pending.png) |
| `uncertain` | [Message unsent plus Delivery uncertain](red-uncertain.png) | [Message unsent only](green-uncertain.png) |

Fixture state 3 replaces the prior outgoing row with a fully correlated `from_me`, `origin=mairon`, `retracted` tombstone. Each test checks a positive tombstone and exactly one synthetic send, outgoing body absence and no stale delivery footer. [RED: two expected failures](ledger-red.txt). [GREEN: all seven native cases](ledger-green.txt), including the earlier outgoing refresh/relaunch and cached incoming reply/media cases, and [72 Swift tests](swift-ledger-green.txt). [Hashes](sha256.txt). The production change here is only `!item.retracted` on the status footer. Earlier proof remains bound to the source cited in each receipt.
