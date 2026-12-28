import type { Group } from "./groups";
import { storyId } from "./story-id";

const sources = import.meta.glob<string>("./stories/*Stories.svelte", {
  query: "?raw",
  import: "default",
  eager: true,
});

/** The stories on a group's page, in order, read from its component's source. */
export function storiesOf(group: Group): { name: string; id: string }[] {
  const source =
    sources[`./stories/${group.charAt(0).toUpperCase()}${group.slice(1)}Stories.svelte`];
  return (source ?? "")
    .matchAll(/<Story\s+name="([^"]+)"/g)
    .map(([, name = ""]) => ({ name, id: storyId(name) }))
    .toArray();
}
