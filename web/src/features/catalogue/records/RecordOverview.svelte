<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { lowercase } from "@/navigation/query";
  import Link from "@/ui/content/Link.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { listingName } from "@/features/catalogue/filters/restriction-names";
  import type { OverviewSection } from "./overview";
  import RecordCards from "./RecordCards.svelte";
  import { recordsRoute, restrictionQuery, type RecordsState } from "./records-route";

  /** The doors people look for most, a line of sizes each, leading to every record of its kind. */
  type Props = { url: URL; state: RecordsState; rows: OverviewSection[] };
  let { url, state, rows }: Props = $props();
  const nav = $derived(recordsRoute(state.edition).at(url));
</script>

<Layout pattern="stack" gap="xl">
  {#each rows as { row, records }, index (index)}
    {@const name = listingName({ kind: "door", ...row })}
    <Section title={name}>
      {#snippet actions()}
        <Link
          href={nav.update({
            door_type: row.door_orientation === null ? null : lowercase(row.door_orientation),
            ...restrictionQuery({ ...state, ...row }),
          })}
          variant="standalone"
          aria-label={m.recordsSeeAllNamed({ name })}>{m.recordsSeeAll()}</Link
        >
      {/snippet}
      <RecordCards
        {records}
        recordScope={{ edition: state.edition, scope: state.version }}
        sized
        strip
        priority={index === 0}
      />
    </Section>
  {/each}
</Layout>
