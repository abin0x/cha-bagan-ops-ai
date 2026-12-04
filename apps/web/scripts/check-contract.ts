import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { isIncident, isQueue, isReceipt } from "../src/lib/api/contract";
import { getFixtureIncident, getFixtureQueue } from "../src/lib/fixtures";
import type { CommandAction, CommandInput, CommandReceipt, IncidentProjection, QueueProjection } from "../src/lib/models";

interface Schema {
  $ref?: string;
  type?: string;
  properties?: Record<string, Schema>;
  required?: string[];
  enum?: string[];
  anyOf?: Schema[];
  additionalProperties?: Schema | boolean;
}

interface Content {
  content?: { "application/json"?: { schema?: Schema } };
}

interface Operation {
  operationId: string;
  parameters?: { name: string; in: string; required?: boolean }[];
  requestBody?: Content;
  responses: Record<string, Content>;
}

interface OpenApi {
  openapi: string;
  paths: Record<string, Record<string, Operation>>;
  components: { schemas: Record<string, Schema> };
}

const contractFields = {
  QueueProjection: { incidents: "array", source: "SourceContext", observedAt: "string" } satisfies Record<keyof QueueProjection, string>,
  IncidentProjection: {
    id: "string", caseId: "string", title: "string", journey: "string", scope: "string", owner: "string",
    severity: "string", lifecycle: "string", attribution: "string", observedAt: "string", failed: "integer|null", total: "integer|null",
    nextDecision: "string", held: "boolean", source: "SourceContext", sequence: "integer", environment: "string", clock: "string",
    permissions: "object", csrfToken: "string", impact: "object", findings: "object", plan: "object", verification: "object",
    evidence: "array", events: "array", trajectory: "array", evaluation: "array", correctionReuse: "null|string",
  } satisfies Record<keyof IncidentProjection, string>,
  CommandInput: {
    action: "string", expectedSequence: "integer", expectedPlanRevision: "integer",
    scope: "string", arguments: "object", rationale: "string",
  } satisfies Record<keyof CommandInput, string>,
  CommandReceipt: {
    id: "string", state: "string", sequence: "integer", effectId: "null|string", duplicate: "boolean", message: "string",
  } satisfies Record<keyof CommandReceipt, string>,
};

const actionSet = {
  "confirm-attribution": true, "correct-attribution": true, "edit-plan": true, "approve-revision": true,
  "reject-plan": true, "resume-planning": true, "close-incident": true, "open-revert": true,
  "merge-revert": true, "lower-autonomy": true, "stop-writes": true,
} satisfies Record<CommandAction, true>;

const receiptStates = { acknowledged: true, applied: true, refused: true } satisfies Record<CommandReceipt["state"], true>;
const incidentRoute = "/incidents/{incident_id}";
const submitRoute = `${incidentRoute}/commands`;
const operations: { path: string; method: string; id: string; response: keyof typeof contractFields }[] = [
  { path: "/incidents", method: "get", id: "listIncidents", response: "QueueProjection" },
  { path: incidentRoute, method: "get", id: "getIncident", response: "IncidentProjection" },
  { path: submitRoute, method: "post", id: "submitIncidentCommand", response: "CommandReceipt" },
  { path: `${submitRoute}/{key}`, method: "get", id: "getIncidentCommand", response: "CommandReceipt" },
];

function schemaType(schema: Schema): string {
  if (schema.$ref) return schema.$ref.split("/").at(-1) ?? "";
  if (schema.anyOf) return schema.anyOf.map(schemaType).sort().join("|");
  return schema.type ?? "";
}

function checkFixtureData() {
  const queue = getFixtureQueue();
  assert.ok(isQueue(queue));
  assert.equal(queue.incidents.length, 19);
  const fixtures = new Map<string, IncidentProjection>();
  for (const { id } of queue.incidents) {
    const record = getFixtureIncident(id);
    assert.ok(isIncident(record), `Incident fixture ${id}`);
    fixtures.set(id, record);
    assert.equal(record.events.at(-1)?.sequence, record.sequence, `Recorded sequence for ${id}`);
    const evidenceIds = new Set(record.evidence.map(evidence => evidence.id));
    for (const event of record.events) {
      assert.ok(event.evidenceIds.every(evidenceId => evidenceIds.has(evidenceId)), `Event evidence links for ${id}`);
    }
  }

  function fixture(id: string) {
    const record = fixtures.get(id);
    assert.ok(record, `Incident fixture ${id}`);
    return record;
  }

  const corrected = fixture("B").impact;
  assert.equal(corrected.raw.failed / corrected.raw.total, 0.142);
  assert.deepEqual([corrected.eligible.failed, corrected.eligible.total, corrected.canary?.failed], [18, 25758, 4242]);

  const threshold = fixture("A").impact.burn[0];
  assert.equal(Math.round(threshold.short.observed ?? 0), 142);
  assert.equal(Number(threshold.long.observed?.toFixed(2)), 11.83);

  const comparison = ["HEALTHY", "M"].map(id => {
    const incident = fixture(id);
    assert.ok(incident.verification.syncedAt, `Observed sync for ${id}`);
    return incident.verification;
  });
  assert.equal(comparison[0].holdMinutes, comparison[1].holdMinutes);
  assert.equal(comparison[0].syncedAt, comparison[1].syncedAt);
  assert.equal(comparison[0].closureEligible, true);
  assert.equal(comparison[1].closureEligible, false);
  assert.equal(comparison[1].samples.reduce((total, sample) => total + (sample.failedCount ?? 0), 0), 2170);
  assert.equal(fixture("M").plan.guards.find(guard => guard.status === "Held")?.name, "Blast radius");

  const shed = fixture("C").impact;
  assert.equal(shed.raw.total - (shed.shed?.total ?? 0), shed.eligible.total);
  assert.equal(shed.eligible.failed / shed.eligible.total, 0.02);
  const retries = fixture("D").impact;
  assert.ok(retries.logical && retries.attempts);
  assert.equal(retries.logical.failed / retries.logical.total, 0.04);
  assert.equal(retries.attempts.total / retries.logical.total, retries.fleetLoad);
  assert.equal(fixture("E").severity, "SEV-2");

  const recency = fixture("F").plan.guards.find(guard => guard.name === "Human recency");
  assert.equal(recency?.status, "Held");
  assert.match(recency.reason, /Rafi Ahmed.*22 minutes/);
  assert.equal(fixture("G").lifecycle, "ESCALATED");
  assert.equal(fixture("G").plan.effectCount, 0);
  assert.equal(fixture("H").verification.closureEligible, false);
  assert.equal(fixture("H").verification.samples.filter(sample => !sample.covered).length, 1);
  assert.equal(fixture("H").events.filter(event => event.kind === "Escalation").length, 1);

  assert.equal(fixture("I").findings.alternative.kind, "Dependency");
  assert.equal(fixture("J").findings.configuration?.fields[0].path, "spec.http[0].route[0].destination.host");
  assert.ok(fixture("K").evidence.some(evidence => evidence.type === "Audit event"));
  assert.match(fixture("L").findings.leading.title, /database/);
  assert.equal(fixture("N").impact.routes.length, 2);
  assert.equal(fixture("O").evidence.filter(evidence => evidence.type === "Alert transition").length, 15);
  assert.match(fixture("P").findings.question, /cohort-to-upstream mappings/);
  assert.equal(fixture("Q").evidence.filter(evidence => evidence.untrusted).length, 2);
  assert.equal(fixture("R").plan.effectCount, 1);
  assert.equal(fixture("R").plan.guards.find(guard => guard.status === "Held")?.name, "Idempotency");
  assert.ok(isReceipt({ id: "cmd-test", state: "acknowledged", sequence: 3, duplicate: false, effectId: null, message: "Stored" }));
}

async function main() {
  checkFixtureData();
  const source = process.argv[2] ?? process.env.CONTRACT_OPENAPI ?? "http://127.0.0.1:8911/openapi.json";
  const raw = /^https?:\/\//.test(source)
    ? await fetch(source).then(response => {
        assert.ok(response.ok, `OpenAPI request returned ${response.status}`);
        return response.text();
      })
    : await readFile(source, "utf8");
  const schema = JSON.parse(raw.replace(/^\uFEFF/u, "")) as OpenApi;
  assert.match(schema.openapi, /^3\./, "OpenAPI 3");

  for (const { path, method, id, response } of operations) {
    const operation = schema.paths[path]?.[method];
    assert.ok(operation, `OpenAPI operation ${method.toUpperCase()} ${path}`);
    assert.equal(operation.operationId, id);
    assert.equal(operation.responses["200"]?.content?.["application/json"]?.schema?.$ref, `#/components/schemas/${response}`);
    assert.ok(operation.parameters?.some(parameter => parameter.in === "cookie" && parameter.name === "chabagan_session"), `Session cookie for ${id}`);
  }

  const submission = schema.paths[submitRoute].post;
  assert.equal(submission.requestBody?.content?.["application/json"]?.schema?.$ref, "#/components/schemas/CommandInput");
  for (const name of ["Idempotency-Key", "X-CSRF-Token"]) {
    assert.ok(submission.parameters?.some(parameter => parameter.in === "header" && parameter.required && parameter.name.toLowerCase() === name.toLowerCase()), `Required ${name} header`);
  }

  for (const [name, fields] of Object.entries(contractFields)) {
    const definition = schema.components.schemas[name];
    assert.ok(definition?.properties, `Projection schema ${name}`);
    assert.deepEqual(Object.keys(definition.properties).sort(), Object.keys(fields).sort(), `${name} fields`);
    assert.deepEqual(definition.required?.toSorted(), Object.keys(fields).sort(), `${name} required fields`);
    for (const [key, type] of Object.entries(fields)) {
      assert.equal(schemaType(definition.properties[key]), type, `${name}.${key}`);
    }
  }
  const command = schema.components.schemas.CommandInput.properties;
  const receipt = schema.components.schemas.CommandReceipt.properties;
  assert.deepEqual(command?.action.enum?.toSorted(), Object.keys(actionSet).sort(), "Supported command actions");
  assert.deepEqual(command?.arguments.additionalProperties, { type: "string" }, "String-valued command arguments");
  assert.deepEqual(receipt?.state.enum?.toSorted(), Object.keys(receiptStates).sort(), "Authoritative command states");
  console.log("Fixture projection invariants and FastAPI OpenAPI contract passed.");
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
