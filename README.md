# CHA-BAGAN OPS AI

An incident commander for a service mesh: it decides whether an SLO is really burning, attributes the failure to a specific configuration change, proposes a safe recovery action, and waits for a human when one owns the outcome.

Built for the AI Builders Hackathon 2026 Grand Finale (challenge "CHA-BAGAN OPS AI").

## Setup from a clean clone

You need Git and Docker Desktop (or Docker Engine with the Compose plugin). Nothing else has to be installed to run the platform.

1. Clone and enter the repository.

   ```bash
   git clone https://github.com/abin0x/cha-bagan-ops-ai.git
   cd cha-bagan-ops-ai
   ```

2. Create `.env` from the example (`copy .env.example .env` on Windows) and replace each `CHANGE_ME`.

   ```bash
   cp .env.example .env
   ```

   | Variable | Value |
   |---|---|
   | `DB_PASSWORD` | Any password; PostgreSQL is created with it on first start |
   | `DB_NAME`, `DB_USER` | Keep the values from the example, or choose your own |
   | `DJANGO_SECRET_KEY` | Any long random string |
   | `OPENAI_API_KEY`, `OPENAI_MODEL` | Optional. Leave as `CHANGE_ME` to run without a hosted model |

   There are no built-in defaults for the password or the secret key: if `DB_NAME`, `DB_USER`, `DB_PASSWORD` or `DJANGO_SECRET_KEY` is missing or still `CHANGE_ME`, the stack stops at start with a message naming the variable.

   `.env` is ignored by Git. Never commit it.

3. Start the stack. The first start builds the image and applies the database migrations.

   ```bash
   docker compose up -d --build
   ```

4. Check that it is up.

   ```bash
   curl http://localhost:8080/readyz
   ```

   The answer has `"status": "ready"`. Repeat the call and the `X-Instance` response header alternates between `api1` and `api2`.

| Address | What |
|---|---|
| http://localhost:8080 | Operator entry point (HAProxy in front of both API instances) |
| http://localhost:8404 | HAProxy status page: which instances are in rotation |
| http://localhost:8001, http://localhost:8002 | Each API instance directly |
| `localhost:55432` | PostgreSQL, for running the tests from the host |

Endpoints so far: `/healthz` (the process is alive), `/readyz` (ready to serve; fails only when the database is unreachable, and lists other problems under `degraded`), `/status` (which adapter each port uses).

Stop with `docker compose down`. Add `-v` to delete the database volume as well.

### Memory

The default stack uses about 350 MiB: PostgreSQL 46, each API instance 87, worker 40, HAProxy 74 (measured with `docker stats`).

### Tests

Inside the container, with the stack running:

```bash
docker compose run --rm --no-deps api1 pytest -q
```

From the host (Python 3.12), against the PostgreSQL started by compose. The settings read the same `.env` file, so no extra variables are needed.

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt    # .venv/bin/pip on Linux and macOS
.venv/Scripts/python -m pytest -q
```

The architecture test (`tests/architecture/`) fails if anything under `core/` imports a framework, a driver or an adapter.

### Killing an instance

```bash
docker compose kill api1      # requests through :8080 keep succeeding on api2
docker compose start api1     # back in rotation after two passed checks, about 4 s
docker compose stop worker    # /readyz stays ready and lists "worker" under degraded
```

## Layout

| Path | Content |
|---|---|
| `core/` | Domain records and port interfaces. Standard library only |
| `adapters/` | Implementations of the ports (clock, event store, configuration) |
| `entrypoints/` | The HTTP API and the worker process |
| `config/` | Django settings, `ports.yaml` (which adapter each port uses) and the composition root |
| `deploy/` | HAProxy configuration |
| `fixtures/`, `tools/` | Challenge fixtures and their scripts |
| `tests/` | Architecture, unit, integration and acceptance-case files |

## Fixtures and attribution

The telemetry fixtures and three scripts come unchanged from the official challenge repository, https://github.com/LotifurShabbir/pset_final:

| Path here | Path in the official repository |
|---|---|
| `fixtures/` | `fixtures/` |
| `tools/make_fixtures.py` | `tools/make_fixtures.py` |
| `tools/check_fixtures.py` | `tools/check_fixtures.py` |
| `tools/check_cases.py` | `tests/check_cases.py` |
| `tests/acceptance/cases-part1.json`, `cases-part2.json` | `tests/acceptance/` |

Check them, or regenerate with another seed (Python 3.10+, standard library only):

```bash
python tools/check_fixtures.py
python tools/check_cases.py
python tools/make_fixtures.py --seed 7 --out var/fixtures-seed7
```
