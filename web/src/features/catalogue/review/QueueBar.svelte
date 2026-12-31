<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Text from "@/ui/content/Text.svelte";

  /**
   * Where a submission is in the review queue, what it waits for, and the way to its neighbours.
   * `toggle` shows or hides the list beside it.
   */
  type Props = {
    status?: string;
    position: { current: number; total: number } | null;
    previousHref: string | null;
    nextHref: string | null;
    toggle: { href: string; hidden: boolean };
  };
  let { status, position, previousHref, nextHref, toggle }: Props = $props();
</script>

<Layout pattern="split" gap="sm" data-in-place class="text-sm">
  <Text as="span" size="sm" weight="semibold">{status}</Text>
  <Layout as="nav" pattern="cluster" gap="md" aria-label={m.listPosition()}>
    {#if position}<Text as="span" size="sm" tone="muted" numeric
        >{m.listPositionCount({
          current: String(position.current),
          total: String(position.total),
        })}</Text
      >{/if}
    <InlineButton href={previousHref ?? ""} disabled={previousHref === null} data-hotkey="["
      >{m.commonPrevious()}</InlineButton
    >
    <InlineButton href={nextHref ?? ""} disabled={nextHref === null} data-hotkey="]"
      >{m.commonNext()}</InlineButton
    >
    <!-- A narrow screen keeps the list in a sheet, so there is nothing to hide. -->
    <InlineButton href={toggle.href} class={toggle.hidden ? undefined : "@max-3xl:hidden"}
      >{toggle.hidden ? m.reviewListShow() : m.reviewListHide()}</InlineButton
    >
  </Layout>
</Layout>
