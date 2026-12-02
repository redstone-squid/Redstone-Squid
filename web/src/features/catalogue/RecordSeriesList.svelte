<script lang="ts">
  import type { RecordSeries, SeriesRecord } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import { doorOpeningName } from "./door-size";
  import {
    buildHref,
    buildName,
    holderBuild,
    recordHref,
    recordMeasurements,
  } from "./presentation";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * One criterion's records grouped into series: a section per pattern and restrictions, with a
   * row per size, smallest first. The section names what the rows share, so each row only says
   * its size, deciding value and holder. The holder's preview is large enough to recognise the
   * build and links to it; the rest of the row links to the record.
   */
  type Props = { series: RecordSeries[] };
  let { series }: Props = $props();

  // A record without a door opening or extender length falls back to its full name.
  const sizeLabel = ({ door_opening: opening, length, catalogue_name }: SeriesRecord) => {
    if (opening != null) return doorOpeningName(opening.width, opening.height, opening.depth);
    if (length != null) return m.recordsSeriesLength({ length });
    return catalogue_name.inline;
  };
</script>

<Layout pattern="stack" gap="xl">
  {#each series as group (`${String(group.version_id)}:${group.series_key}`)}
    <Section
      title={group.catalogue_name.formal.first_line}
      description={group.catalogue_name.formal.second_line ?? undefined}
    >
      <List class="@container">
        {#each group.records as record (record.record_id)}
          {@const holder = record.holders[0]}
          {@const value = recordMeasurements(record)[0]?.value}
          {#snippet preview()}
            {#if holder !== undefined}
              <!-- Raised above the row's stretched record link, as ListItem does for its body. -->
              <Link
                href={buildHref(holder.build_id)}
                class="relative z-sticky block"
                aria-label={buildName(holder)}
                title={buildName(holder)}
              >
                <BuildPreview
                  build={holderBuild(holder)}
                  thumbnail="wide"
                  class="w-16 rounded-sm @sm:w-24 @lg:w-36"
                />
              </Link>
            {/if}
          {/snippet}
          {#snippet measurement()}
            <Text as="span" weight="semibold" numeric
              >{#if typeof value === "object"}<Timestamp {...value} />{:else}{value}{/if}</Text
            >
          {/snippet}
          <ListItem
            title={sizeLabel(record)}
            href={recordHref({ ...record, edition: group.edition })}
            leading={holder === undefined ? undefined : preview}
            trailing={value === undefined ? undefined : measurement}
          >
            {#if record.holders.length > 0}
              <RecordHolder holders={record.holders.map(holderBuild)} linked={false} />
            {:else}
              <Text as="span" size="sm" tone="muted">{m.recordNoneYet()}</Text>
            {/if}
            {#if record.holder_since !== null}
              <Text as="span" size="xs" tone="muted"
                >{m.recordSince({ date: record.holder_since })}</Text
              >
            {/if}
          </ListItem>
        {/each}
      </List>
    </Section>
  {/each}
</Layout>
