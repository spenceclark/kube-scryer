import assert from "node:assert/strict";
import { test } from "node:test";
import type { Run } from "./api.ts";
import { dollars, duration, summary, total } from "./totals.ts";

const run = (
  seconds: number,
  input: number | null,
  cost: number | null,
  status: Run["status"] = "complete",
): Run => ({
  id: "r",
  question_id: "q",
  status,
  started_at: 1000,
  finished_at: 1000 + seconds,
  model: "m",
  usage:
    input === null
      ? null
      : {
          requests: 1,
          input_tokens: input,
          cache_read_tokens: 0,
          cache_write_tokens: 0,
          output_tokens: 1000,
          cost_usd: cost,
        },
  warnings: [],
});

test("one answer", () => {
  assert.equal(summary(total([run(11.8, 51_300, 0.0294)])), "12s · 52.3K tokens · $0.029");
});

test("several answers add up", () => {
  const both = total([run(50, 9_000, 0.02), run(40, 9_000, 0.03)]);
  assert.equal(summary(both), "1m 30s · 20K tokens · $0.050");
});

test("what is not known is left out, never shown as zero", () => {
  assert.equal(summary(total([run(2.3, null, null, "partial")])), "2.3s");
  assert.equal(summary(total([run(5, 9_000, null)])), "5.0s · 10K tokens");
  assert.equal(total([run(5, 9_000, 0.02), run(5, 9_000, null)]).cost, null);
  assert.equal(total([run(5, 9_000, 0.02), run(5, null, null)]).unmeasured, 1);
});

test("a stopped answer is a lower bound", () => {
  const stopped = total([run(5, 9_000, 0.02, "partial")]);
  assert.equal(summary(stopped), "5.0s · at least 10K tokens · at least $0.020");
});

test("amounts and times stay readable at every size", () => {
  assert.deepEqual([0.00001, 0.0048, 0.0294, 0.294, 2.94].map(dollars), [
    "under $0.0001",
    "$0.0048",
    "$0.029",
    "$0.29",
    "$2.94",
  ]);
  assert.deepEqual([4.26, 9.97, 59.6, 125].map(duration), ["4.3s", "10s", "1m 0s", "2m 5s"]);
});
