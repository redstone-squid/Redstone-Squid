<script lang="ts">
  import type { RecordHolderChange } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { holderBuild } from "@/features/catalogue/builds/presentation";
  import { recordHref } from "./presentation";
  import { recordMeasurements, valueText } from "@/features/catalogue/measurements";
  import { linkPreview } from "@/features/catalogue/links";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * Records that recently gained holders: the record, who took it, whom they tied with or
   * replaced, and the deciding value on each side as published. Holders that are no longer
   * public are left out.
   */
  type Props = { changes: RecordHolderChange[] };
  let { changes }: Props = $props();

  const relation = {
    new: m.recordsChangeNew,
    tied: m.recordsChangeTying,
    broken: m.recordsChangeReplacing,
    joined_frontier: m.recordsChangeJoinedFrontier,
  } satisfies Record<RecordHolderChange["kind"], unknown>;

  /** The holders the change added, and the ones it tied with or replaced. */
  const holderSides = (change: RecordHolderChange) => {
    const before = new Set(change.previous_holder_build_ids);
    const holders = change.holders ?? [];
    return {
      added: holders.filter((holder) => !before.has(holder.build_id)),
      others:
        change.kind === "joined_frontier"
          ? []
          : change.kind === "tied"
            ? holders.filter((holder) => before.has(holder.build_id))
            : (change.previous_holders ?? []),
    };
  };

  const value = (change: RecordHolderChange) => {
    const now = recordMeasurements(change)[0]?.value;
    const before = recordMeasurements({ ...change, metrics: change.previous_metrics })[0]?.value;
    if (now === undefined) return undefined;
    if (before === undefined) return now;
    return m.recordsChangeValue({ value: valueText(now), previous: valueText(before) });
  };
</script>

<Section title={m.recordsRecentChanges()}>
  <List label={m.recordsRecentChanges()}>
    {#each changes as change (`${String(change.record_id)}:${change.published_at}`)}
      {@const shown = value(change)}
      <ListItem density="compact">
        {#snippet title()}
          <Link
            href={recordHref(change)}
            hoverCard={linkPreview.record(change)}
            variant="standalone">{change.catalogue_name.inline}</Link
          >
        {/snippet}
        {#snippet meta()}
          {#if typeof shown === "object"}<Timestamp {...shown} />{:else if shown !== undefined}<span
              >{shown}</span
            >{/if}
          <span>{m.catalogueDate({ date: change.published_at })}</span>
        {/snippet}
        <Layout pattern="cluster" gap="xs" align="center">
          {@const sides = holderSides(change)}
          <RecordHolder holders={sides.added.map(holderBuild)} />
          <Text as="span" size="sm" tone="muted">{relation[change.kind]()}</Text>
          <RecordHolder holders={sides.others.map(holderBuild)} linked={false} />
        </Layout>
      </ListItem>
    {/each}
  </List>
</Section>
