import assert from "node:assert/strict";
import { test } from "node:test";
import { age } from "./age.ts";

const now = Date.UTC(2026, 11, 15, 12);
const after = (minutes: number) => age(now - minutes * 60_000, now);
const DAY = 24 * 60;

test("ages read naturally at every scale", () => {
  assert.equal(after(0), "just now");
  assert.equal(after(-1), "just now");
  assert.equal(after(5), "5m ago");
  assert.equal(after(59.9), "59m ago");
  assert.equal(after(60), "1h ago");
  assert.equal(after(DAY), "1 day ago");
  assert.equal(after(3 * DAY), "3 days ago");
  assert.equal(after(14 * DAY), "2 weeks ago");
  assert.equal(after(60 * DAY), "2 months ago");
  assert.equal(after(400 * DAY), "1 year ago");
});
