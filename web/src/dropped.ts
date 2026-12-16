import { createParser } from "@openuidev/react-lang";
import { library } from "./library";
import { programs } from "./programs";

const parser = createParser(library.toJSONSchema(), "Card");

/**
 * Parts of an answer that the renderer silently leaves out: invalid components, names that were
 * never defined, and definitions nothing refers to. The user has to know they exist.
 */
export function droppedParts(text: string): string[] {
  return programs(text).flatMap((program) => {
    const { errors, unresolved, orphaned } = parser.parse(program).meta;
    const broken = errors.filter((e) => e.severity !== "warning").map((e) => e.component || "block");
    return [...broken, ...unresolved, ...orphaned];
  });
}
