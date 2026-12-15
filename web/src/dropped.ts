import { createParser } from "@openuidev/react-lang";
import { library } from "./library";

const parser = createParser(library.toJSONSchema(), "Card");

/**
 * Parts of an answer that the renderer silently leaves out: invalid components, names that were
 * never defined, and definitions nothing refers to. The user has to know they exist.
 */
export function droppedParts(program: string): string[] {
  if (!program.trim()) return [];
  const { errors, unresolved, orphaned } = parser.parse(program).meta;
  const broken = errors.filter((e) => e.severity !== "warning").map((e) => e.component || "block");
  return [...broken, ...unresolved, ...orphaned];
}
