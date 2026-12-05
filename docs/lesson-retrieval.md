# Approved lesson retrieval

The Investigator and Recovery Planner can look up reviewed operating procedures in PostgreSQL. A lesson proposes a check. The current incident supplies the evidence and the usual worker and recovery gates decide what can proceed.

## Run locally

Compose uses PostgreSQL 16 with pgvector 0.8.6 and a local 384-dimensional MiniLM encoder. The image build downloads model revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` and checks the ONNX and tokenizer files against the pinned repository. Inference reads the verified files locally. The separate `lesson-worker` consumes durable embedding jobs and records expirations. Approval makes a version text-searchable immediately. Check an existing database against a backup on the new image before replacing a working instance.

Set `LESSON_RETRIEVAL_MODE=shadow` to store scoped results without sending them to a model. This is the Compose default. Use `on` to add eligible guidance to new hosted or controlled-provider jobs and `off` to bypass retrieval. Rules-only replay runs the existing deterministic diagnosis. A run freezes operational memory at incident creation. Approvals made later appear on a new run. An expired, revoked or superseded version is ineligible on a fresh attempt or when an in-flight response is published.

On native PostgreSQL set `LESSON_VECTOR_ENABLED=0` for full-text-only use. To enable the vector path, install the pgvector PostgreSQL extension files, set `LESSON_VECTOR_ENABLED=1`, run Django migrations and, on an already migrated lexical database, `python manage.py lessons enable-vectors`. Install the packages in `requirements-encoder.txt`, run `python tools/fetch_lesson_encoder.py <model-dir>`, set `LESSON_ENCODER_DIR` to that directory and run `python manage.py lesson_worker`. `lessons reindex` queues approved versions missing a current-profile job and retries failed work.

## Import or derive a candidate

One JSONL record describes one procedure. The service scope and policy fingerprint are mandatory. The protocol must match the snapshot or be explicitly marked `*` for a protocol-independent procedure. The historical learning policy is the SHA-256 fingerprint in the saved incident packet. Each required trigger must be present. Any matching exclusion withholds the lesson. Supported observed predicates are `impact:errors`, `kind:metric|span|log|change` (one value per predicate), `metric:<series-name>`, `active:<series-name>`, `field:<configuration-field>` and `flag:<reported-flag>`. An `active:` trigger uses the covered activity on a counter series or a measured compact-window total. Freeform logs, fixture names, customer IDs and expected answers never supply query text. Merchant-specific procedures require an independent authorization and scoping implementation.

```json
{"key":"ledger-overflow","version":1,"kind":"diagnostic","scope":"payments-api","policy":"REPLACE_WITH_SAVED_POLICY_FINGERPRINT","protocol":"HTTP/1.1","source_incident":"reviewed-incident-id","source_family":"pool-review","title":"Check pending overflow","suggested_check":"Check a current caller overflow metric and a linked span.","triggers":["impact:errors","flag:UO"],"exclusions":["flag:UH"]}
```

From `backend/`, import reviewed text, or derive a candidate from an existing named, evidence-backed rules correction. The second command reads the stored proof, policy, protocol, evidence digest and finding revision. The candidate includes the affected fields to check. Its procedure can be superseded by importing another version.

```sh
python manage.py lessons import procedures.jsonl --actor alice
python manage.py lessons draft-from-review INCIDENT_ID pool-check 1 --family pool-review --actor alice
python manage.py lessons approve pool-check 1 --actor alice --reason "Passed the reviewed transfer cases"
python manage.py lessons revoke pool-check 1 --actor alice --reason "Withdrawn after a counterexample"
python manage.py lessons export
```

Promotion requires the Django permission `persistence.promote_lesson` plus the `sre` group or the procedure's scoped `owner:<service>` group. An active superuser can also promote. Use the deployment's normal staff user administration to assign the permission. These commands run on the trusted operator host. An identical import is idempotent, and changing a published version's contents requires a new version. Exports contain candidate-source documents. Reimporting an export requires fresh approval.

## Judge walkthrough with corrected Case A

The [two demonstration candidates](../backend/examples/judge-lesson-candidates.jsonl) adapt public training fixtures I and M into checks for the release's payment policy. They are protocol-independent and intentionally contain no expected Case A finding or patch. Version 2 matches the stock corrected Case A snapshot under the merged paging policy. Import and approve that version for a new walkthrough. Earlier versions stay in the lesson history, and retrieval requires an exact policy match.

From the repository root, use an existing named SRE or service owner in place of `alice`. For a fresh local demonstration, a trusted administrator can grant the scoped reviewer's explicit lesson-promotion permission once with the command below. The normal operator provisioning command in the release README creates the named SRE or owner account.

```sh
docker compose exec api1 python manage.py shell -c "from django.contrib.auth import get_user_model; from django.contrib.auth.models import Permission; get_user_model().objects.get(username='alice').user_permissions.add(Permission.objects.get_by_natural_key('promote_lesson','persistence','lesson'))"
```

Inspect both procedures and their training provenance before approving them.

```sh
docker compose exec api1 python manage.py lessons import examples/judge-lesson-candidates.jsonl --actor alice
docker compose exec api1 python manage.py lessons approve demo-caller-overflow-check 3 --actor alice --reason "Reviewed public training-I procedure for the demonstration"
docker compose exec api1 python manage.py lessons approve demo-payment-verification 3 --actor alice --reason "Reviewed public training-M procedure for the demonstration"
```

Start a **new** `corrected/scenario-A` incident in the authenticated operator workspace **after both approvals**, using the routed model workflow and the full 02:05 Dhaka evidence cutoff. The case's earlier historical clock and the new incident's operational memory cutoff serve different purposes. The Investigator can retrieve the caller-overflow check. Once its finding passes validation, the Planner can retrieve the payment verification check. The operator's **Lesson retrieval history** shows each version and mode. In `shadow`, both hits can be inspected and neither reaches the provider. To compare delivery, set `LESSON_RETRIEVAL_MODE=on` in the Compose environment, recreate the worker with `docker compose up -d worker`, and start another new incident. The **Agent decisions** table displays **Guidance sent** beside the version IDs actually present in the request after packet-size limits. Open the current evidence citations to see what supports the finding. Hosted calls require valid provider credentials; the repository's RAG integration test exercises both lookups without them.

## Compare retrieval strategies

With `LESSON_EVAL_CAPTURE=1` and `LESSON_RETRIEVAL_MODE=shadow`, freeze the approved bank and start independent episodes. `LESSON_HELD_OUT_FAMILIES` excludes declared source families from both ranking legs. The worker preserves the eligible exact-match ranks, PostgreSQL full-text ranks, exact cosine ranks, capture mode, source family inventory and a bank digest. The default exact rank first orders applicable procedures by the number of observed prerequisites. In live retrieval, equal-weight reciprocal rank fusion returns up to three versions. Vector-only suggestions stay in shadow while `LESSON_VECTOR_MIN_SIMILARITY` is blank. Encoder failure uses text lookup with the same filters.

```sh
python manage.py lessons export-ranks > ranks.jsonl
python -m tools.evaluate_retrieval --ranks ranks.jsonl --labels independent-labels.jsonl
```

The evaluator alone reads independent labels. Label a captured lookup with `lookup_id`, `split` (`development` or `heldout`), `family` and `relevant` (a list of lesson-version UUIDs, empty for a no-match query). Include positives and no-match questions in both splits. Variants of a mechanism belong in the same family. Use a different family from the admitted lesson's source when testing generalization. Captures must share a service, bank digest, ranker and encoder profile and must have run both retrieval legs.

The evaluator selects a cosine cutoff on development queries only. A qualifying cutoff must retain a correct vector-only hit and produce zero false suggestions on development no-match queries. It reports recall@3, precision and false suggestions with counts for exact, text, vector and hybrid ranks, both overall and by family. Evaluate the incident outcome independently before switching on guidance. Set `LESSON_VECTOR_MIN_SIMILARITY` to the accepted report's `cosine_threshold` and `LESSON_CALIBRATED_BANK_DIGEST` to its `bank_digest`. The bank fingerprint covers the service, eligible approved corpus, embedding readiness, held-out exclusions, ranker and encoder profile. A new or changed bank requires a new calibration before vector-only matches reach either model. The retrieval receipt records the threshold and calibration status. Keep shadow mode when the held-out comparison is inconclusive.
