// Adds to each answer in a dev/benchmark.py results file the parts the renderer would leave out.
//   node scripts/dropped.mjs FILE.jsonl [FILE.jsonl ...]
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const server = await createServer({ root, logLevel: "error", server: { middlewareMode: true } });
try {
  const { droppedParts } = await server.ssrLoadModule("/src/dropped.ts");
  const { programs } = await server.ssrLoadModule("/src/programs.ts");
  for (const file of process.argv.slice(2)) {
    const rows = readFileSync(file, "utf8").split("\n").filter(Boolean).map(JSON.parse);
    for (const row of rows) {
      row.dropped = programs(row.answer).length ? droppedParts(row.answer) : ["everything"];
    }
    writeFileSync(file, rows.map((row) => `${JSON.stringify(row)}\n`).join(""));
    console.log(file, rows.filter((row) => row.dropped.length).length, "of", rows.length);
  }
} finally {
  await server.close();
}
