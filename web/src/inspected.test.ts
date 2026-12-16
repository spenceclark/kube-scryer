import assert from "node:assert/strict";
import { test } from "node:test";
import { atLeast, bytes, pretty, reduction, steps, UNKNOWN, type InspectedRun, type Step } from "./inspected.ts";

test("sizes never turn unknown into zero", () => {
  assert.equal(bytes(0), "0 B");
  assert.equal(bytes(null), UNKNOWN);
  assert.equal(bytes(186_400), "186.4 kB");
  assert.equal(atLeast(bytes(null), false), UNKNOWN);
  assert.equal(atLeast(bytes(10), false), "at least 10 B");
});

test("a reduction is never rounded up, and can be an increase", () => {
  assert.equal(reduction(0.99999), "99.9% smaller");
  assert.equal(reduction(-0.5), "50% larger");
  assert.equal(reduction(null), UNKNOWN);
});

const step = (name: string, at: number, attributes: Step["attributes"] = {}): Step => ({
  id: String(at), parent: null, name, started_at: at, ended_at: at + 1, failed: false, attributes,
});

test("steps are in the order they started, and retries are named", () => {
  const spans = [
    step("invoke_agent", 0),
    step("chat", 5, { "kubescryer.inference.attempts": 3 }),
    step("execute_tool", 3, {
      "gen_ai.tool.name": "list_resources",
      "kubescryer.resource.kind": "Pod",
      "kubescryer.policy.decision": "allowed",
      "kubescryer.payload.original_bytes": 2000,
      "kubescryer.payload.projected_bytes": 100,
    }),
    step("chat", 1),
  ];
  const found = steps({ spans } as unknown as InspectedRun);
  assert.deepEqual(found.map((s) => s.label), [
    "Model request 1",
    "Lookup: list_resources (Pod)",
    "Model request 2, 3 attempts",
  ]);
  assert.equal(found[1]?.note, "2.0 kB read, 100 B given to the model");
});

test("a cut body is not reformatted", () => {
  assert.equal(pretty('{"a": 1'), null);
  assert.equal(pretty('{"a":1}'), '{\n  "a": 1\n}');
});
