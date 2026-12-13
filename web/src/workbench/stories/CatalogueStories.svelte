<script lang="ts">
  import type { CreditedNameSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages-catalogue.gen";
  import { recordCriterionLabel, recordFactLabel } from "@/locales/vocabulary.gen";
  import BuildCard from "@/features/catalogue/BuildCard.svelte";
  import BuildDetail from "@/features/catalogue/BuildDetail.svelte";
  import BuildFacts from "@/features/catalogue/BuildFacts.svelte";
  import BuildMention from "@/features/catalogue/BuildMention.svelte";
  import BuildPreview from "@/features/catalogue/BuildPreview.svelte";
  import BuildRow from "@/features/catalogue/BuildRow.svelte";
  import BuildTable from "@/features/catalogue/BuildTable.svelte";
  import { readBuildsState } from "@/features/catalogue/builds-route";
  import CreditedName from "@/features/catalogue/CreditedName.svelte";
  import FeaturedBuild from "@/features/catalogue/FeaturedBuild.svelte";
  import HolderTimeline from "@/features/catalogue/HolderTimeline.svelte";
  import OpeningFilter from "@/features/catalogue/OpeningFilter.svelte";
  import { recordMeasurements } from "@/features/catalogue/presentation";
  import RecordCard from "@/features/catalogue/RecordCard.svelte";
  import RecordDetail from "@/features/catalogue/RecordDetail.svelte";
  import RecordList from "@/features/catalogue/RecordList.svelte";
  import RecordRow from "@/features/catalogue/RecordRow.svelte";
  import RecordSeriesTable from "@/features/catalogue/RecordSeriesTable.svelte";
  import RecordTable from "@/features/catalogue/RecordTable.svelte";
  import SchematicViewer from "@/features/catalogue/SchematicViewer.svelte";
  import List from "@/ui/data/List.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import {
    buildDetailScenarios,
    buildFixtures,
    buildScenarios,
    creatorFixtures,
    recordDetailScenarios,
    recordPerCriterion,
    recordScenarios,
    frontierSeriesFixtures,
    recordSeriesFixtures,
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
  const creator = creatorFixtures();
  const holderHistory = details.single.history ?? [];
  const [fastest] = recordPerCriterion().slice(3);
  const smallestExtender = recordTableFixtures().find((record) => record.build_kind === "extender");
  // Whole pages sit in a frame, so their page headers read as part of the specimen.
  const pageFrame = "min-w-0 rounded-md border border-dashed border-line-strong p-4";
  const sortHref = (key: string, direction: string) =>
    `?sort=${direction === "desc" ? "-" : ""}${key}#buildtable`;
  const visibilityHref = (hidden: string[]) => `?hide=${hidden.join(",")}#buildtable`;
</script>

<Story
  name="OpeningFilter"
  source="features/catalogue/OpeningFilter.svelte"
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
  source="features/catalogue/BuildPreview.svelte"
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
  source="features/catalogue/BuildMention.svelte"
  description={m.storyBuildmentionDescription()}
>
  <Layout pattern="grid">
    <Variant label={m.storyInlineMention()}><BuildMention build={builds.standard} /></Variant>
    <Variant label={m.storyWithCreators()}>
      <BuildMention build={builds.standard} layout="block" />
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
  source="features/catalogue/BuildFacts.svelte"
  description={m.storyBuildfactsDescription()}
>
  <Layout pattern="grid">
    <Variant label={m.storyComplete()}><BuildFacts build={builds.standard} /></Variant>
    <Variant label={m.storyUnknownSizeAndTiming()}>
      <BuildFacts build={builds.unknownMeasurements} />
    </Variant>
    <Variant label={m.storyLongTitleManyCreators()}><BuildFacts build={builds.crowded} /></Variant>
  </Layout>
</Story>

<Story
  name="BuildCard"
  source="features/catalogue/BuildCard.svelte"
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
  source="features/catalogue/BuildRow.svelte"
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
  source="features/catalogue/BuildTable.svelte"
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
  name="FeaturedBuild"
  source="features/catalogue/FeaturedBuild.svelte"
  description={m.storyFeaturedbuildDescription()}
>
  <Variant label={m.storyRecordHolder()}>
    <FeaturedBuild
      build={builds.standard}
      measurements={fastest === undefined ? [] : recordMeasurements(fastest)}
      since="2026-01-12T00:00:00Z"
    />
  </Variant>
  <Variant label={m.storyNoPreview()}>
    <FeaturedBuild
      build={builds.noPreview}
      measurements={recordMeasurements(smallestExtender ?? records.single)}
    />
  </Variant>
  <Variant label={m.storyBuildOfTheWeek()}>
    <FeaturedBuild build={builds.crowded} featureLabel={m.storyBuildOfTheWeek()} />
  </Variant>
</Story>

<Story
  name="BuildDetail"
  source="features/catalogue/BuildDetail.svelte"
  description={m.storyBuilddetailDescription()}
>
  <Variant label={m.storyDoorWithEverything()}>
    <div class={pageFrame}><BuildDetail build={buildPages.door} favourite={true} /></div>
  </Variant>
  <Variant label={m.storyPendingExtender()}>
    <div class={pageFrame}><BuildDetail build={buildPages.extender} favourite={false} /></div>
  </Variant>
</Story>

<Story
  name="RecordCard"
  source="features/catalogue/RecordCard.svelte"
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
  source="features/catalogue/RecordRow.svelte"
  description={m.storyRecordrowDescription()}
>
  <Variant label={m.storyFromARecordSummary()}>
    <List>
      <RecordRow record={records.single} />
      <RecordRow record={records.shared} />
    </List>
  </Variant>
  <Variant label={m.storyOnABuildPage()}>
    <List>
      {#each buildPages.door.records_held ?? [] as record (record.record_id)}
        <RecordRow {record} />
      {/each}
      {#each buildPages.door.records_former ?? [] as record (record.record_id)}
        <RecordRow {record} former />
      {/each}
      <RecordRow
        record={{
          record_id: 907,
          edition: "Java",
          catalogue_name: {
            formal: { first_line: m.storyFirstIris(), second_line: null },
            inline: m.storyFirstIris(),
          },
          since: "2025-03-01T00:00:00Z",
          until: "2025-04-01T00:00:00Z",
        }}
        former
      />
    </List>
  </Variant>
  <Variant label={m.storyTitleOnly()}>
    <List>
      {#each creator.stats.records_held as record (record.id)}
        <RecordRow record={{ ...record, record_id: record.id }} />
      {/each}
    </List>
  </Variant>
</Story>

<Story
  name="RecordTable"
  source="features/catalogue/RecordTable.svelte"
  description={m.storyRecordtableDescription()}
>
  <RecordTable records={recordTableFixtures()} caption={m.recordsTitle()} />
</Story>

<Story
  name="RecordSeriesTable"
  source="features/catalogue/RecordSeriesTable.svelte"
  description={m.storyRecordseriestableDescription()}
>
  <Variant label={recordCriterionLabel("smallest")}>
    <RecordSeriesTable records={recordSeriesFixtures()} caption={m.recordsTitle()} />
  </Variant>
  <Variant label={recordCriterionLabel("frontier")}>
    <RecordSeriesTable records={frontierSeriesFixtures()} caption={m.recordsTitle()} />
  </Variant>
</Story>

<Story
  name="RecordList"
  source="features/catalogue/RecordList.svelte"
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
  name="HolderTimeline"
  source="features/catalogue/HolderTimeline.svelte"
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
  source="features/catalogue/RecordDetail.svelte"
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
  source="features/catalogue/CreditedName.svelte"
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
  source="features/catalogue/SchematicViewer.svelte"
  description={m.storySchematicViewerDescription()}
>
  <SchematicViewer
    title={m.storyCopperBolt55()}
    schematicUrl="/fixtures/piston-door.schem"
    previewUrl="/fixtures/copper-door.svg"
    resourcePackUrl="/v1/schematic-resource-pack"
  />
</Story>
