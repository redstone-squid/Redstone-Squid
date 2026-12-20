/**
 * Tags a reviewed name probably meant. Names reach review because they match no tag name or
 * alias once case and spacing are ignored, so this also ignores punctuation and accepts small
 * typos and a name that contains the tag's, such as "full-seamless" or "Fully seamless" for
 * Full Seamless.
 */

export type TagChoice = { key: string; name: string; aliases: string[] };

const MIN_SCORE = 0.7;

/** The best `limit` matches for `name`, best first. */
export function similarTags(name: string, tags: TagChoice[], limit = 2): TagChoice[] {
  const target = normalize(name);
  if (target === "") return [];
  return tags
    .map((tag) => ({
      tag,
      score: Math.max(...[tag.name, ...tag.aliases].map((label) => similarity(target, label))),
    }))
    .filter(({ score }) => score >= MIN_SCORE)
    .toSorted((a, b) => b.score - a.score)
    .slice(0, limit)
    .map(({ tag }) => tag);
}

function normalize(text: string): string {
  return text.toLocaleLowerCase().replaceAll(/[^\p{L}\p{N}]/gu, "");
}

function similarity(target: string, label: string): number {
  const other = normalize(label);
  if (other === "") return 0;
  if (other === target) return 1;
  const edits = 1 - distance(target, other) / Math.max(target.length, other.length);
  // Containment catches extra words ("seamless door"), but three letters match too much.
  const [short, long] = target.length < other.length ? [target, other] : [other, target];
  return short.length >= 4 && long.includes(short) ? Math.max(edits, 0.75) : edits;
}

/** Levenshtein distance. */
function distance(a: string, b: string): number {
  let previous = Array.from({ length: b.length + 1 }, (_, index) => index);
  for (let i = 1; i <= a.length; i++) {
    const current = [i];
    for (let j = 1; j <= b.length; j++) {
      current[j] = Math.min(
        (previous[j] ?? 0) + 1,
        (current[j - 1] ?? 0) + 1,
        (previous[j - 1] ?? 0) + (a[i - 1] === b[j - 1] ? 0 : 1),
      );
    }
    previous = current;
  }
  return previous[b.length] ?? 0;
}
