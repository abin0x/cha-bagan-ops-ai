import { writeFileSync } from "node:fs";
import { getFixtureIncident, getFixtureQueue } from "../src/lib/fixtures";

const queue = getFixtureQueue();
const incidents = Object.fromEntries(queue.incidents.map(({ id }) => [id, getFixtureIncident(id)]));
const output = `${JSON.stringify({ queue, incidents }, null, 2)}\n`;
const outputPath = process.argv[2];

if (outputPath) {
  writeFileSync(outputPath, output, "utf8");
} else {
  process.stdout.write(output);
}
