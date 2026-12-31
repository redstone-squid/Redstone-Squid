<script lang="ts">
  import type { Snippet } from "svelte";
  import * as m from "@/locales/messages.gen";
  import {
    REVIEW_GROUPS,
    reviewQueueHref,
    type ReviewGroup,
    type ReviewQueueKey,
  } from "@/navigation/review";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import { queueLabels } from "./queues";

  /**
   * The review pages' navigation: a tab for each kind of work, then the queues under the open
   * one. A tab counts its queues only where people are waiting. `counts` holds the queues the
   * viewer may read, and `children` sits at the end of the second row, or fills it.
   */
  type Props = { counts: Record<string, number>; current: ReviewQueueKey; children?: Snippet };
  let { counts, current, children }: Props = $props();

  const labels = {
    submissions: m.reviewGroupSubmissions,
    reports: m.reviewGroupReports,
    cleanup: m.reviewGroupCleanup,
    tags: m.reviewGroupTags,
  } satisfies Record<ReviewGroup, () => string>;
  const groups = $derived(
    (Object.keys(REVIEW_GROUPS) as ReviewGroup[])
      .map((group) => ({
        group,
        queues: REVIEW_GROUPS[group].filter((key) => Object.hasOwn(counts, key)),
      }))
      .filter(({ queues }) => queues.length > 0),
  );
  const open = $derived(groups.find(({ queues }) => queues.includes(current)));
  const waiting = (group: ReviewGroup, queues: readonly ReviewQueueKey[]) => {
    const count = queues.reduce((total, key) => total + (counts[key] ?? 0), 0);
    return count > 0 && (group === "submissions" || group === "reports")
      ? m.reviewCount({ count })
      : undefined;
  };
</script>

<Layout pattern="stack" gap="md" class="@container">
  <Tabs
    label={m.reviewQueues()}
    items={groups.flatMap(({ group, queues }) => {
      const [first] = queues;
      const busiest = queues.find((key) => (counts[key] ?? 0) > 0) ?? first;
      return busiest === undefined
        ? []
        : [
            {
              label: labels[group](),
              href: reviewQueueHref(busiest),
              current: group === open?.group,
              count: waiting(group, queues),
            },
          ];
    })}
  />
  {#if open && open.queues.length > 1}
    <Layout pattern="split" gap="sm">
      <SegmentedControl
        label={labels[open.group]()}
        items={open.queues.map((key) => ({
          label:
            (counts[key] ?? 0) > 0
              ? m.reviewQueueCounted({ queue: queueLabels[key](), count: counts[key] ?? 0 })
              : queueLabels[key](),
          href: reviewQueueHref(key),
          current: key === current,
        }))}
      />
      {@render children?.()}
    </Layout>
  {:else}
    {@render children?.()}
  {/if}
</Layout>
