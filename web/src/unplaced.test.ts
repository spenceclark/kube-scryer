import assert from "node:assert/strict";
import { test } from "node:test";
import { createParser } from "@openuidev/react-lang";
import { isAlias, placeSections } from "./unplaced.ts";

const text = { type: "object", properties: { text: { type: "string" } }, required: ["text"] };
const list = (key: string) => ({ type: "object", properties: { [key]: { type: "array" } }, required: [key] });
const schema = { $defs: { Card: list("children"), Text: text, Row: list("cells"), Follow: list("items"), Ask: text } };
const parser = createParser(schema as unknown as Parameters<typeof createParser>[0], "Card");
const allowed = new Set(["Text", "Row", "Follow"]);
const place = (program: string) => placeSections(program, parser, allowed);

test("a program without loose sections is untouched", () => {
  const program = 'root = Card([a])\na = Text("x")';
  assert.equal(place(program), program);
});

test("a loose section goes behind the one it was written after", () => {
  const rest = '\na = Text("x, ] y")\nnote = Text("z")\nb = Text("y")';
  assert.equal(place(`root = Card([a, b])${rest}`), `root = Card([a, note, b])${rest}`);
  assert.equal(place(`root = Card([\n  a,\n  b\n])${rest}`), `root = Card([a, note, b])${rest}`);
});

test("a section comes with its parts, which are not placed on their own", () => {
  const rest = '\na = Text("x")\nq = Ask("why?")\nt = Text("in a row")\nf = Follow([q])\nr = Row([t])';
  assert.equal(place(`root = Card([a])${rest}`), `root = Card([a, f, r])${rest}`);
});

test("a section named like its component is placed", () => {
  const rest = '\na = Text("x")\nFollow = Follow([q])\nq = Ask("why?")';
  assert.equal(place(`root = Card([a])${rest}`), `root = Card([a, Follow])${rest}`);
});

test("what a card cannot hold, and broken sections, stay out", () => {
  const program = 'root = Card([a])\na = Text("x")\nq = Ask("why?")\nv = [1, 2]\nbad = Text()';
  assert.equal(place(program), program);
});

test("a card that is not a plain list is left alone", () => {
  const program = 'root = Card(all)\nall = [a]\na = Text("x")\nb = Text("y")';
  assert.equal(place(program), program);
});

test("tells a second name for a part from a part", () => {
  const program = "root = Card([a])\na = Text(\"x\")\nb = a\nc = [1, 2]";
  assert.equal(isAlias(program, "b"), true);
  assert.equal(isAlias(program, "a"), false);
  assert.equal(isAlias(program, "c"), false);
});
