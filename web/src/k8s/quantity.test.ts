import assert from "node:assert/strict";
import { test } from "node:test";
import { formatUnit, parseQuantity, toUnit, type ResourceKind } from "./quantity.ts";

const cases: [unknown, ResourceKind, number | null][] = [
  ["250m", "cpu", 250],
  ["0.25", "cpu", 250],
  ["100000u", "cpu", 100],
  ["1e3", "cpu", 1_000_000],
  [0.5, "cpu", 500],
  ["0.5Gi", "memory", 512],
  ["128974848", "memory", 123],
  ["129M", "memory", 129e6 / 2 ** 20],
  ["376Ki", "memory", 376 / 1024],
  ["", "cpu", null],
  ["abc", "cpu", null],
  ["12 Mi", "memory", null],
  [null, "memory", null],
  [undefined, "cpu", null],
];

for (const [raw, kind, want] of cases) {
  test(`${String(raw)} as ${kind}`, () => {
    const got = toUnit(raw, kind);
    if (want === null) assert.equal(got, null);
    else assert.ok(got !== null && Math.abs(got - want) < 1e-6, `got ${got}`);
  });
}

test("formatting", () => {
  assert.equal(parseQuantity("Infinity"), null);
  assert.equal(formatUnit(850, "cpu"), "850m");
  assert.equal(formatUnit(2500, "cpu"), "2.5 cores");
  assert.equal(formatUnit(736, "memory"), "736 MiB");
  assert.equal(formatUnit(4096, "memory"), "4 GiB");
});
