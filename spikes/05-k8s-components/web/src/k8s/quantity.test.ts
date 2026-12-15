// Run: node --experimental-strip-types src/k8s/quantity.test.ts
import assert from "node:assert/strict";
import { formatUnit, parseQuantity, toUnit } from "./quantity.ts";

const cases: [unknown, "cpu" | "memory", number | null][] = [
  ["250m", "cpu", 250],
  ["0.25", "cpu", 250],
  ["2", "cpu", 2000],
  ["1.5", "cpu", 1500],
  ["100000u", "cpu", 100],
  ["256Mi", "memory", 256],
  ["0.5Gi", "memory", 512],
  ["1Gi", "memory", 1024],
  ["128974848", "memory", 123],
  ["129M", "memory", 129e6 / 2 ** 20],
  ["1e3", "cpu", 1_000_000],
  [0.5, "cpu", 500],
  ["", "cpu", null],
  ["abc", "cpu", null],
  ["12 Mi", "memory", null],
  [null, "memory", null],
  [undefined, "cpu", null],
  ["<script>", "cpu", null],
];
for (const [raw, kind, want] of cases) {
  const got = toUnit(raw, kind);
  if (want === null) assert.equal(got, null, `${String(raw)} -> null`);
  else assert.ok(got !== null && Math.abs(got - want) < 1e-6, `${String(raw)} ${kind}: got ${got}, want ${want}`);
}
assert.equal(parseQuantity("Infinity"), null);
assert.equal(formatUnit(850, "cpu"), "850m");
assert.equal(formatUnit(2500, "cpu"), "2.5 cores");
assert.equal(formatUnit(736, "memory"), "736 MiB");
assert.equal(formatUnit(4096, "memory"), "4 GiB");
console.log(`quantity: ${cases.length + 5} assertions passed`);
