# CHA-BAGAN OPS AI

An incident commander for a service mesh: it decides whether an SLO is really burning, attributes the failure to a specific configuration change, proposes a safe recovery action, and waits for a human when one owns the outcome.

Built for the AI Builders Hackathon 2026 Grand Finale (challenge "CHA-BAGAN OPS AI").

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
