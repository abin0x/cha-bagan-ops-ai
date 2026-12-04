# Review and correction reuse

A named H1 correction keeps the original finding, corrected finding, reviewed revision, evidence digest and rationale in the incident history. Advanced and variant replays can surface a prior correction when the current rules independently verify the same service, mechanism, resource, configuration fields and SLO policy. The current incident supplies the cited change and corroborating telemetry. The suggestion points to the earlier reviewed revision and leaves the new H1 decision open.

The PostgreSQL test runs Case I, records an H1 correction from the scoped payments owner, and opens two `stats-missing` incidents from the same evidence. With correction reuse disabled, the worker records `review-current-evidence`. With reuse enabled, it records `inspect-compatible-correction` and cites the variant's own change and corroborating records. Both runs share the evidence digest and finding. The HTTP/2 control has a different configuration field and keeps the original recommendation. The test also removes corroboration and changes service scope and policy to verify that the suggestion is withheld.

## Development evidence

From `backend/`, run `python -m tools.evaluate_learning` with the project’s usual Django configuration. The command reads the fixture pack and prints expected and observed decisions, evidence-path counts, and measured window coverage per example. The team labels use the published acceptance cases and fixture generator. Only the evaluation tool reads them. [Public acceptance cases](https://github.com/LotifurShabbir/pset_final/blob/main/tests/acceptance/cases-part2.json) · [Fixture generator](https://github.com/LotifurShabbir/pset_final/blob/main/tools/make_fixtures.py)

| Measure | Observed | Denominator |
| --- | ---: | --- |
| Attribution precision | 4/4 | Development examples where the evaluator received a finding |
| Correct abstentions | 2/2 | Examples labelled insufficient for a specific attribution |
| Supporting evidence paths resolved | 65/65 | Cited paths checked against their saved record type and dataset |
| Attribution coverage | 4/7 | I, J, K, L, P, Q and the missing-statistics variant |
| Measured window coverage | 80% in each example | Expected five-minute observation window |

Zero denominators produce an undefined rate. These results describe the labelled development inputs and their citation resolution. Organizers hold the separate calibration set.
