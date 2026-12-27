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
  import { linkPreview } from "@/features/catalogue/links";
  import { beatsPrevious, changeValue, groupChanges, holderSides } from "./holder-changes";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * Records that recently gained holders: the record, who took it, whom they tied with or
   * beat, and the deciding value. A build that moved up because the previous holder left the
   * record is shown as holding it now. Holders that are no longer public are left out.
   *
   * One build often takes the same record under several sets of restrictions at once. Those are
   * one entry under the shortest name, with the others folded beneath it.
   */
  type Props = { changes: RecordHolderChange[] };
  let { changes }: Props = $props();

  const relation = {
    new: m.recordsChangeNew,
    tied: m.recordsChangeTying,
    broken: m.recordsChangeReplacing,
    joined_frontier: m.recordsChangeJoinedFrontier,
  } satisfies Record<RecordHolderChange["kind"], unknown>;

  const entries = $derived(
    groupChanges(changes, (change) =>
      JSON.stringify([
        change.criterion,
        change.kind,
        holderSides(change).added.map((holder) => holder.build_id),
        // Each set of restrictions has its own frontier, so who was on it before differs.
        change.kind === "joined_frontier" ? [] : change.previous_holder_build_ids,
      ]),
    ),
  );
</script>

<List label={m.recordsRecentChanges()}>
  {#each entries as [change, ...others] (`${String(change?.record_id)}:${String(change?.published_at)}`)}
    {#if change}
      {@const shown = changeValue(change)}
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
          {#if change.kind === "broken" && !beatsPrevious(change)}
            <Text as="span" size="sm" tone="muted">{m.recordsChangeNowHeldBy()}</Text>
            <RecordHolder holders={sides.added.map(holderBuild)} />
          {:else}
            <RecordHolder holders={sides.added.map(holderBuild)} />
            <Text as="span" size="sm" tone="muted">{relation[change.kind]()}</Text>
            <RecordHolder holders={sides.others.map(holderBuild)} linked={false} />
          {/if}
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
