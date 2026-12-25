<script lang="ts">
  import { groupBy } from "es-toolkit";
  import type { HolderDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { subjectKey } from "@/navigation/access";
  import MetaList from "@/ui/content/MetaList.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import { subjectHref, subjectName, type AccessDirectory } from "./directory";

  /** Who a permission is allowed or denied to and why, naming the server when it is only there. */
  type Props = {
    label: string;
    holders: HolderDetail[];
    directory: AccessDirectory;
    /** Whether everyone has it unless denied. */
    everyone?: boolean;
  };
  let { label, holders, directory, everyone = false }: Props = $props();

  const rows = $derived(
    Object.entries(groupBy(holders, (holder) => subjectKey(holder.subject) ?? "")).flatMap(
      ([key, places]) => {
        const anywhere = places.find((place) => place.guild_id === null);
        return (anywhere === undefined ? places : [anywhere]).map((place) => ({
          id: `${key}:${place.guild_id ?? ""}`,
          subject: place.subject,
          facts: [
            directory.source(place.decision, place.subject),
            ...(place.guild_id === null || "guild_id" in place.subject
              ? []
              : [m.accessOnlyIn({ server: directory.serverName(place.guild_id) })]),
          ],
        }));
      },
    ),
  );
</script>

<List surface divided {label}>
  {#if everyone}<ListItem
      density="compact"
      title={m.accessEveryone()}
      description={m.accessSourceDefault()}
    />{/if}
  {#each rows as { id, subject, facts } (id)}
    <ListItem density="compact" title={subjectName(subject)} href={subjectHref(subject)}>
      {#snippet meta()}<MetaList items={facts} />{/snippet}
    </ListItem>
  {/each}
</List>
