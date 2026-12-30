<script lang="ts">
  import type { PublicBuildSummary, MultiSizeRecordRef } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import DoorSizeTable, { type DoorSizeRow } from "./DoorSizeTable.svelte";
  import { multiSizeDestination } from "./presentation";
  import UnsettledDoors from "./UnsettledDoors.svelte";

  /**
   * A door record at other sizes: the `rows` nearest its own, `all` of them behind a summary line
   * when there are more, and links to the records over many sizes that include it. Renders
   * nothing when there is no other size to show.
   */
  type Props = {
    rows: DoorSizeRow[];
    all?: DoorSizeRow[];
    spans: MultiSizeRecordRef[];
    edition: "Java" | "Bedrock";
    unsettled?: PublicBuildSummary[];
  };
  let { rows, all = rows, spans, edition, unsettled = [] }: Props = $props();
  // A single size that is this record's own repeats the page.
  const tabled = $derived(rows.some((row) => row.current !== true || row.href === undefined));
</script>

{#if tabled || spans.length > 0 || unsettled.length > 0}
  <Section title={m.recordOtherSizes()}>
    <Layout pattern="stack" gap="md">
      {#if tabled}
        <DoorSizeTable {rows} caption={m.recordOtherSizes()} />
      {/if}
      {#if all.length > rows.length}
        <Disclosure summary={m.recordAllSizes()}>
          <DoorSizeTable rows={all} caption={m.recordAllSizes()} />
        </Disclosure>
      {/if}
      {#if spans.length > 0}
        <Layout pattern="cluster" gap="md">
          <Text as="span" size="sm" tone="muted">{m.recordsSpanSizes()}</Text>
          {#each spans as span (span.record_id)}
            <Text as="span" size="sm"
              ><Link href={multiSizeDestination({ ...span, edition }).href()}
                >{span.catalogue_name.inline}</Link
              ></Text
            >
          {/each}
        </Layout>
      {/if}
      <UnsettledDoors builds={unsettled} />
    </Layout>
  </Section>
{/if}
