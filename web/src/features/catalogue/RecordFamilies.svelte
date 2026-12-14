<script lang="ts">
  import { groupBy } from "es-toolkit";
  import type { BuildTitle, RecordFamily, RecordHolderSummary } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import { buildName, holderBuild, recordHref, releaseRangeText } from "./presentation";

  /**
   * Records by family, each family's titles differing only in restrictions. A family of one
   * title is one row named in full. A larger one lists its titles by their restrictions under
   * when they were held: now, in older releases, or formerly. With `holders`, as on a creator's
   * page, each family shows the builds holding it.
   */
  type Props = { families: RecordFamily[]; holders?: RecordHolderSummary[] };
  let { families, holders }: Props = $props();
  const holderById = $derived(new Map((holders ?? []).map((holder) => [holder.build_id, holder])));

  const isNow = (title: BuildTitle) =>
    title.all_time === true || (title.aliases ?? []).includes("up_to_date");
  const standing = (title: BuildTitle) =>
    isNow(title)
      ? m.recordFamilyNow()
      : (title.releases ?? []).length > 0
        ? formatList((title.releases ?? []).map((range) => releaseRangeText(range)))
        : m.recordFormer();
  // Titles arrive ordered by standing, so each standing's titles are adjacent.
  const standings = (titles: BuildTitle[]) =>
    Object.entries(groupBy(titles, standing)).map(([label, group]) => ({ label, titles: group }));
  const familyHolders = (family: RecordFamily) =>
    [...new Set(family.titles.map((title) => title.build_id))].flatMap(
      (id) => holderById.get(id ?? -1) ?? [],
    );
</script>

<List>
  {#each families as family (`${family.name.inline}|${family.criterion}|${family.edition}`)}
    {@const shown = familyHolders(family)}
    {@const description = shown.length > 0 ? formatList(shown.map(buildName)) : undefined}
    {#snippet thumbnail()}
      {#if shown[0]}
        <BuildPreview build={holderBuild(shown[0])} thumbnail="square" class="size-10 rounded-xs" />
      {/if}
    {/snippet}
    {#if family.titles.length === 1 && family.titles[0]}
      {@const title = family.titles[0]}
      {#snippet when()}
        {#if isNow(title) && title.since != null}
          {m.recordSince({ date: title.since })}
        {:else if !isNow(title) && title.since != null && title.until != null}
          {m.recordHeldRange({ from: title.since, until: title.until })}
        {:else if !isNow(title)}
          {standing(title)}
        {/if}
      {/snippet}
      <ListItem
        title={title.catalogue_name.inline}
        href={recordHref(title)}
        {description}
        leading={shown.length > 0 ? thumbnail : undefined}
        meta={isNow(title) && title.since == null ? undefined : when}
      />
    {:else}
      <ListItem
        title={family.name.inline}
        {description}
        leading={shown.length > 0 ? thumbnail : undefined}
      >
        <Layout pattern="stack" gap="2xs">
          {#each standings(family.titles) as { label, titles } (label)}
            <Layout pattern="cluster" gap="xs">
              <Text as="span" size="sm" tone="muted">{label}</Text>
              {#each titles as title, index (title.record_id)}
                <Text as="span" size="sm"
                  ><Link href={recordHref(title)} title={title.catalogue_name.inline}
                    >{(title.restrictions ?? []).length > 0
                      ? formatList(title.restrictions ?? [])
                      : m.recordFamilyUnrestricted()}</Link
                  >{index < titles.length - 1 ? " ·" : ""}</Text
                >
              {/each}
            </Layout>
          {/each}
        </Layout>
      </ListItem>
    {/if}
  {/each}
</List>
