<script lang="ts">
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import PanelLeftClose from "@lucide/svelte/icons/panel-left-close";
  import PanelLeftOpen from "@lucide/svelte/icons/panel-left-open";
  import * as m from "@/locales/messages.gen";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";

  /**
   * Which of the review queue's submissions are listed, what the open one waits for, where it is
   * among them, and the way to its neighbours. `toggle` shows or hides the list beside it.
   */
  type Props = {
    views: { label: string; href: string; current: boolean }[];
    status?: string;
    position: { current: number; total: number } | null;
    previousHref: string | null;
    nextHref: string | null;
    toggle?: { href: string; hidden: boolean };
  };
  let { views, status, position, previousHref, nextHref, toggle }: Props = $props();
</script>

<Layout pattern="split" gap="sm" data-in-place>
  <Layout pattern="cluster" gap="sm">
    <SegmentedControl label={m.reviewView()} items={views} />
    {#if status}<Text as="span" size="sm" weight="semibold">{status}</Text>{/if}
  </Layout>
  {#if toggle}
    <Layout as="nav" pattern="cluster" gap="2xs" aria-label={m.listPosition()}>
      {#if position}<Text as="span" size="sm" tone="muted" numeric
          >{m.listPositionCount({
            current: String(position.current),
            total: String(position.total),
          })}</Text
        >{/if}
      <IconButton
        icon={ChevronLeft}
        variant="quiet"
        size="sm"
        label={m.commonPrevious()}
        href={previousHref ?? ""}
        disabled={previousHref === null}
        data-hotkey="["
      />
      <IconButton
        icon={ChevronRight}
        variant="quiet"
        size="sm"
        label={m.commonNext()}
        href={nextHref ?? ""}
        disabled={nextHref === null}
        data-hotkey="]"
      />
      <!-- A narrow screen keeps the list in a sheet, so there is nothing to hide. -->
      <IconButton
        icon={toggle.hidden ? PanelLeftOpen : PanelLeftClose}
        variant="quiet"
        size="sm"
        label={toggle.hidden ? m.reviewListShow() : m.reviewListHide()}
        href={toggle.href}
        class={toggle.hidden ? undefined : "@max-3xl:hidden"}
      />
    </Layout>
  {/if}
</Layout>
