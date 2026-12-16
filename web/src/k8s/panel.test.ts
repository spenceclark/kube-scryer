import assert from "node:assert/strict";
import { test } from "node:test";
import { itemHealth, podHealth, statHealth } from "./health.ts";
import { gauge, question, shortName, splitLabel } from "./panel.ts";

test("the model cannot make a broken item look healthy", () => {
  assert.equal(itemHealth("CrashLoopBackOff", "ok", false), "bad");
  assert.equal(itemHealth("Running, not ready", "ok", false), "warn");
  assert.equal(itemHealth("Ready, cordoned", "ok", false), "warn");
  assert.equal(itemHealth("Running", "ok", true), "warn");
  assert.equal(itemHealth("1 ready endpoint", "ok", false), "unknown");
});

test("the tool can say that it is worse than the word suggests", () => {
  assert.equal(itemHealth("Short of replicas", "bad", false), "bad");
  assert.equal(itemHealth("Not ready", "bad", false), "bad");
});

test("healthy, finished and unknown items", () => {
  assert.equal(itemHealth("Healthy", "ok", false), "ok");
  assert.equal(itemHealth("Ready", undefined, false), "ok");
  assert.equal(itemHealth("Completed", "done", true), "done");
  assert.equal(itemHealth("Scaled to zero", "unknown", false), "unknown");
  assert.equal(itemHealth(undefined, "purple", false), "unknown");
});

test("a pod that runs but is not ready is no failure", () => {
  assert.equal(podHealth({ status: "Running", ready: false }), "warn");
  assert.equal(podHealth({ status: "Init:CrashLoopBackOff" }), "bad");
});

test("numbers that are news, and numbers that are not", () => {
  assert.equal(statHealth("Replicas ready", "2/2"), "ok");
  assert.equal(statHealth("Replicas ready", "1/2"), "warn");
  assert.equal(statHealth("Replicas ready", "0/1"), "bad");
  assert.equal(statHealth("Restarts", "54"), "bad");
  assert.equal(statHealth("Restarts", "0"), "unknown");
  assert.equal(statHealth("Active pods", "22"), "unknown");
});

test("usage as part of the limit", () => {
  const g = gauge({ usage: "30m", request: "100m", limit: "200m" }, "cpu");
  assert.deepEqual([g.label, g.used, g.requested, g.hot], ["15%", 15, 50, false]);
  assert.deepEqual(g.lines, ["30m in use", "100m requested", "200m limit"]);
});

test("usage that was not measured is never zero", () => {
  const g = gauge({ usage: null, request: "16Mi", limit: "32Mi" }, "memory");
  assert.deepEqual([g.label, g.used, g.requested], ["n/a", null, 50]);
  assert.equal(g.lines[0], "not measured");
});

test("no limit: against the request, without calling it hot", () => {
  const g = gauge({ usage: "300m", request: "100m" }, "cpu");
  assert.deepEqual([g.label, g.used, g.requested, g.hot], ["300%", 100, null, false]);
  assert.equal(gauge({ usage: "3m" }, "cpu").label, "3m");
});

test("close to the limit is hot", () => {
  assert.equal(gauge({ usage: "241.5Mi", limit: "256Mi" }, "memory").hot, true);
});

test("labels, names and questions", () => {
  assert.deepEqual(splitLabel("app.kubernetes.io/name=a=b"), { key: "app.kubernetes.io/name", value: "a=b" });
  assert.deepEqual(splitLabel("gpu"), { key: "gpu", value: "" });
  assert.equal(shortName("Pod", "crashloop-b587455b6-c2bqc"), "…c2bqc");
  assert.equal(shortName("Node", "workers-3t42l6-and-more"), "workers-3t42l6-and-more");
  assert.equal(question("Service", "front", "shop"), "Tell me about the Service front in shop");
  assert.equal(question("Node", "n1", "shop"), "Tell me about the Node n1");
});
