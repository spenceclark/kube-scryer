import assert from "node:assert/strict";
import { test } from "node:test";
import { programs } from "./programs.ts";

const ONE = 'root = Card([a])\na = TextContent("the root = word, and\\nroot2 = in a string")';
const TWO = "root = Card([b])\nb = TextContent()";

test("one program is untouched", () => {
  assert.deepEqual(programs(ONE), [ONE]);
});

test("a sentence before the program is dropped, quotes and all", () => {
  // The parser reads an unmatched quote as the start of a string that never ends.
  for (const sentence of ["It's done.", 'She said "done.', "Checked: a == b, replicas = 2."]) {
    assert.deepEqual(programs(`${sentence}\n\n${ONE}`), [ONE]);
  }
});

test("text without a program draws nothing", () => {
  assert.deepEqual(programs("It's still looking.\n---"), []);
  assert.deepEqual(programs(""), []);
});

test("root2 and root3 are programs of their own", () => {
  const text = `${ONE}\n\nroot2 = Card([b])\nb = TextContent()\n\n---\nroot3 = Card([])`;
  assert.deepEqual(programs(text), [ONE, TWO, "root = Card([])"]);
});

test("a second root is too, with a divider or a sentence between them", () => {
  for (const between of ["\n", "\n---\n\n", "\n```\n\n```openui-lang\n"]) {
    assert.deepEqual(programs(`${ONE}\n${between}${TWO}`), [ONE, TWO]);
  }
  // After a program a sentence does no harm, so it is left in.
  assert.deepEqual(programs(`${ONE}\n\nWhat's next.\n${TWO}`), [`${ONE}\n\nWhat's next.`, TWO]);
});

test("a root right behind the previous program starts a new one", () => {
  assert.deepEqual(programs(ONE + TWO), [ONE, TWO]);
  const text = 'root = Card([a])\na = TextContent("write f()root = Card([]) here")';
  assert.deepEqual(programs(text), [text]);
});

test("root2 stays where it is when the program uses it", () => {
  for (const text of ["root = Card([root2])\nroot2 = Card([])", "root = Card([x])\nx = [root2]\nroot2 = Y()"]) {
    assert.deepEqual(programs(text), [text]);
  }
});

test("definitions written before root are kept", () => {
  const text = "a = TextContent()\nroot = Card([a])";
  assert.deepEqual(programs(`It's here.\n${text}`), [text]);
});

test("every prefix of a streaming answer keeps what was already complete", () => {
  const text = `It's done.\n${ONE}\n\nroot2 = Card([b])\nb = TextContent()`;
  for (let end = text.indexOf("\nroot2") + 1; end <= text.length; end++) {
    const found = programs(text.slice(0, end));
    assert.ok(found[0]?.startsWith(ONE), `${end}`);
    assert.equal(found.length, end >= text.indexOf("\nroot2 =") + "\nroot2 =".length ? 2 : 1);
  }
});
