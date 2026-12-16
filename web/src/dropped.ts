import { createParser } from "@openuidev/react-lang";
import { library } from "./library";
import { programs } from "./programs";
import { isAlias, placeSections } from "./unplaced";

const schema = library.toJSONSchema();
const parser = createParser(schema, "Card");

interface CardSchema {
  properties: { children: { items: { anyOf: { $ref: string }[] } } };
}
const card = (schema.$defs as unknown as { Card: CardSchema }).Card;
const allowed = new Set(
  card.properties.children.items.anyOf.map(({ $ref }) => $ref.slice($ref.lastIndexOf("/") + 1)),
);

/** The programs in a finished message, with sections the model forgot to place put back. */
export function sections(text: string): string[] {
  return programs(text).map((program) => placeSections(program, parser, allowed));
}

/**
 * Parts of an answer that the renderer silently leaves out: invalid components, names that were
 * never defined, and unused definitions that are not sections. The user has to know they exist.
 * A second name for something else (`b = a`) holds nothing of its own, so it is not a part.
 */
export function droppedParts(text: string): string[] {
  return sections(text).flatMap((program) => {
    const { errors, unresolved, orphaned } = parser.parse(program).meta;
    const broken = errors.filter((e) => e.severity !== "warning").map((e) => e.component || "block");
    return [...broken, ...unresolved, ...orphaned.filter((name) => !isAlias(program, name))];
  });
}
