# Mairon stories

- [MAI-001](MAI-001.md) Start work on either channel.
- [MAI-002](MAI-002.md) Check evidence and recover after disconnect.
- [MAI-003](MAI-003.md) Review, request stop, and check local history.

The checked-in tests use a disposable SQLite ledger, no network transport,
and no real credentials. The fixture UI and Python ledger are not connected.
No watchdog, real host pairing, independent gateway, production executor, or
deployment is enabled. A successful process-fixture test is not proof of
Mac sleep, physical iOS interaction, or systemd confinement.
