<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import Table from "@lucide/svelte/icons/table";
  import Bell from "@lucide/svelte/icons/bell";
  import User from "@lucide/svelte/icons/user";
  import Keyboard from "@lucide/svelte/icons/keyboard";
  import AppearanceMenu from "@/layouts/AppearanceMenu.svelte";
  import * as m from "@/locales/messages-navigation.gen";
  import Button from "@/ui/actions/Button.svelte";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import Breadcrumbs from "@/ui/navigation/Breadcrumbs.svelte";
  import NavList from "@/ui/navigation/NavList.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import type { Contrast, Theme } from "@/ui/themes";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  let theme = $state<Theme>();
  let contrast = $state<Contrast>();

  // Stands in for the site's script, which also saves the choice. Importing that script, or the
  // parsers it uses, would split its bundle and slow every page.
  function switchAppearance(event: SubmitEvent): void {
    event.preventDefault();
    if (!(event.submitter instanceof HTMLButtonElement)) return;
    const { name, value } = event.submitter;
    if (name === "theme") theme = value === "system" ? undefined : (value as Theme);
    else contrast = value === "system" ? undefined : (value as Contrast);
    document.documentElement.setAttribute(`data-${name}`, value);
  }

  // Each specimen needs its own name: several navigation landmarks share this page.
  let preview = $state("render");
  let unit = $state("ticks");
  let vote = $state<string>();

  const labels = (nav: string) => ({ nav, previous: m.commonPrevious(), next: m.commonNext() });
</script>

<Story name="Breadcrumbs" source="navigation/Breadcrumbs">
  <Breadcrumbs
    label={m.storyBreadcrumb()}
    items={[
      { label: m.navBuilds(), href: "#breadcrumbs" },
      { label: m.storyDoors(), href: "#breadcrumbs" },
      { label: m.storyCopperBolt55() },
    ]}
  />
</Story>

<Story name="Tabs" source="navigation/Tabs" description={m.storyTabsDescription()}>
  <Variant label={m.storyLinkMode()}>
    <Tabs
      label={m.storySearchScope()}
      items={[
        { label: m.storyAll(), href: "#tabs", current: true, count: "312" },
        { label: m.navBuilds(), href: "#tabs-builds", count: "280" },
        { label: m.navRecords(), href: "#tabs-records", count: "32" },
        { label: m.storyDoors(), href: "#tabs-doors", disabled: true },
      ]}
    >
      {#snippet end()}<Button size="sm" iconEnd={ChevronDown}>{m.storyAllTime()}</Button>{/snippet}
    </Tabs>
  </Variant>
  <Variant label={m.storyPanelMode()}>
    <Tabs
      mode="panel"
      label={m.storyPreview()}
      bind:value={preview}
      items={[
        { id: "render", label: m.storyRender() },
        { id: "schematic", label: m.storySchematic(), count: "3" },
        { id: "video", label: m.storyVideo(), disabled: true },
      ]}
    >
      {#snippet panel(tab)}
        <p class="text-sm text-fg-muted">{m.storyTabPreview({ tab: tab.label.toLowerCase() })}</p>
      {/snippet}
    </Tabs>
  </Variant>
</Story>

<Story name="SegmentedControl" source="navigation/SegmentedControl">
  <Variant label={m.storyLinkMode()}>
    <SegmentedControl
      label={m.storyView()}
      items={[
        { label: m.storyCards(), href: "#segmentedcontrol", current: true, icon: LayoutGrid },
        { label: m.storyTable(), href: "#segmentedcontrol-table", icon: Table },
      ]}
    />
    <SegmentedControl
      iconOnly
      label={m.storyResultsView()}
      items={[
        { label: m.storyCards(), href: "#segmentedcontrol", current: true, icon: LayoutGrid },
        { label: m.storyTable(), href: "#segmentedcontrol-table", icon: Table },
      ]}
    />
  </Variant>
  <Variant label={m.storyLinkModeMenu()}>
    <SegmentedControl
      label={m.recordsCriterion()}
      items={[{ label: m.storyCards(), href: "#segmentedcontrol", current: true }]}
    >
      {#snippet more()}
        <Menu
          nojs
          label={m.recordsCriterionMore()}
          trigger={{ label: m.recordsCriterionMore(), variant: "segment", current: false }}
          items={[{ label: m.storyTable(), href: "#segmentedcontrol-table" }]}
        />
      {/snippet}
    </SegmentedControl>
  </Variant>
  <Variant label={m.storyRadioModeSmall()}>
    <SegmentedControl
      mode="radio"
      label={m.storyDurationUnit()}
      name="unit"
      bind:value={unit}
      items={[
        { label: m.storyTicks(), value: "ticks" },
        { label: m.storySeconds(), value: "seconds" },
        { label: m.storyMinutes(), value: "minutes", disabled: true },
      ]}
    />
  </Variant>
  <Variant label={m.storyRadioModeNoChoice()}>
    <SegmentedControl
      mode="radio"
      label={m.storyYourVote()}
      name="vote"
      bind:value={vote}
      items={[
        { label: m.storyApprove(), value: "approve" },
        { label: m.storyReject(), value: "reject" },
      ]}
    />
  </Variant>
  <Variant label={m.storySubmitMode()}>
    <form method="get" action="#segmentedcontrol">
      <SegmentedControl
        mode="submit"
        label={m.storyView()}
        name="view"
        value="cards"
        items={[
          { label: m.storyCards(), value: "cards", icon: LayoutGrid },
          { label: m.storyTable(), value: "table", icon: Table },
        ]}
      />
    </form>
  </Variant>
</Story>

<Story name="NavList" source="navigation/NavList">
  <NavList
    label={m.storyAccount()}
    class="max-w-64"
    groups={[
      {
        heading: m.storyAccount(),
        items: [
          { label: m.storyProfile(), href: "#navlist", current: true, icon: User },
          { label: m.storyNotifications(), href: "#navlist-notifications", count: "3", icon: Bell },
        ],
      },
    ]}
  />
</Story>

<Story
  name="Pagination"
  source="navigation/Pagination"
  description={m.storyPaginationDescription()}
>
  <Variant label={m.storyPreviousAndNext()}>
    <Pagination
      prevHref="#pagination-prev"
      nextHref="#pagination-next"
      labels={labels(m.navPagination())}
    />
  </Variant>
  <Variant label={m.storyFirstPage()}>
    <Pagination nextHref="#pagination-next" labels={labels(m.storyFirstPage())} />
  </Variant>
  <Variant label={m.storyNumbered()}>
    <Pagination
      prevHref="#pagination-1"
      nextHref="#pagination-3"
      labels={labels(m.storyNumberedPages())}
      pages={[
        { label: "1", href: "#pagination-1", name: m.storyPage1() },
        { label: "2", href: "#pagination-2", name: m.storyPage2(), current: true },
        { label: "3", href: "#pagination-3", name: m.storyPage3() },
      ]}
    />
  </Variant>
  <Variant label={m.storyManyPages()}>
    <Pagination
      prevHref="#pagination-1"
      nextHref="#pagination-3"
      labels={labels(m.storyManyPages())}
      pages={[
        { label: "1", href: "#pagination-1", name: m.storyPage1() },
        { label: "2", href: "#pagination-2", name: m.storyPage2(), current: true },
        { label: "3", href: "#pagination-3", name: m.storyPage3() },
        null,
        { label: "16", href: "#pagination-16", name: m.storyPage16() },
      ]}
      jump={{
        action: "#pagination",
        hidden: [],
        page: 2,
        last: 16,
        label: m.storyPageNumber(),
        before: m.storyPageBefore(),
        after: m.storyPageAfter(),
      }}
    />
  </Variant>
</Story>

<Story
  name="AppearanceMenu"
  source="layouts/AppearanceMenu"
  description={m.storyAppearanceMenuDescription()}
>
  <div class="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm" onsubmit={switchAppearance}>
    <AppearanceMenu action="#appearancemenu" returnTo="/" {theme} {contrast} />
    <InlineButton icon={Keyboard}>{m.shortcutsTitle()}</InlineButton>
  </div>
</Story>
