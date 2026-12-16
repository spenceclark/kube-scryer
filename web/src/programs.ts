// The model is asked for one program per message, starting with `root =`. Sometimes it writes a
// sentence first, or several programs at once, the later ones often named root2 and root3. The
// parser draws one program only, and an unmatched quote in a sentence (it's) makes it draw nothing.

const DEFINITION = /^\$?[A-Za-z_]\w*[ \t]*=(?!=)/m;
// Two messages in a row can be joined without a line break: `a = Text("x")root = Card([...])`.
const ROOT = /(?:^|(?<=\)))(root\d*)[ \t]*=(?!=)/gm;
const STRING = /"(?:\\.|[^"\\\n])*"/g;
const DIVIDERS_AT_END = /(?:\s*^[ \t]*(?:-{3,}|`{3}\S*)[ \t]*$)+\s*$/m;

/** The programs in one message, each ready for the renderer. Complete or still streaming. */
export function programs(text: string): string[] {
  const start = text.search(DEFINITION);
  if (start < 0) return [];
  const body = text.slice(start);
  const cuts = [0];
  let seenRoot = false;
  for (const { index, 1: name } of body.matchAll(ROOT)) {
    const line = body.slice(body.lastIndexOf("\n", index - 1) + 1, index);
    if (line.replace(STRING, "").includes('"')) continue; // it is text inside a string
    const before = body.slice(cuts.at(-1), index).replace(STRING, "");
    // `root = Card([root2])` uses root2 as an ordinary name.
    const used = name !== "root" && new RegExp(`\\b${name}\\b`).test(before);
    if (seenRoot && !used) cuts.push(index);
    seenRoot = true;
  }
  return cuts.map((from, i) =>
    body.slice(from, cuts[i + 1]).replace(DIVIDERS_AT_END, "").trimEnd().replace(/^root\d+/, "root"),
  );
}
