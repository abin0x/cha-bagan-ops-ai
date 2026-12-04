# ADR 0004: Decision time comes from the telemetry, not the wall clock

Status: accepted. This record describes the code at commit `62c79bd` (2026-12-05).

## Context

The fixture telemetry ends at 02:05 on 3 December 2026 (UTC+6). The request-level datasets cover the five minutes before that moment; the time-series datasets cover the three days before it. Several decisions depend on the age of something at the moment of the decision. The clearest case is the rule that a human change made less than 30 minutes ago blocks an automatic revert. Measured against the clock of the machine that replays the fixtures, every change in them is days old, every such rule passes, and an automatic revert is unlocked. The burn-rate windows have the same problem: a one-hour window that ends "now" contains no fixture data at all.

A second problem follows from the five-minute datasets. The burn-rate ladder uses windows of one hour to three days. For those datasets almost all of each window has no data, and the platform must say how it reads the part it cannot see.

## Decision

**A `Clock` port is the only source of "now".** The core never calls the system clock. The port is [`backend/core/ports/clock.py`](../../backend/core/ports/clock.py) and its two adapters are in [`backend/adapters/clock/clocks.py`](../../backend/adapters/clock/clocks.py): `FixtureClock` stands where it is put, and `SystemClock` reads the wall clock. `clock.adapter` in [`backend/config/ports.yaml`](../../backend/config/ports.yaml) chooses between them. The shipped value is `fixture`.

**The decision time belongs to the dataset.** It is the decision time the dataset declares when it has one, and otherwise the end of its window ([`backend/core/domain/dataset.py`](../../backend/core/domain/dataset.py)). An `as_of` parameter moves it to an earlier moment inside the window. Ages of changes, burn windows and every safety guard are measured from this time. For each evaluation the composition root creates a clock at that evaluation's own cutoff (`decision_clock` in [`backend/config/container.py`](../../backend/config/container.py)), so two replays at different cutoffs do not affect each other.

**A time-base check runs before any evaluation.** `establish_time_base` in [`backend/core/decision/time_base.py`](../../backend/core/decision/time_base.py) compares the platform clock with the dataset. The clock must stand inside the telemetry window or within `clock.max_skew_seconds` (300) of its edges. Otherwise it raises `TimeBasesDiffer`, and the API answers `409` with `"error": "time_bases_differ"` and `"automatic_action_allowed": false`. The SLO use case, the diagnosis use case and the incident evidence builder all call it first ([`core/usecases/slo.py`](../../backend/core/usecases/slo.py), [`core/usecases/diagnose.py`](../../backend/core/usecases/diagnose.py), [`adapters/fixtures/evidence.py`](../../backend/adapters/fixtures/evidence.py)). Setting `clock.adapter: system` over the fixtures therefore makes every evaluation refuse, which is the intended result.

**Long windows report their coverage and two readings.** For each window the SLO engine ([`backend/core/slo/engine.py`](../../backend/core/slo/engine.py)) reports the share of the window that has data and two burn rates:

- *observed*: the error rate of the data that exists stands for the whole window;
- *clean prior*: the part with no data is taken as error-free at the same traffic, which multiplies the observed burn by the coverage.

`long_window_history` in [`backend/config/slo.yaml`](../../backend/config/slo.yaml) picks the reading a tier is decided on. Both are always shown.

**"Observed" decides.** The shipped value is `observed`. For `corrected/scenario-A` the five-minute error rate is 14.2%, a burn of 142 times the budget. The one-hour window has 8.3% coverage. Read as observed, its burn is 142 and tier 1 (14.4) fires. Read as clean prior, it is 11.83 and tier 1 stays quiet; the longer windows fall further, and no tier fires at all. The clean-prior reading rests on a claim about 55 minutes nobody measured, and the claim it makes is the one that silences the alert. The observed reading also assumes something, namely that the unseen time looked like the seen time, but when it is wrong the result is an alert that a person reviews. A wrong clean-prior reading would let a 14% failure rate go without a page.

A third value, `covered_v1`, decides nothing unless a window is fully covered and holds at least `min_window_requests` requests. The composition root forces this value for a live source, where full history is expected.

## Consequences

Replaying the same dataset gives the same decision on any day and on any machine. The 30-minute rule is tested on both sides of the boundary with fixture times ([`backend/tests/unit/test_guard_human_recency.py`](../../backend/tests/unit/test_guard_human_recency.py), [`backend/tests/unit/test_time_base.py`](../../backend/tests/unit/test_time_base.py)).

The costs:

- **"Observed" overstates a short burst.** With five minutes of data every window has the same observed burn, so all four tiers fire together for scenario A, including the three-day tier on 0.1% coverage. The ladder cannot tell a fast burn from a slow one on the five-minute datasets. The coverage is shown beside each figure so that a reader can see this. The three-day datasets have full coverage, and there the tiers do separate: `advanced/scenario-I` fires tier 1 only.
- **Two time bases appear in one incident record.** Evidence carries fixture time. Operational timing uses the wall clock: job leases, worker heartbeats, the `occurred_at` of stored events, the expiry of a merge approval, and the five-minute hold of the controlled recovery. An incident started today on a fixture shows evidence from 3 December and history from today.
- **The live path depends on the machine clock being right.** For a live source the system clock is used and only the skew check stands between a wrong clock and a wrong age.
- **`clock.at` in `ports.yaml` is informative only.** It is the time `/status` reports; each evaluation uses its dataset's decision time.

## Alternatives considered

- **Use the wall clock and shift fixture timestamps to "now" when loading.** The fixtures would then look live. It was rejected because the shift has to be applied identically to metrics, logs, traces and change events, and one missed source produces silent wrong ages.
- **Clean prior as the default.** It is the more conservative reading for paging and gives 11.8 for scenario A at one hour. It was rejected for the reason above: it turns missing data into evidence of health.
- **Require full coverage everywhere (`covered_v1`).** It is the honest reading for live data and is used there. On five-minute fixtures it would leave every tier undecided and no scenario could page.
- **Skip the time-base check and trust configuration.** One wrong setting would then produce confident decisions on wrong ages. A refusal is cheaper.
