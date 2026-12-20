# BE05 local worker

See services/api/README.md for commands and fixtures. Valid work fails with RENDERER_UNAVAILABLE by default.

BE07 intake acceptance (`services/api/tests/be07_acceptance.py`) reuses this
renderer unchanged through the existing independent preview/confirm/batch
path after intake matching; worker protocol, authorization rechecks and
synthetic-only rendering behavior are unchanged. Schema version is now 7
(API creates the new intake tables; worker still refuses mismatched
`PRAGMA user_version`).

Use --synthetic only with the explicit local fixture described in services/api/README.md. It runs the real FFmpeg renderer with a default 90 second render timeout (--timeout). Unit tests can call batch_worker.run_once(cfg, renderer). The callable renderer(snapshot, attempt, target) must write a private MP4 to target and must never publish or bill directly. Use attempt as the external idempotency key. Only tests inject a timeout or copy a test MP4. There is no HTTP or CLI switch for fakes.

Each claim has a fresh owner token. A thread renews the lease every third of its lifetime. On expiry another worker may recompute the same attempt. Only the current unexpired owner may commit. The worker revalidates authorization and inputs before rendering and before storing the inspected MP4 as a SQLite BLOB in the same transaction as checking. No delivery is implied. A hard crash may leave a private staging directory. Production needs bounded storage, cleanup, renderer timeouts and external side-effect deduplication.
