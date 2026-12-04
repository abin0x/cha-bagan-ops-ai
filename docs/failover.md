# Verify shared state and command recovery

Run these checks from the repository root with Docker Compose and Python 3.12. The probe uses a dedicated Compose project and temporarily stops its API, worker and PostgreSQL containers. Start the project on an unused local set of application ports with the development configuration from `.env.example`.

```sh
docker compose -p cha-bagan-failover up -d --build --wait
python backend/tools/check_failover.py
```

The script provisions two named test operators and uses a real Django session through HAProxy. It runs an advanced fixture through local reasoning. It discards a write response at the client, races duplicate submissions on separate replicas, and stops the replica that accepted another command. The survivor must serve the original receipt and history. The other operator's lookup receives 404, and a duplicate key with different arguments receives 409. The worker resumes the existing job after restart. A PostgreSQL interruption must make both APIs unready, and restoring it must preserve the authenticated receipt. The JSON output contains the serving identities, event sequence, elapsed failover time and recovered job.

For post-effect recovery, run the PostgreSQL integration tests with an isolated local database. From `backend/` use the normal test environment described in the project README.

```sh
python -m pytest -q tests/integration/test_command_receipts.py tests/integration/test_recovery_worker_crash.py
```

The Git test supplies a deterministic test model response and prepares a reviewed Case A plan. It terminates a subprocess immediately after the controlled Git provider saves a PR and again immediately after the merge. After each lease expires, the restarted worker path reconciles the same provider refs and effect identity. The test checks one PR, one merge, one event for each effect and one recoverable release receipt.
