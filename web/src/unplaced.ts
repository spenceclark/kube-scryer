// A model sometimes defines a section and forgets to list it in `root = Card([...])`. The renderer
// then leaves it out. Here it is put back, after the section it was written behind.
import type { createParser } from "@openuidev/react-lang";

type Parser = Pick<ReturnType<typeof createParser>, "parse">;

const CARD = /^root[ \t]*=[ \t]*Card\([ \t]*\[/m;
const CALL = /^([A-Za-z_]\w*)[ \t]*=[ \t]*([A-Z]\w*)\(/gm;

/**
 * The program with every section in its card. Only for a program that is complete. `allowed` are the
 * components a card can hold: a table column or a single follow-up question is not a section.
 */
export function placeSections(program: string, parser: Parser, allowed: Set<string>): string {
  let orphans = parser.parse(program).meta.orphaned;
  if (orphans.length === 0) return program;
  const calls = [...program.matchAll(CALL)];
  const order = calls.map((m) => m[1]!);
  const kinds = new Map(calls.map((m) => [m[1]!, m[2]!]));
  let placed = program;
  // In the order they were written. A part of another section is no longer an orphan once that
  // section is placed, so sections that hold others go first.
  const used = new Set(orphans.flatMap((name) => names(definition(program, name) ?? "")));
  for (const name of order) {
    if (!orphans.includes(name) || used.has(name) || !allowed.has(kinds.get(name)!)) continue;
    const children = cardChildren(placed);
    if (!children) return placed;
    const before = order.slice(0, order.indexOf(name));
    const at = Math.max(0, ...children.items.map((item, i) => (before.includes(item) ? i + 1 : 0)));
    const items = [...children.items.slice(0, at), name, ...children.items.slice(at)];
    const next = placed.slice(0, children.from) + items.join(", ") + placed.slice(children.to);
    // A section that is itself broken stays out.
    const was = parser.parse(placed).meta;
    const now = parser.parse(next).meta;
    if (now.errors.length > was.errors.length || now.orphaned.includes(name)) continue;
    placed = next;
    orphans = now.orphaned;
  }
  return placed;
}

/** True for a second name for something else, such as `b = a`. */
export const isAlias = (program: string, name: string): boolean =>
  new RegExp(`^${name}[ \\t]*=[ \\t]*[a-z_]\\w*[ \\t]*$`, "m").test(program);

/** What `root = Card([...])` lists, and where that list starts and ends. */
function cardChildren(program: string): { items: string[]; from: number; to: number } | null {
  const start = CARD.exec(program);
  if (!start) return null;
  const from = start.index + start[0].length;
  const items: string[] = [];
  let depth = 0;
  let item = from;
  for (let i = from; i < program.length; i++) {
    const c = program[i]!;
    if (c === '"') i = endOfString(program, i);
    else if ("([{".includes(c)) depth++;
    else if (depth === 0 && (c === "," || c === "]")) {
      const text = program.slice(item, i).trim();
      if (text) items.push(text);
      if (c === "]") return { items, from, to: i };
      item = i + 1;
    } else if (")]}".includes(c)) depth--;
  }
  return null;
}

/** The right-hand side of a definition, which may take several lines. */
function definition(program: string, name: string): string | null {
  const start = new RegExp(`^${name}[ \\t]*=(?!=)`, "m").exec(program);
  if (!start) return null;
  const from = start.index + start[0].length;
  let depth = 0;
  for (let i = from; i < program.length; i++) {
    const c = program[i]!;
    if (c === '"') i = endOfString(program, i);
    else if ("([{".includes(c)) depth++;
    else if (")]}".includes(c)) depth--;
    else if (c === "\n" && depth <= 0) return program.slice(from, i);
  }
  return program.slice(from);
}

/** What an expression refers to. Names before a bracket are components: `x = Table([y])`. */
function names(expression: string): string[] {
  return expression.replace(/"(?:\\.|[^"\\])*"/g, "").match(/\b[A-Za-z_]\w*\b(?![ \t]*\()/g) ?? [];
}

function endOfString(text: string, open: number): number {
  for (let i = open + 1; i < text.length; i++) {
    if (text[i] === "\\") i++;
    else if (text[i] === '"') return i;
  }
  return text.length;
}
