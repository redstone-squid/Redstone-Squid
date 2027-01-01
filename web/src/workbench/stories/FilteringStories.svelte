<script lang="ts">
  import * as m from "@/locales/messages-filtering.gen";
  import BuildCard from "@/features/catalogue/builds/BuildCard.svelte";
  import Button from "@/ui/actions/Button.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import PatternIcon from "@/features/catalogue/tags/PatternIcon.svelte";
  import ActiveFilters from "@/ui/patterns/ActiveFilters.svelte";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPictures from "@/ui/patterns/FilterPictures.svelte";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import FilterRows from "@/ui/patterns/FilterRows.svelte";
  import FilterTags from "@/ui/patterns/FilterTags.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import Table from "@lucide/svelte/icons/table";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import ErrorState from "@/ui/feedback/ErrorState.svelte";
  import ResultsToolbar from "@/ui/patterns/ResultsToolbar.svelte";
  import ResultsView from "@/ui/patterns/ResultsView.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";
  import Variant from "./Variant.svelte";
  import { buildFixtures } from "@/workbench/fixtures";
  import type { workbench } from "@/workbench/appearance";
  import Story from "./Story.svelte";

  let { forms }: { forms: ReturnType<typeof workbench.filterForms> } = $props();

  const statuses = ["ready", "refreshing", "loading", "empty", "error"] as const;
  let resultsStatus = $state<(typeof statuses)[number]>("ready");
  const statusLabels = {
    ready: m.storyReady(),
    refreshing: m.storyRefreshing(),
    loading: m.storyLoading(),
    empty: m.storyEmpty(),
    error: m.storyErrorState(),
  };
</script>

<Story name="SearchBox" source="patterns/SearchBox" description={m.storySearchboxDescription()}>
  <Layout pattern="stack" gap="lg">
    <Variant label={m.storyPageSearchKeepingScope()}>
      <SearchBox
        {...forms.scopedSearch}
        label={m.storySearchBuildsAndRecords()}
        placeholder={m.storySearchPlaceholder()}
        submitLabel={m.navSearch()}
        clearLabel={m.navClearSearch()}
        value="flush"
      />
    </Variant>
    <Variant label={m.storyCompact()}>
      <SearchBox
        {...forms.search}
        label={m.navSearch()}
        submitLabel={m.navSearch()}
        clearLabel={m.navClearSearch()}
        compact
      />
    </Variant>
    <Variant label={m.storyRejectedQuery()}>
      <SearchBox
        {...forms.search}
        label={m.navSearch()}
        submitLabel={m.navSearch()}
        clearLabel={m.navClearSearch()}
        value="colour:red"
        error={m.storyUnknownFieldError()}
      />
    </Variant>
  </Layout>
</Story>

{#snippet filterFields()}
  <SelectField
    label={m.trialCategory()}
    name="category"
    value="door"
    options={[
      { value: "", label: m.storyAnyCategory() },
      { value: "door", label: m.workbenchPistonDoor() },
      { value: "extender", label: m.storyExtender() },
    ]}
  />
  <CheckField label={m.storyRecordHoldersOnly()} name="holders" value="1" checked />
{/snippet}

<Story
  name="FilterButton"
  source="patterns/FilterButton"
  description={m.storyFilterbuttonDescription()}
>
  <Layout pattern="cluster" gap="xs">
    <FilterButton label={m.trialCategory()} value={m.workbenchPistonDoor()}>
      <FilterPanel
        {...forms.scopedFilter}
        title={m.trialCategory()}
        applyLabel={m.storyApplyFilters()}
        resetLabel={m.storyReset()}
        children={filterFields}
      />
    </FilterButton>
    <FilterButton
      label={m.storyWidth()}
      value={m.storyAtLeast5()}
      active
      clearHref="#filterbutton-width"
      labels={{ clear: m.storyRemoveWidthAtLeast5() }}
    >
      {m.storyFilterbuttonPanel()}
    </FilterButton>
    <FilterButton label={m.storyDepth()} value={m.storyFilterbuttonAny()} muted>
      {m.storyFilterbuttonMutedPanel()}
    </FilterButton>
  </Layout>
</Story>

<Story
  name="FilterPanel"
  source="patterns/FilterPanel"
  description={m.storyFilterpanelDescription()}
>
  <Layout pattern="grid" min="card-wide">
    <Variant label={m.storyApplyButtonTwoActive()}>
      <FilterPanel
        {...forms.scopedFilter}
        title={m.storyFilters()}
        activeLabel={m.storyTwoActive()}
        applyLabel={m.storyApplyFilters()}
        resetLabel={m.storyReset()}
        children={filterFields}
      />
    </Variant>
  </Layout>
</Story>

<Story name="FilterTags" source="patterns/FilterTags">
  <FilterTags
    label={m.recordsPopular()}
    items={[
      { label: m.recordsFullSeamless(), href: "#filtertags-seamless", current: true },
      { label: m.recordsSlimeless(), href: "#filtertags-slimeless", current: false },
      { label: m.recordsObserverless(), href: "#filtertags-observerless", current: false },
    ]}
  />
</Story>

<Story name="FilterPictures" source="patterns/FilterPictures">
  <FilterPictures
    label={m.recordsFilterPattern()}
    items={[
      { value: "regular", label: m.recordsPatternRegular(), href: "#", current: false },
      { value: "vault", label: m.recordsPatternVault(), href: "#", current: true },
      { value: "lamp", label: m.recordsPatternLamp(), href: "#", current: false, disabled: true },
    ]}
  >
    {#snippet picture({ value })}<PatternIcon slug={value} />{/snippet}
  </FilterPictures>
</Story>

<Story name="FilterRow" source="patterns/FilterRow">
  <FilterBar name="workbench-row" data={null} onswap={() => undefined}>
    <FilterRow label={m.storyFilterTags()}>
      <FilterTags
        label={m.storyFilterTags()}
        items={[
          { label: m.recordsFullSeamless(), href: "#filterrow-seamless", current: true },
          { label: m.recordsSlimeless(), href: "#filterrow-slimeless", current: false },
        ]}
      />
    </FilterRow>
  </FilterBar>
</Story>

<Story name="FilterRows" source="patterns/FilterRows">
  <FilterBar name="workbench-rows" data={null} onswap={() => undefined}>
    <FilterRows toggleLabel={m.storyFiltersTwo()}>
      <FilterRow label={m.storyView()}>
        <SegmentedControl
          label={m.storyFilterrowsView()}
          items={[
            { label: m.storyCards(), href: "#filterrows", current: true },
            { label: m.storyTable(), href: "#filterrows-table" },
          ]}
        />
      </FilterRow>
      <FilterRow>
        <FilterButton label={m.storyWidth()} value={m.storyFilterbuttonAny()}>
          {m.storyFilterbuttonPanel()}
        </FilterButton>
      </FilterRow>
    </FilterRows>
  </FilterBar>
</Story>

{#snippet categoryField()}
  <SelectField
    label={m.trialCategory()}
    name="category"
    value="door"
    options={[
      { value: "", label: m.storyAnyCategory() },
      { value: "door", label: m.workbenchPistonDoor() },
      { value: "extender", label: m.storyExtender() },
    ]}
  />
{/snippet}

<Story name="FilterBar" source="patterns/FilterBar" description={m.storyFilterbarDescription()}>
  <FilterBar name="workbench" data={null} onswap={() => undefined}>
    <FilterButton label={m.trialCategory()} value={m.workbenchPistonDoor()}>
      <FilterPanel
        {...forms.scopedFilter}
        title={m.trialCategory()}
        applyLabel={m.storyApplyFilters()}
        children={categoryField}
      />
    </FilterButton>
  </FilterBar>
</Story>

<Story
  name="ActiveFilters"
  source="patterns/ActiveFilters"
  description={m.storyActivefiltersDescription()}
>
  <ActiveFilters
    items={[
      {
        label: m.workbenchPistonDoor(),
        removeLabel: m.storyRemovePistonDoor(),
        removeHref: "#activefilters-1",
      },
      {
        label: m.storyWidthAtLeast5(),
        removeLabel: m.storyRemoveWidthAtLeast5(),
        removeHref: "#activefilters-2",
      },
      {
        label: m.storyRecordHolders(),
        removeLabel: m.storyRemoveRecordHolders(),
        removeHref: "#activefilters-3",
      },
    ]}
    clearHref="#activefilters"
    labels={{ region: m.storyActiveFilters(), clear: m.storyClearAllFilters() }}
  />
</Story>

<Story
  name="ResultsToolbar"
  source="patterns/ResultsToolbar"
  description={m.storyResultstoolbarDescription()}
>
  <ResultsToolbar
    count={m.story312Builds()}
    sort={{
      label: m.storySortOrder(),
      current: m.storySortNewest(),
      options: [
        { label: m.storyNewest(), href: "#resultstoolbar-newest", current: true },
        { label: m.storyFastestOpening(), href: "#resultstoolbar-fastest" },
        { label: m.storySmallestVolume(), href: "#resultstoolbar-smallest" },
      ],
    }}
    view={{
      label: m.storyResultsView(),
      items: [
        { label: m.storyCards(), href: "#resultstoolbar-cards", current: true, icon: LayoutGrid },
        { label: m.storyTable(), href: "#resultstoolbar-table", icon: Table },
      ],
    }}
  >
    {#snippet extra()}<Button size="sm" variant="quiet">{m.storyFollowThisSearch()}</Button
      >{/snippet}
  </ResultsToolbar>
  <Variant label={m.storyCountOnlyLive()}>
    <ResultsToolbar count={m.storyOneRecord()} live />
  </Variant>
</Story>

<Story
  name="ResultsView"
  source="patterns/ResultsView"
  description={m.storyResultsviewDescription()}
>
  <SelectField
    label={m.storyResultsState()}
    width="md"
    bind:value={resultsStatus}
    options={statuses.map((status) => ({ value: status, label: statusLabels[status] }))}
  />
  <ResultsView
    view="cards"
    status={resultsStatus}
    busyLabel={m.storyLoadingBuilds()}
    id="story-results"
  >
    {#snippet cards()}
      <Layout as="ul" pattern="grid">
        {#each buildFixtures() as build (build.id)}
          <BuildCard {build} as="li" />
        {/each}
      </Layout>
    {/snippet}
    {#snippet empty()}
      <EmptyState
        title={m.storyNoBuildsMatchFlush()}
        description={m.storyRemoveAFilterOrSearchAll()}
      />
    {/snippet}
    {#snippet error()}
      <ErrorState
        title={m.storyBuildsCouldNotLoad()}
        retryLabel={m.storyTryAgain()}
        onRetry={() => (resultsStatus = "ready")}
      />
    {/snippet}
  </ResultsView>
  <Variant label={m.storyTableViewLoading()}>
    <ResultsView
      view="table"
      status="loading"
      busyLabel={m.storyLoadingRecords()}
      id="story-table-results"
    />
  </Variant>
</Story>
