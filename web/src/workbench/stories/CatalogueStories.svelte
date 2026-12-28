<script lang="ts">
  import type { CreditedNameSummary, SavedFilterDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages-catalogue.gen";
  import { recordCriterionLabel, recordFactLabel } from "@/locales/vocabulary.gen";
  import BuildCard from "@/features/catalogue/builds/BuildCard.svelte";
  import BuildDetail from "@/features/catalogue/builds/BuildDetail.svelte";
  import DoorSizes from "@/features/catalogue/builds/DoorSizes.svelte";
  import BuildFacts from "@/features/catalogue/builds/BuildFacts.svelte";
  import BuildMention from "@/features/catalogue/builds/BuildMention.svelte";
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import BuildRow from "@/features/catalogue/builds/BuildRow.svelte";
  import BuildTable from "@/features/catalogue/builds/BuildTable.svelte";
  import BuildVersions from "@/features/catalogue/builds/BuildVersions.svelte";
  import { formatList } from "@/locales/format";
  import AddToCollection from "@/features/catalogue/collections/AddToCollection.svelte";
  import MyCollections from "@/features/catalogue/collections/MyCollections.svelte";
  import SavedFilterList from "@/features/catalogue/filters/SavedFilterList.svelte";
  import SavedFilters from "@/features/catalogue/filters/SavedFilters.svelte";
  import { buildsFilter, recordsFilter } from "@/features/catalogue/filters/saved-filters";
  import { readRecordsState } from "@/features/catalogue/records/records-route";
  import { readBuildsState } from "@/features/catalogue/builds/builds-route";
  import CreditedName from "@/features/catalogue/creators/CreditedName.svelte";
  import BuildOverview from "@/features/catalogue/builds/BuildOverview.svelte";
  import HolderTimeline from "@/features/catalogue/records/HolderTimeline.svelte";
  import OpeningFilter from "@/features/catalogue/filters/OpeningFilter.svelte";
  import { recordMeasurements } from "@/features/catalogue/measurements";
  import RecordCard from "@/features/catalogue/records/RecordCard.svelte";
  import RecordDetail from "@/features/catalogue/records/RecordDetail.svelte";
  import RecordList from "@/features/catalogue/records/RecordList.svelte";
  import { heldRecords } from "@/features/catalogue/records/held-records";
  import HeldRecords from "@/features/catalogue/records/HeldRecords.svelte";
  import RecordHistoryChart from "@/features/catalogue/records/RecordHistoryChart.svelte";
  import RecordFrontierChart from "@/features/catalogue/records/RecordFrontierChart.svelte";
  import RecordFamilies from "@/features/catalogue/records/RecordFamilies.svelte";
  import RecordRow from "@/features/catalogue/records/RecordRow.svelte";
  import RecordSeriesCards from "@/features/catalogue/records/RecordSeriesCards.svelte";
  import RecordTable from "@/features/catalogue/records/RecordTable.svelte";
  import SchematicViewer from "@/features/catalogue/builds/SchematicViewer.svelte";
  import VersionReport from "@/features/catalogue/builds/VersionReport.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import List from "@/ui/data/List.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import {
    DOOR_CHECKS,
    buildDetailScenarios,
    buildFixtures,
    buildScenarios,
    buildVersionScenarios,
    collectionFixtures,
    creatorFixtures,
    recordDetailScenarios,
    recordPerCriterion,
    recordScenarios,
    frontierCompetitors,
    frontierSeriesFixtures,
    longHistory,
    recordSeriesFixtures,
    seriesSpanFixtures,
    recordTableFixtures,
    unnamedHistory,
  } from "@/workbench/fixtures";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const builds = buildScenarios();
  // Made-up counts shaped like the catalogue: squares far outnumber every other opening. Tall
  // has no builds, so its pick shows disabled.
  const openingChoices = [
    { expression: "2x2", builds: 640 },
    { expression: "3x3", builds: 1610 },
    { expression: "4x4", builds: 1120 },
    { expression: "5x5", builds: 1050 },
    { expression: "6x6", builds: 610 },
    { expression: "7x7", builds: 420 },
    { expression: "nxn", builds: 7020 },
    { expression: "nx(n+1)", builds: 180 },
    { expression: "wide", builds: 310 },
  ];
  const records = recordScenarios();
  const details = recordDetailScenarios();
  const buildPages = buildDetailScenarios();
  const versions = buildVersionScenarios();
  const creator = creatorFixtures();
  const collections = collectionFixtures();
  const doors = buildsFilter(readBuildsState(new URLSearchParams("kind=door&sort=title")));
  const fastestDoors = recordsFilter(
    readRecordsState("Java", new URLSearchParams("opening=3x3&criterion=fastest")),
  );
  const saved: SavedFilterDetail[] = [
    { id: "doors", name: m.storyDoorBuilds(), filter: doors, is_default: true },
    { id: "fastest", name: m.storyFastest33PistonDoor(), filter: fastestDoors, is_default: false },
  ];
  let selection = $state<string | null>(null);
  function showSelection(event: SubmitEvent) {
    if (!(event.target instanceof HTMLFormElement)) return;
    event.preventDefault();
    const data = new FormData(event.target);
    const chosen = new Set(data.getAll("collection"));
    const titles = collections.filter((item) => chosen.has(item.id)).map((item) => item.title);
    const title = data.get("title");
    if (typeof title === "string" && title.trim() !== "") titles.push(title.trim());
    selection =
      titles.length > 0
        ? m.storyCollectionsChosen({ titles: formatList(titles) })
        : m.storyNoCollectionsChosen();
  }
  const holderHistory = details.single.history ?? [];
  const [fastest] = recordPerCriterion().slice(3);
  // Whole pages sit in a frame, so their page headers read as part of the specimen.
  const pageFrame = "min-w-0 rounded-md border border-dashed border-line-strong p-4";
  const sortHref = (key: string, direction: string) =>
    `?sort=${direction === "desc" ? "-" : ""}${key}#buildtable`;
  const visibilityHref = (hidden: string[]) => `?hide=${hidden.join(",")}#buildtable`;
</script>

<Story
  name="OpeningFilter"
  source="features/catalogue/filters/OpeningFilter.svelte"
  description={m.storyOpeningfilterDescription()}
>
  <Variant label={m.storyOpeningSuggested()}>
    <OpeningFilter
      opening=""
      choices={openingChoices}
      form={{ action: "#openingfilter", hidden: [] }}
      href={(opening) => `#openingfilter-${opening ?? "any"}`}
    />
  </Variant>
  <Variant label={m.storyOpeningTyped()}>
    <OpeningFilter
      opening="nx(n+1), n>=3"
      choices={openingChoices}
      form={{ action: "#openingfilter", hidden: [] }}
      href={(opening) => `#openingfilter-${opening ?? "any"}`}
    />
  </Variant>
  <Variant label={m.storyOpeningRow()}>
    <OpeningFilter
      row
      opening="nx(n+1), n>=3"
      choices={openingChoices}
      form={{ action: "#openingfilter", hidden: [] }}
      href={(opening) => `#openingfilter-row-${opening ?? "any"}`}
    />
  </Variant>
  <Variant label={m.storyOpeningRejected()}>
    <OpeningFilter
      opening="nxm, k>2"
      choices={openingChoices}
      error={m.storyOpeningRejectedDetail()}
      form={{ action: "#openingfilter", hidden: [] }}
      href={(opening) => `#openingfilter-${opening ?? "any"}`}
    />
  </Variant>
</Story>

<Story
  name="BuildPreview"
  source="features/catalogue/builds/BuildPreview.svelte"
  description={m.storyBuildpreviewDescription()}
>
  <Layout pattern="grid">
    <Variant label={m.storyWithImage()}><BuildPreview build={builds.standard} /></Variant>
    <Variant label={m.storyNoPreview()}><BuildPreview build={builds.noPreview} /></Variant>
    <Variant label={m.storyFailedToLoad()}>
      <BuildPreview build={builds.unavailableImage} />
    </Variant>
  </Layout>
  <Variant label={m.storyThumbnails()}>
    <Layout pattern="cluster">
      <BuildPreview build={builds.standard} thumbnail="square" class="size-16 rounded-xs" />
      <BuildPreview build={builds.noPreview} thumbnail="square" class="size-16 rounded-xs" />
      <BuildPreview build={builds.unavailableImage} thumbnail="square" class="size-10 rounded-xs" />
    </Layout>
  </Variant>
</Story>

<Story
  name="BuildMention"
  source="features/catalogue/builds/BuildMention.svelte"
  description={m.storyBuildmentionDescription()}
>
  <Layout pattern="grid">
    <Variant label={m.storyInlineMention()}><BuildMention build={builds.standard} /></Variant>
    <Variant label={m.storyWithCreators()}>
      <BuildMention build={builds.standard} layout="block" />
    </Variant>
    <Variant label={m.storyComplexOpening()}>
      <BuildMention build={builds.complexOpening} />
    </Variant>
    <Variant label={m.storyNoPreview()}>
      <BuildMention build={builds.noPreview} layout="block" />
    </Variant>
    <Variant label={m.storyLongTitleManyCreators()}>
      <BuildMention build={builds.crowded} layout="block" />
    </Variant>
  </Layout>
</Story>

<Story
  name="BuildFacts"
  source="features/catalogue/builds/BuildFacts.svelte"
  description={m.storyBuildfactsDescription()}
>
  <Layout pattern="grid">
    <Variant label={m.storyComplete()}><BuildFacts build={builds.standard} /></Variant>
    <Variant label={m.storyUnknownSizeAndTiming()}>
      <BuildFacts build={builds.unknownMeasurements} />
    </Variant>
    <Variant label={m.storyLongTitleManyCreators()}><BuildFacts build={builds.crowded} /></Variant>
    <Variant label={m.storyExpandableDoor()}><BuildFacts build={builds.expandable} /></Variant>
    <Variant label={m.storyListedAtOpening()}><BuildFacts build={builds.listedAtOpening} /></Variant
    >
    <Variant label={m.storyTileableDoor()}><BuildFacts build={builds.tileable} /></Variant>
  </Layout>
</Story>

<Story
  name="DoorSizes"
  source="features/catalogue/builds/DoorSizes.svelte"
  description={m.storyDoorsizesDescription()}
>
  <Layout pattern="grid">
    <Variant label={m.storyListedAtOpening()}>
      <DoorSizes
        build={builds.expandable}
        scaling={builds.expandable.scaling}
        check={DOOR_CHECKS.supported}
      />
    </Variant>
    <Variant label={m.storyUnsupportedOpening()}>
      <DoorSizes
        build={builds.expandable}
        scaling={builds.expandable.scaling}
        check={DOOR_CHECKS.unsupported}
      />
    </Variant>
  </Layout>
</Story>

<Story
  name="BuildCard"
  source="features/catalogue/builds/BuildCard.svelte"
  description={m.storyBuildcardDescription()}
>
  <Layout pattern="grid">
    <Variant label={m.storyComplete()}>
      <BuildCard build={builds.standard} />
    </Variant>
    <Variant label={m.storyNoPreview()}>
      <BuildCard build={builds.noPreview} />
    </Variant>
    <Variant label={m.storyFailedToLoad()}>
      <BuildCard build={builds.unavailableImage} />
    </Variant>
    <Variant label={m.storyUnknownSizeAndTiming()}>
      <BuildCard build={builds.unknownMeasurements} />
    </Variant>
    <Variant label={m.storyMissingFacts()}>
      <BuildCard
        build={builds.unknownMeasurements}
        missingFacts={[recordFactLabel("extension"), recordFactLabel("retraction")]}
      />
    </Variant>
    <Variant label={m.storyLongTitleManyCreators()}>
      <BuildCard build={builds.crowded} />
    </Variant>
    <Variant label={m.storyComplexOpening()}>
      <BuildCard build={builds.complexOpening} detailed />
    </Variant>
  </Layout>
  <Variant label={m.storyCompactGallery()}>
    <Layout as="ul" pattern="grid" min="tile">
      {#each [builds.standard, builds.crowded, builds.unknownMeasurements, builds.noPreview] as build (build.id)}
        <BuildCard {build} as="li" compact />
      {/each}
    </Layout>
  </Variant>
</Story>

<Story
  name="BuildRow"
  source="features/catalogue/builds/BuildRow.svelte"
  description={m.storyBuildrowDescription()}
>
  <Variant label={m.storyComfortable()}>
    <List>
      <BuildRow build={builds.standard} />
      <BuildRow build={builds.crowded} />
      <BuildRow build={builds.noPreview} />
    </List>
  </Variant>
  <Variant label={m.storyCompactRows()}>
    <List>
      <BuildRow build={builds.standard} density="compact" />
      <BuildRow build={builds.crowded} density="compact" />
    </List>
  </Variant>
  <Variant label={m.storyMissingFacts()}>
    <List>
      <BuildRow
        build={builds.unknownMeasurements}
        missingFacts={[recordFactLabel("extension"), recordFactLabel("retraction")]}
      />
    </List>
  </Variant>
</Story>

<Story
  name="BuildTable"
  source="features/catalogue/builds/BuildTable.svelte"
  description={m.storyBuildtableDescription()}
>
  <Variant label={m.storySortedWithRecord()}>
    <BuildTable
      builds={[...buildFixtures(), builds.unknownMeasurements]}
      caption={m.storyDoorsCompeting()}
      sort={{ key: "opening", direction: "asc" }}
      {sortHref}
      {visibilityHref}
      hidden={["submitted"]}
      highlight={{ ids: [1], label: m.storyRecordBadge() }}
    />
  </Variant>
  <Variant label={m.storyEmpty()}>
    <BuildTable builds={[]} caption={m.storyDoorsCompeting()} />
  </Variant>
</Story>

<Story
  name="BuildOverview"
  source="features/catalogue/builds/BuildOverview.svelte"
  description={m.storyBuildoverviewDescription()}
>
  <Variant label={m.storyRecordHolder()}>
    <BuildOverview
      build={buildPages.door}
      measurements={fastest === undefined ? [] : recordMeasurements(fastest)}
    />
  </Variant>
  <Variant label={m.storyPendingExtender()}>
    <BuildOverview build={buildPages.extender} />
  </Variant>
</Story>

<Story
  name="BuildDetail"
  source="features/catalogue/builds/BuildDetail.svelte"
  description={m.storyBuilddetailDescription()}
>
  <Variant label={m.storyDoorWithEverything()}>
    <div class={pageFrame}><BuildDetail build={buildPages.door} /></div>
  </Variant>
  <Variant label={m.storyPendingExtender()}>
    <div class={pageFrame}><BuildDetail build={buildPages.extender} /></div>
  </Variant>
</Story>

<Story name="BuildVersions" source="features/catalogue/builds/BuildVersions.svelte">
  {#each [[m.storyVersionsUntested(), versions.untested], [m.storyVersionsTested(), versions.tested], [m.storyVersionsUnconfirmed(), versions.unconfirmed]] as const as [label, { build, results, signedIn }] (label)}
    {#snippet report()}<VersionReport {build} apiBaseUrl="" />{/snippet}
    <Variant {label}>
      <BuildVersions {build} {results} form={{}} report={signedIn ? report : undefined} />
    </Variant>
  {/each}
</Story>

<Story
  name="RecordCard"
  source="features/catalogue/records/RecordCard.svelte"
  description={m.storyRecordcardDescription()}
>
  <Layout pattern="grid" min="card-wide">
    <Variant label={m.storySingleHolder()}><RecordCard record={records.single} /></Variant>
    <Variant label={m.storyNoSubtitle()}><RecordCard record={records.noSubtitle} /></Variant>
    <Variant label={m.storyShared()}><RecordCard record={records.shared} /></Variant>
    <Variant label={m.storyTied()}><RecordCard record={records.tied} /></Variant>
    <Variant label={m.storyCurrentVersionOnly()}>
      <RecordCard record={records.currentVersion} />
    </Variant>
    <Variant label={m.storyRefreshPending()}><RecordCard record={records.refreshPending} /></Variant
    >
    <Variant label={m.storyNoHolders()}><RecordCard record={records.noHolder} /></Variant>
    <Variant label={m.storyEverythingAtOnce()}><RecordCard record={records.everything} /></Variant>
  </Layout>
  <Variant label={m.storyOnePerCriterion()}>
    <Layout as="ul" pattern="grid" min="card-wide">
      {#each recordPerCriterion() as record (record.record_id)}
        <RecordCard {record} as="li" />
      {/each}
    </Layout>
  </Variant>
</Story>

<Story
  name="RecordRow"
  source="features/catalogue/records/RecordRow.svelte"
  description={m.storyRecordrowDescription()}
>
  <Variant label={m.storyFromARecordSummary()}>
    <List>
      <RecordRow record={records.single} />
      <RecordRow record={records.shared} />
    </List>
  </Variant>
</Story>

<Story
  name="HeldRecords"
  source="features/catalogue/records/HeldRecords.svelte"
  description={m.storyHeldrecordsDescription()}
>
  <Variant label={m.storyOnABuildPage()}>
    <HeldRecords categories={heldRecords(buildPages.door.records ?? []).categories} />
  </Variant>
</Story>

<Story
  name="RecordFrontierChart"
  source="features/catalogue/records/RecordFrontierChart.svelte"
  description={m.recordFrontierChartDescription()}
>
  <Variant label={m.storyFrontierWithOthers()}>
    <RecordFrontierChart record={details.frontier} competitors={frontierCompetitors()} />
  </Variant>
</Story>

<Story
  name="RecordFamilies"
  source="features/catalogue/records/RecordFamilies.svelte"
  description={m.storyRecordfamiliesDescription()}
>
  <Variant label={m.storyOnABuildPage()}>
    <RecordFamilies
      families={buildPages.door.records ?? []}
      spans={buildPages.door.span_records ?? []}
    />
  </Variant>
  <Variant label={m.storyOnACreatorPage()}>
    <RecordFamilies
      families={creator.stats.records}
      spans={creator.stats.span_records}
      holders={creator.stats.record_holders}
    />
  </Variant>
</Story>

<Story
  name="RecordTable"
  source="features/catalogue/records/RecordTable.svelte"
  description={m.storyRecordtableDescription()}
>
  <RecordTable records={recordTableFixtures()} caption={m.recordsTitle()} />
</Story>

<Story
  name="RecordSeriesCards"
  source="features/catalogue/records/RecordSeriesCards.svelte"
  description={m.storyRecordseriescardsDescription()}
>
  <Variant label={recordCriterionLabel("smallest")}>
    <RecordSeriesCards records={recordSeriesFixtures()} spans={seriesSpanFixtures()} />
  </Variant>
  <Variant label={recordCriterionLabel("frontier")}>
    <RecordSeriesCards records={frontierSeriesFixtures()} />
  </Variant>
</Story>

<Story
  name="RecordList"
  source="features/catalogue/records/RecordList.svelte"
  description={m.storyRecordlistDescription()}
>
  <Variant label={m.storyWithAdjacentPages()}>
    <RecordList
      records={Object.values(records).slice(0, 3)}
      prevHref="#recordlist"
      nextHref="#recordlist"
    />
  </Variant>
  <Variant label={m.storyAsATable()}>
    <RecordList
      records={recordTableFixtures()}
      view="table"
      prevHref={null}
      nextHref="#recordlist"
    />
  </Variant>
  <Variant label={m.storyEmpty()}>
    <RecordList records={[]} prevHref={null} nextHref={null} />
  </Variant>
</Story>

<Story
  name="RecordHistoryChart"
  source="features/catalogue/records/RecordHistoryChart.svelte"
  description={m.storyRecordhistorychartDescription()}
>
  <RecordHistoryChart
    history={longHistory()}
    criterion="fastest"
    releases={[
      { label: "1.18", date: "2021-11-30T00:00:00Z" },
      { label: "1.19", date: "2022-06-07T00:00:00Z" },
      { label: "1.20", date: "2023-06-07T00:00:00Z" },
      { label: "1.21", date: "2024-06-13T00:00:00Z" },
    ]}
  />
</Story>

<Story
  name="HolderTimeline"
  source="features/catalogue/records/HolderTimeline.svelte"
  description={m.storyHoldertimelineDescription()}
>
  <Layout pattern="grid" min="card-wide">
    <Variant label={m.storyNamedHolders()}>
      <HolderTimeline history={holderHistory} criterion="fastest" label={m.recordHistory()} />
    </Variant>
    <Variant label={m.storyBuildNumbersOnly()}>
      <HolderTimeline history={unnamedHistory()} criterion="fastest" label={m.recordHistory()} />
    </Variant>
  </Layout>
</Story>

<Story
  name="RecordDetail"
  source="features/catalogue/records/RecordDetail.svelte"
  description={m.storyRecorddetailDescription()}
>
  <Variant label={m.storyOneHolderWithHistory()}>
    <div class={pageFrame}><RecordDetail record={details.single} /></div>
  </Variant>
  <Variant label={m.storySharedRecord()}>
    <div class={pageFrame}><RecordDetail record={details.shared} /></div>
  </Variant>
  <Variant label={m.storySharedDatesMissing()}>
    <div class={pageFrame}><RecordDetail record={details.sharedUndated} /></div>
  </Variant>
  <Variant label={m.storyCouldChange()}>
    <div class={pageFrame}><RecordDetail record={details.changeable} /></div>
  </Variant>
  <Variant label={m.storyRetired()}>
    <div class={pageFrame}><RecordDetail record={details.retired} /></div>
  </Variant>
  <Variant label={m.storyNoHolders()}>
    <div class={pageFrame}><RecordDetail record={details.noHolders} /></div>
  </Variant>
  <Variant label={recordCriterionLabel("first")}>
    <div class={pageFrame}><RecordDetail record={details.first} /></div>
  </Variant>
  <Variant label={recordCriterionLabel("smallest")}>
    <div class={pageFrame}><RecordDetail record={details.smallest} /></div>
  </Variant>
  <Variant label={recordCriterionLabel("frontier")}>
    <div class={pageFrame}><RecordDetail record={details.frontier} /></div>
  </Variant>
</Story>

{#snippet creditedName(summary: CreditedNameSummary, claiming = false)}
  <div class={pageFrame}>
    <CreditedName
      url={new URL("https://squid.test/credits/CircuitSage")}
      {summary}
      builds={{
        items: summary.stats.build_count === 0 ? [] : creator.builds,
        total: summary.stats.build_count,
      }}
      state={readBuildsState(new URLSearchParams())}
      owner={null}
      view="cards"
      pagination={{}}
      signInHref="#creditedname"
      {claiming}
    />
  </div>
{/snippet}

<Story
  name="CreditedName"
  source="features/catalogue/creators/CreditedName.svelte"
  description={m.storyCreditednameDescription()}
>
  <Variant label={m.storyBuildsAndRecords()}>{@render creditedName(creator.name)}</Variant>
  <Variant label={m.storyClaimingName()}>{@render creditedName(creator.signedIn, true)}</Variant>
  <Variant label={m.storyClaimPending()}>{@render creditedName(creator.pending)}</Variant>
  <Variant label={m.storySharedName()}>{@render creditedName(creator.shared)}</Variant>
  <Variant label={m.storySoleOwner()}>{@render creditedName(creator.soleOwner)}</Variant>
  <Variant label={m.storyNewCreator()}>{@render creditedName(creator.newcomer)}</Variant>
</Story>

<Story
  name="Schematic viewer"
  heading={m.storySchematicViewer()}
  source="features/catalogue/builds/SchematicViewer.svelte"
  description={m.storySchematicViewerDescription()}
>
  <SchematicViewer
    title={m.storyCopperBolt55()}
    viewUrl="/fixtures/piston-door.view"
    previewUrl="/fixtures/copper-door.svg"
    resourcePackUrl="/v1/schematic-resource-pack"
  />
</Story>

<Story name="SavedFilters" source="features/catalogue/filters/SavedFilters.svelte">
  <Variant label={m.savedFiltersDefaultBadge()}>
    <SavedFilters current={doors} {saved} />
  </Variant>
  <Variant label={m.storyUnsaved()}>
    <SavedFilters current={{ ...fastestDoors, opening: "5x5" }} {saved} />
  </Variant>
</Story>

<Story name="SavedFilterList" source="features/catalogue/filters/SavedFilterList.svelte">
  <div class={pageFrame}><SavedFilterList {saved} /></div>
</Story>

<Story name="MyCollections" source="features/catalogue/collections/MyCollections.svelte">
  <Variant label={m.storySaved()}>
    <div class={pageFrame}>
      <MyCollections
        collections={{ items: collections }}
        favourites={{ items: buildFixtures(), total: 3 }}
        pagination={{}}
        failure={null}
      />
    </div>
  </Variant>
  <Variant label={m.storyEmpty()}>
    <div class={pageFrame}>
      <MyCollections
        collections={{ items: [] }}
        favourites={{ items: [], total: 0 }}
        pagination={{}}
        failure={null}
      />
    </div>
  </Variant>
</Story>

<Story
  name="AddToCollection"
  source="features/catalogue/collections/AddToCollection.svelte"
  description={m.workbenchDraftDescription()}
>
  <div class={pageFrame} role="presentation" onsubmit={showSelection}>
    <AddToCollection {collections} back="#mycollections" failure={null} />
  </div>
  {#if selection}<Notice role="status">{selection}</Notice>{/if}
</Story>
