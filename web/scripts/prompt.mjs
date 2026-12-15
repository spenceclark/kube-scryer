// Generates the model's component prompt from src/library.ts.
//   node scripts/prompt.mjs           writes the file the server loads
//   node scripts/prompt.mjs --check   fails when that file is stale (part of the build)
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const web = fileURLToPath(new URL("..", import.meta.url));
const target = join(web, "../server/src/kubescryer/openui_prompt.txt");
const cli = join(web, "node_modules/@openuidev/cli/dist/index.js");
const read = (path) => readFileSync(path, "utf8").replaceAll("\r\n", "\n");

const folder = mkdtempSync(join(tmpdir(), "ks-prompt-"));
try {
  const out = join(folder, "prompt.txt");
  const args = ["--no-telemetry", "generate", "src/library.ts", "--out", out, "--no-interactive"];
  args.push("--export", "library", "--prompt-options", "promptOptions");
  execFileSync(process.execPath, [cli, ...args], { cwd: web, stdio: ["ignore", "ignore", "inherit"] });
  const fresh = read(out);
  if (!process.argv.includes("--check")) {
    writeFileSync(target, fresh);
    console.log(`Wrote ${fresh.length} characters to openui_prompt.txt`);
  } else if (fresh !== read(target)) {
    console.error("openui_prompt.txt is stale. Run `npm run prompt` and commit the result.");
    process.exitCode = 1;
  }
} finally {
  rmSync(folder, { recursive: true, force: true });
}
