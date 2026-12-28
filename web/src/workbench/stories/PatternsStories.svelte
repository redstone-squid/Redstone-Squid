<script lang="ts">
  import * as m from "@/locales/messages-patterns.gen";
  import Bell from "@lucide/svelte/icons/bell";
  import Blocks from "@lucide/svelte/icons/blocks";
  import Ellipsis from "@lucide/svelte/icons/ellipsis";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Trophy from "@lucide/svelte/icons/trophy";
  import BuildCard from "@/features/catalogue/builds/BuildCard.svelte";
  import RecordCard from "@/features/catalogue/records/RecordCard.svelte";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import StickyBar from "@/ui/patterns/StickyBar.svelte";
  import RelatedLinks from "@/ui/patterns/RelatedLinks.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import ActiveFilters from "@/ui/patterns/ActiveFilters.svelte";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterMore from "@/ui/patterns/FilterMore.svelte";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import FilterRows from "@/ui/patterns/FilterRows.svelte";
  import FilterTags from "@/ui/patterns/FilterTags.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import Table from "@lucide/svelte/icons/table";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import ErrorState from "@/ui/feedback/ErrorState.svelte";
  import ConfirmDialog from "@/ui/patterns/ConfirmDialog.svelte";
  import ConfirmForm from "@/ui/patterns/ConfirmForm.svelte";
  import Switch from "@/ui/forms/Switch.svelte";
  import type { SaveState } from "@/ui/feedback/save-state";
  import type { MediaItem, MediaStatus } from "@/ui/patterns/media";
  import MediaUploader from "@/ui/patterns/MediaUploader.svelte";
  import FlashNotice from "@/ui/patterns/FlashNotice.svelte";
  import NavBar from "@/ui/patterns/NavBar.svelte";
  import CopyField from "@/ui/patterns/CopyField.svelte";
  import OneTimeSecret from "@/ui/patterns/OneTimeSecret.svelte";
  import StepFlow from "@/ui/patterns/StepFlow.svelte";
  import SettingsList from "@/ui/patterns/SettingsList.svelte";
  import ResultsToolbar from "@/ui/patterns/ResultsToolbar.svelte";
  import ResultsView from "@/ui/patterns/ResultsView.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import NavList from "@/ui/navigation/NavList.svelte";
  import Variant from "./Variant.svelte";
  import { buildFixtures, recordFixtures } from "@/workbench/fixtures";
  import Story from "./Story.svelte";

  import type { workbench } from "@/workbench/appearance";

  let { forms }: { forms: ReturnType<typeof workbench.patternForms> } = $props();

  // A frame readers can drag narrower, to watch a layout collapse at its own width. It clips
  // rather than scrolls, so the wheel keeps scrolling the page.
  const resizableFrame =
    "max-w-full min-w-0 resize-x overflow-hidden rounded-md border border-dashed border-line-strong p-4";
  const statuses = ["ready", "refreshing", "loading", "empty", "error"] as const;
  let revokeError = $state<string>();
  const wait = () => new Promise<void>((resolve) => setTimeout(resolve, 800));
  const saveLabels = {
    idle: "",
    dirty: m.storyUnsaved(),
    saving: m.storySaving(),
    saved: m.storySaved(),
    offline: m.storyOffline(),
    error: m.storyCouldNotSave(),
    conflict: m.storyChangedElsewhere(),
    retry: m.storyRetry(),
  };
  const settingStates = $state<Record<string, SaveState>>({
    dm: "idle",
    digest: "saved",
    mentions: "error",
  });
  async function saveSetting(id: string): Promise<void> {
    settingStates[id] = "saving";
    await wait();
    settingStates[id] = id === "mentions" ? "error" : "saved";
  }
  let media = $state<MediaItem[]>([
    {
      id: "front",
      name: "front-view.png",
      status: "ready",
      primary: true,
      thumb: { src: "/favicon.svg", width: 32, height: 32 },
    },
    { id: "open", name: "door-opening.mp4", status: "processing" },
    { id: "wiring", name: "wiring-closeup.png", status: "uploading", progress: 40 },
    { id: "huge", name: "full-build-render.png", status: "failed", error: m.storyLargerThan8Mb() },
    { id: "old", name: "old-screenshot.png", status: "removed" },
  ]);
  function setMedia(id: string, change: Partial<MediaItem>): void {
    media = media.map((item) => (item.id === id ? { ...item, ...change } : item));
  }
  const mediaStatus: Record<MediaStatus, string> = {
    queued: m.storyWaitingToUpload(),
    uploading: m.storyUploading(),
    processing: m.storyProcessing(),
    ready: m.storyReady(),
    failed: m.storyUploadFailed(),
    removed: m.storyRemoved(),
  };
  const mergeSteps = ["code", "preview", "confirm"];
  let mergeStep = $state("code");
  const stepLabels = {
    pending: m.storyNotStarted(),
    current: m.storyCurrentStep(),
    done: m.storyDone(),
    error: m.storyNeedsAttention(),
  };
  let resultsStatus = $state<(typeof statuses)[number]>("ready");
  const statusLabels = {
    ready: m.storyReady(),
    refreshing: m.storyRefreshing(),
    loading: m.storyLoading(),
    empty: m.storyEmpty(),
    error: m.storyErrorState(),
  };
</script>

<Story name="PageHeader" source="patterns/PageHeader" description={m.storyPageHeaderDescription()}>
  <PageHeader title={m.navRecords()} />
  <PageHeader
    title={m.storyCopperBolt55()}
    eyebrow={m.trialDoor()}
    description={m.storyAFastFlush55Door()}
    breadcrumbs={{
      label: m.storyBreadcrumb(),
      items: [{ label: m.navBuilds(), href: "#pageheader" }, { label: m.storyCopperBolt55() }],
    }}
  >
    {#snippet media()}<Avatar name="CircuitSage" size="lg" />{/snippet}
    {#snippet byline()}<Text size="sm" tone="muted">CircuitSage</Text>{/snippet}
    {#snippet meta()}<Badge tone="success" dot>{m.storyApproved()}</Badge>{/snippet}
    {#snippet actions()}<Button icon={Pencil}>{m.storyEdit()}</Button>{/snippet}
    {#snippet notice()}<Notice tone="warning">{m.storyPendingReviewByStaff()}</Notice>{/snippet}
  </PageHeader>
  <PageHeader title={m.storyCopperBolt55()} description={m.storyAFastFlush55Door()} pinActions>
    {#snippet actions()}<IconButton
        variant="quiet"
        icon={Ellipsis}
        label={m.storyMoreActions()}
      />{/snippet}
  </PageHeader>
</Story>

<Story
  name="RelatedLinks"
  source="patterns/RelatedLinks"
  description={m.storyRelatedlinksDescription()}
>
  {@const count = (value: number) => m.storyRelatedCount({ count: value })}
  {@const creator = "CircuitSage"}
  <Variant label={m.storyRelatedUnderHeader()}>
    <PageHeader
      title={creator}
      related={{
        label: m.storyRelatedToCreator(),
        items: [
          {
            label: m.storyRelatedBuilds({ count: 14 }),
            count: count(14),
            href: "#relatedlinks-builds",
            icon: Blocks,
          },
          {
            label: m.storyRelatedRecordBuilds({ count: 6 }),
            count: count(6),
            href: "#relatedlinks-held",
            icon: Trophy,
          },
        ],
      }}
    >
      {#snippet media()}<Avatar name={creator} size="lg" />{/snippet}
      {#snippet actions()}<Button variant="primary">{m.storyFollow()}</Button>{/snippet}
    </PageHeader>
  </Variant>
  <Variant label={m.storyRelatedZeroCounts()}>
    <RelatedLinks
      label={m.storyRelatedToTag()}
      items={[
        {
          label: m.storyRelatedBuilds({ count: 0 }),
          count: count(0),
          href: "#relatedlinks-tag-builds",
        },
        {
          label: m.storyRelatedRecords(),
          href: "#relatedlinks-tag-records",
        },
      ]}
    />
  </Variant>
  <Variant label={m.storyRelatedWithoutSection()}>
    <RelatedLinks
      label={m.buildRelated()}
      items={[
        {
          label: m.storyRelatedBuilds({ count: 0 }),
          count: count(0),
          icon: Blocks,
        },
        {
          label: m.storyRelatedRecords(),
          icon: Trophy,
        },
      ]}
    />
  </Variant>
</Story>

<Story name="Section" source="patterns/Section">
  <Layout pattern="grid" min="card-wide">
    <Section title={m.recordHolders()} panel level={3}>
      {#snippet actions()}<Button size="sm" variant="quiet">{m.storyViewAll()}</Button>{/snippet}
      <p class="text-sm">{m.storyCopperBolt55()}</p>
    </Section>
    <Section
      title={m.storyDoorEvidence()}
      description={m.storyAModeratorChecksTheEvidenceBeforeTheRecord()}
      panel
      level={3}
    >
      <p class="text-sm">{m.storyMeasuredWithATickCounterOnJava1()}</p>
    </Section>
  </Layout>
</Story>

<Story name="StickyBar" source="patterns/StickyBar" description={m.storyStickyBarDescription()}>
  <Variant label={m.storySticky()}>
    <div class="grid max-h-48 overflow-y-auto rounded-sm border border-line px-4 pb-4">
      <StickyBar>
        {#snippet start()}<Text size="sm" weight="semibold">{m.storyStickyBarEditing()}</Text
          >{/snippet}
        {#snippet end()}<Button size="sm" variant="primary">{m.storyStickyBarPublish()}</Button
          >{/snippet}
      </StickyBar>
      {#each [1, 2, 3, 4] as paragraph (paragraph)}
        <p class="pt-4 text-sm">{m.storyStickyBarContent()}</p>
      {/each}
    </div>
  </Variant>
</Story>

{#snippet navActions()}<Button size="sm" variant="primary">{m.navSubmit()}</Button>{/snippet}
{#snippet navPinned()}<IconButton
    variant="quiet"
    size="sm"
    icon={Bell}
    label={m.notificationsBell({ count: 2 })}
    badge={m.notificationsBadge({ count: 2 })}
  />{/snippet}

<Story name="NavBar" source="patterns/NavBar" description={m.storyNavbarDescription()}>
  {@const links = [
    { label: m.navBuilds(), href: "#navbar-builds", current: true },
    { label: m.navRecords(), href: "#navbar-records" },
    { label: m.navSearch(), href: "#navbar-search" },
    { label: m.navAbout(), href: "#navbar-about" },
  ]}
  <Variant label={m.storyFullWidth()}>
    <NavBar
      label={m.storyStoryNavigation()}
      menuLabel={m.navMenu()}
      home={{ label: m.siteName(), href: "#navbar", logo: "/favicon.svg" }}
      {links}
      actions={navActions}
      pinned={navPinned}
    />
  </Variant>
  <Variant label={m.storyNarrow()}>
    <div class="max-w-dialog-sm">
      <NavBar
        label={m.storyNarrowStoryNavigation()}
        menuLabel={m.navMenu()}
        home={{ label: m.siteName(), href: "#navbar", logo: "/favicon.svg" }}
        {links}
        actions={navActions}
        pinned={navPinned}
      />
    </div>
  </Variant>
</Story>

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

<Story name="FilterMore" source="patterns/FilterMore">
  <Layout pattern="cluster" gap="xs">
    <FilterMore labels={{ more: m.recordsFilterMore(), fewer: m.recordsFilterFewer() }} />
    <FilterButton label={m.storyWidth()} value={m.storyFilterbuttonAny()} folded>
      {m.storyFilterbuttonPanel()}
    </FilterButton>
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

<Story
  name="ConfirmDialog"
  source="patterns/ConfirmDialog"
  description={m.storyConfirmdialogDescription()}
>
  <Layout pattern="cluster" gap="lg">
    <Variant label={m.storyDanger()}>
      <ConfirmDialog
        title={m.storyRevokeLaptopCli()}
        description={m.storyDeviceSignsOut()}
        confirmLabel={m.storyRevoke()}
        cancelLabel={m.storyCancel()}
        closeLabel={m.storyClose()}
        pendingLabel={m.storyRevoking()}
        trigger={{ label: m.storyRevokeDevice(), variant: "danger" }}
        fallbackHref="#confirmdialog"
        onConfirm={wait}
      />
    </Variant>
    <Variant label={m.storyTypedConfirmation()}>
      <ConfirmDialog
        title={m.storyMergeAccountsQuestion()}
        consequences={[
          m.storyBuildsMoveToCircuitsage(),
          m.storySignInLinksRemoved(),
          m.storyCannotBeUndone(),
        ]}
        requireText={{
          label: m.storyTypeCircuitsage(),
          expected: "CircuitSage",
          error: m.storyTypeAccountNameExactly(),
        }}
        confirmLabel={m.storyMergeAccounts()}
        cancelLabel={m.storyCancel()}
        closeLabel={m.storyClose()}
        trigger={{ label: m.storyMergeAccounts() }}
        onConfirm={wait}
      />
    </Variant>
    <Variant label={m.storyError()}>
      <ConfirmDialog
        title={m.storyRejectThisProposal()}
        confirmLabel={m.storyReject()}
        cancelLabel={m.storyCancel()}
        closeLabel={m.storyClose()}
        error={revokeError}
        trigger={{ label: m.storyReject() }}
        onConfirm={async () => {
          await wait();
          revokeError = m.storyProposalChanged();
          throw new Error("conflict");
        }}
      />
    </Variant>
    <Variant label={m.storyDefaultTone()}>
      <ConfirmDialog
        tone="default"
        title={m.storyPublishTheDraft()}
        description={m.storyStaffWillReview()}
        confirmLabel={m.storyPublish()}
        cancelLabel={m.storyNotYet()}
        closeLabel={m.storyClose()}
        trigger={{ label: m.storyPublish(), variant: "primary" }}
        onConfirm={wait}
      />
    </Variant>
  </Layout>
</Story>

{#snippet confirmForm(confirming: boolean)}
  <ConfirmForm
    action="#confirmform"
    fields={{ device: "laptop" }}
    title={m.storyRevokeLaptopCli()}
    description={m.storyDeviceSignsOut()}
    confirmLabel={m.storyRevoke()}
    cancelLabel={m.storyCancel()}
    closeLabel={m.storyClose()}
    pendingLabel={m.storyRevoking()}
    trigger={{ label: m.storyRevokeDevice(), variant: "danger" }}
    fallbackHref="#confirmform"
    cancelHref="#confirmform"
    {confirming}
  />
{/snippet}

<Story
  name="ConfirmForm"
  source="patterns/ConfirmForm"
  description={m.storyConfirmformDescription()}
>
  <Layout pattern="stack" gap="lg">
    <Variant label={m.storyDialog()}>{@render confirmForm(false)}</Variant>
    <Variant label={m.storyWithoutJavascript()}>{@render confirmForm(true)}</Variant>
  </Layout>
</Story>

{#snippet dmSwitch()}
  <Switch
    label={m.storyDirectMessages()}
    hint={m.storyMessagesFromTheBot()}
    checked
    onchange={() => saveSetting("dm")}
  />
{/snippet}
{#snippet digestSwitch()}
  <Switch label={m.storyWeeklyDigest()} onchange={() => saveSetting("digest")} />
{/snippet}
{#snippet mentionsSwitch()}
  <Switch
    label={m.storyMentions()}
    error={m.storyDiscordDmsClosed()}
    onchange={() => saveSetting("mentions")}
  />
{/snippet}

<Story
  name="SettingsList"
  source="patterns/SettingsList"
  description={m.storySettingslistDescription()}
>
  <SettingsList
    title={m.storyNotifications()}
    description={m.storyChangesSaveAsYouMakeThem()}
    labels={saveLabels}
    onRetry={saveSetting}
    items={[
      { id: "dm", control: dmSwitch, state: settingStates.dm ?? "idle" },
      { id: "digest", control: digestSwitch, state: settingStates.digest ?? "idle" },
      { id: "mentions", control: mentionsSwitch, state: settingStates.mentions ?? "idle" },
    ]}
  />
</Story>

<Story
  name="MediaUploader"
  source="patterns/MediaUploader"
  description={m.storyMediauploaderDescription()}
>
  <MediaUploader
    items={media}
    label={m.storyImagesAndVideos()}
    hint={m.storyShowTheDoorClosedAndOpen()}
    limitsLabel={m.storyUpTo10Files()}
    accept="image/*,video/*"
    labels={{
      drop: m.storyDropFilesHereOr(),
      browse: m.storyChooseFiles(),
      status: mediaStatus,
      primary: m.storyCover(),
      remove: (name) => m.storyRemoveFile({ name }),
      undo: m.storyUndo(),
      retry: m.storyRetry(),
      setPrimary: (name) => m.storyUseAsCover({ name }),
      summary: ({ ready, failed }) => m.storyFilesSummary({ ready, failed }),
    }}
    onFiles={(files) => {
      media = [
        ...media,
        ...files.map((file) => ({
          id: crypto.randomUUID(),
          name: file.name,
          status: "queued" as const,
        })),
      ];
    }}
    onRetry={(id) => setMedia(id, { status: "uploading", progress: 10, error: undefined })}
    onRemove={(id) => setMedia(id, { status: "removed" })}
    onUndoRemove={(id) => setMedia(id, { status: "ready" })}
    onSetPrimary={(id) => {
      media = media.map((item) => ({ ...item, primary: item.id === id }));
    }}
  />
</Story>

<Story name="CopyField" source="patterns/CopyField">
  <Variant label={m.storyCopyBesideValue()}>
    <CopyField
      value="mc.example.net:25565"
      copyLabels={{
        label: m.storyCopyAddress(),
        copied: m.storyCopied(),
        failed: m.storyCopyFailed(),
      }}
    />
  </Variant>
</Story>

<Story
  name="OneTimeSecret"
  source="patterns/OneTimeSecret"
  description={m.storyOnetimesecretDescription()}
>
  <OneTimeSecret
    value="sqd_inst_7f3a9c2e41b84d0f9a6e5c1b2d3f4a5b"
    label={m.storyInstallationSecret()}
    warning={m.storyCopyThisSecretNow()}
    detail={m.storyPasteIntoConfig()}
    copyLabels={{ label: m.storyCopy(), copied: m.storyCopied(), failed: m.storyCopyFailed() }}
    acknowledgeLabel={m.storyISavedTheSecret()}
    guardUnload={false}
  />
</Story>

<Story name="StepFlow" source="patterns/StepFlow" description={m.storyStepflowDescription()}>
  <StepFlow
    label={m.storyMergeProgress()}
    current={mergeStep}
    labels={stepLabels}
    steps={[
      {
        id: "code",
        label: m.storyEnterTheCode(),
        status: mergeStep === "code" ? "pending" : "done",
      },
      {
        id: "preview",
        label: m.storyReviewTheMerge(),
        status: mergeStep === "confirm" ? "done" : "pending",
      },
      { id: "confirm", label: m.storyConfirm(), status: "pending" },
    ]}
  >
    <Layout pattern="cluster">
      <Button
        disabled={mergeStep === "code"}
        onclick={() => (mergeStep = mergeSteps[mergeSteps.indexOf(mergeStep) - 1] ?? "code")}
        >{m.storyBack()}</Button
      >
      <Button
        variant="primary"
        disabled={mergeStep === "confirm"}
        onclick={() => (mergeStep = mergeSteps[mergeSteps.indexOf(mergeStep) + 1] ?? "confirm")}
        >{m.storyContinue()}</Button
      >
    </Layout>
  </StepFlow>
  <Variant label={m.storyFailedStep()}>
    <StepFlow
      label={m.storyFinalization()}
      current="render"
      labels={stepLabels}
      headingLevel={3}
      steps={[
        { id: "check", label: m.storyCheckTheDraft(), status: "done" },
        { id: "render", label: m.storyRenderPreviews(), status: "error" },
        { id: "publish", label: m.storyPublish(), status: "pending" },
      ]}
    >
      <Notice tone="danger">{m.storySchematicNotRendered()}</Notice>
    </StepFlow>
  </Variant>
</Story>

<Story
  name="FlashNotice"
  source="patterns/FlashNotice"
  description={m.storyFlashnoticeDescription()}
>
  <FlashNotice message={m.storyProfileSaved()} />
  <FlashNotice tone="info" message={m.storyDraftDiscarded()} />
</Story>

{#snippet submitPanel()}
  <Button variant="primary">{m.storySubmitForReview()}</Button>
{/snippet}

{#snippet sideNav()}
  <NavList
    label={m.storyBuildSections()}
    groups={[
      {
        items: [
          { label: m.storyGeneral(), href: "#splitlayout-general", current: true },
          { label: m.storyMedia(), href: "#splitlayout-media" },
          { label: m.storyCredits(), href: "#splitlayout-credits" },
        ],
      },
    ]}
  />
{/snippet}

{#snippet resultsPreview()}
  <Layout pattern="stack" gap="md">
    <ResultsToolbar count={m.storyTwoRecords()} />
    <Layout as="ul" pattern="grid" min="card-wide">
      {#each recordFixtures().slice(0, 2) as record (record.record_id)}
        <RecordCard {record} as="li" />
      {/each}
    </Layout>
  </Layout>
{/snippet}

{#snippet filtersSidebar()}
  <FilterPanel
    {...forms.filter}
    title={m.storyBuildFilters()}
    applyLabel={m.storyApplyFilters()}
    resetLabel={m.storyReset()}
    children={filterFields}
  />
{/snippet}

<Story
  name="SplitLayout"
  source="patterns/SplitLayout"
  description={m.storySplitlayoutDescription()}
>
  <Variant label={m.storyStackSidebarAtStart()}>
    <div class={resizableFrame}>
      <SplitLayout sidebarLabel={m.storySections()} sidebar={sideNav}>
        <Section title={m.storyGeneral()} level={3}>
          <p class="text-sm">{m.storyAFastFlush55Door()}</p>
        </Section>
      </SplitLayout>
    </div>
  </Variant>
  <Variant label={m.storySwapEven()}>
    <div class={resizableFrame}>
      <SplitLayout
        sidebarLabel={m.storySubmitForReview()}
        side="end"
        even
        collapse="swap"
        sidebar={submitPanel}
      >
        <Section title={m.storyMedia()} level={3}>
          <p class="text-sm">{m.storyAFastFlush55Door()}</p>
        </Section>
      </SplitLayout>
    </div>
  </Variant>
  <Variant label={m.storyFollowWide()}>
    <div class={resizableFrame}>
      <SplitLayout
        sidebarLabel={m.submissionReviewTitle()}
        side="end"
        wide
        collapse="follow"
        sidebar={submitPanel}
      >
        <p class="text-sm">{m.storyAFastFlush55Door()}</p>
      </SplitLayout>
    </div>
  </Variant>
  <Variant label={m.storySheetEndSticky()}>
    <div class={resizableFrame}>
      <SplitLayout
        sidebarLabel={m.storyBuildFilters()}
        trigger={{ label: m.storyFiltersTwo() }}
        closeLabel={m.storyCloseFilters()}
        collapse="sheet"
        side="end"
        sticky
        sidebar={filtersSidebar}
      >
        {@render resultsPreview()}
      </SplitLayout>
    </div>
  </Variant>
</Story>
