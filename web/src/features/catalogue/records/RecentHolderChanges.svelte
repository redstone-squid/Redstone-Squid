<script lang="ts">
  import type { RecordHolderChange } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { holderBuild } from "@/features/catalogue/builds/presentation";
  import { recordHref } from "./presentation";
  import { recordMeasurements, valueText } from "@/features/catalogue/measurements";
  import { linkPreview } from "@/features/catalogue/links";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * Records that recently gained holders: the record, who took it, whom they tied with or
   * replaced, and the deciding value on each side as published. Holders that are no longer
   * public are left out.
   *
   * One build often takes the same record under several sets of restrictions at once. Those are
   * one entry under the shortest name, with the others folded beneath it.
   */
  type Props = {
    changes: RecordHolderChange[];
    /** The most entries to show. */
    limit?: number;
  };
  let { changes, limit = Infinity }: Props = $props();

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

  const entries = $derived(
    Map.groupBy(changes, (change) =>
      JSON.stringify([
        change.criterion,
        change.kind,
        holderSides(change).added.map((holder) => holder.build_id),
        // Each set of restrictions has its own frontier, so who was on it before differs.
        change.kind === "joined_frontier" ? [] : change.previous_holder_build_ids,
      ]),
    )
      .values()
      .toArray()
      .map((group) =>
        group.toSorted((a, b) => a.catalogue_name.inline.length - b.catalogue_name.inline.length),
      )
      .slice(0, limit),
  );

  const value = (change: RecordHolderChange) => {
    const now = recordMeasurements(change)[0]?.value;
    const before = recordMeasurements({ ...change, metrics: change.previous_metrics })[0]?.value;
    if (now === undefined) return undefined;
    if (before === undefined) return now;
    return m.recordsChangeValue({ value: valueText(now), previous: valueText(before) });
  };
</script>

<List label={m.recordsRecentChanges()}>
  {#each entries as [change, ...others] (`${String(change?.record_id)}:${String(change?.published_at)}`)}
    {#if change}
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
        {#if others.length > 0}
          <Disclosure summary={m.recordsChangeOthers({ count: others.length })}>
            <Layout pattern="stack" gap="2xs">
              {#each others as other (`${String(other.record_id)}:${other.published_at}`)}
                <Link
                  href={recordHref(other)}
                  hoverCard={linkPreview.record(other)}
                  variant="standalone">{other.catalogue_name.inline}</Link
                >
              {/each}
            </Layout>
          </Disclosure>
        {/if}
      </ListItem>
    {/if}
  {/each}
</List>
