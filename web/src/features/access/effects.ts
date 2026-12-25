import { groupBy, uniqBy } from "es-toolkit";
import type { ChangePreviewDetail, EffectDetail } from "@/generated/types.gen";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages.gen";
import { subjectKey } from "@/navigation/access";
import { subjectName, type AccessDirectory } from "./directory";

type Item = { node: string; note?: string };
type Outcome = { gained: Item[]; lost: Item[]; kept: Item[] };

/** What a change does, one entry per outcome with everyone it is the same for. */
export function outcomes(
  effects: ChangePreviewDetail["effects"],
  directory: AccessDirectory,
): (Outcome & { names: string[] })[] {
  const subjects = Object.values(
    groupBy(effects, (effect) => subjectKey(effect.subject) ?? ""),
  ).flatMap((places) =>
    places.slice(0, 1).map(({ subject }) => ({
      name: subjectName(subject),
      outcome: {
        gained: merge(places, "gained", directory),
        lost: merge(places, "lost", directory),
        kept: uniqBy(
          places.flatMap(({ kept }) => kept),
          (decision) => decision.node,
        ).map((decision) => ({ node: decision.node, note: directory.source(decision, subject) })),
      },
    })),
  );
  return Object.values(groupBy(subjects, ({ outcome }) => JSON.stringify(outcome))).flatMap(
    (alike) =>
      alike
        .slice(0, 1)
        .map(({ outcome }) => ({ names: alike.map(({ name }) => name), ...outcome })),
  );
}

/** Join a subject's places, noting a permission that changes only in some of them. */
function merge(
  places: EffectDetail[],
  pick: "gained" | "lost",
  directory: AccessDirectory,
): Item[] {
  const nodes = groupBy(
    places.flatMap((place) => place[pick].map((node) => ({ node, place }))),
    ({ node }) => node,
  );
  return Object.entries(nodes).map(([node, found]) => {
    const servers = found.flatMap(({ place }) =>
      place.guild_id === null || "guild_id" in place.subject
        ? []
        : [directory.serverName(place.guild_id)],
    );
    if (servers.length === found.length)
      return { node, note: m.accessOnlyIn({ server: formatList(servers) }) };
    // Kept in a server, as through a Discord role, so only the website changes.
    const kept = places.some((place) => place.kept.some((decision) => decision.node === node));
    return kept ? { node, note: m.accessOnlyIn({ server: m.accessWebsite() }) } : { node };
  });
}
