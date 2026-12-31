<script lang="ts">
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import { queuedTitle, waitingSince } from "./waiting";
  import type { ReviewItem } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { reviewReasonLabel, statusLabel } from "@/locales/review";
  import MetaList from "@/ui/content/MetaList.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";

  /** The submissions of a review queue, each opening beside the list, with what it waits for. */
  type Props = {
    items: (ReviewItem & { href: string })[];
    label: string;
    /** The submission shown beside the list. */
    current?: string;
  };
  let { items, label, current }: Props = $props();
</script>

<div data-in-place>
  <List {label}>
    {#each items as item (item.id)}
      {@const queued = item.submission}
      <ListItem
        density="compact"
        title={queuedTitle(item)}
        href={item.href}
        current={item.id === current}
        description={queued
          ? queued.reason === null
            ? statusLabel(queued.submission.status)
            : reviewReasonLabel(queued.reason)
          : undefined}
      >
        {#snippet leading()}
          {#if item.build}<div class="w-16">
              <BuildPreview build={item.build} thumbnail="wide" class="rounded-xs" />
            </div>{/if}
        {/snippet}
        {#snippet meta()}
          {#if queued}<MetaList
              size="xs"
              items={[
                ...(queued.submission.kind === "edit" ? [m.submissionEdit()] : []),
                queued.reason === null
                  ? m.submissionSubmittedOn({ date: queued.submission.submitted_at })
                  : waitingSince(queued.submission.submitted_at),
              ]}
            />{/if}
        {/snippet}
      </ListItem>
    {/each}
  </List>
</div>
