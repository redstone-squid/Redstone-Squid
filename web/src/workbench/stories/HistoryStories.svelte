<script lang="ts">
  import * as m from "@/locales/messages-history.gen";
  import HolderTimeline from "@/features/catalogue/records/HolderTimeline.svelte";
  import { heldRecords } from "@/features/catalogue/records/held-records";
  import HeldRecords from "@/features/catalogue/records/HeldRecords.svelte";
  import RecordHistoryChart from "@/features/catalogue/records/RecordHistoryChart.svelte";
  import RecordFrontier from "@/features/catalogue/records/RecordFrontier.svelte";
  import RecordFrontierChart from "@/features/catalogue/records/RecordFrontierChart.svelte";
  import RestrictionGroups from "@/features/catalogue/records/RestrictionGroups.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import {
    buildDetailScenarios,
    buildFixtures,
    creatorStats,
    doorSizeRows,
    doorSizes,
    flightFrontier,
    frontierCompetitors,
    frontierRecord,
    holderChanges,
    longHistory,
    recordHistory,
    multiSizeFixtures,
    unnamedHistory,
  } from "@/workbench/fixtures";
  import DoorSizeTable from "@/features/catalogue/records/DoorSizeTable.svelte";
  import UnclearDoors from "@/features/catalogue/records/UnclearDoors.svelte";
  import OtherSizes from "@/features/catalogue/records/OtherSizes.svelte";
  import SizeComparison from "@/features/catalogue/records/SizeComparison.svelte";
  import RecentHolderChanges from "@/features/catalogue/records/RecentHolderChanges.svelte";
  import RecordChangeCards from "@/features/catalogue/records/RecordChangeCards.svelte";
  import RecordVariants from "@/features/catalogue/records/RecordVariants.svelte";
  import { buildKindLabel } from "@/locales/vocabulary.gen";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const buildPages = buildDetailScenarios();
  const holderHistory = recordHistory();
</script>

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
  name="RestrictionGroups"
  source="features/catalogue/records/RestrictionGroups.svelte"
  description={m.storyRecordfamiliesDescription()}
>
  <Variant label={m.storyOnABuildPage()}>
    <RestrictionGroups
      groups={buildPages.door.records ?? []}
      spans={buildPages.door.multi_size_records ?? []}
    />
  </Variant>
  <Variant label={m.storyOnACreatorPage()}>
    <RestrictionGroups
      groups={creatorStats().records}
      spans={creatorStats().multi_size_records}
      holders={creatorStats().record_holders}
    />
  </Variant>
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
  name="RecordFrontier"
  source="features/catalogue/records/RecordFrontier.svelte"
  description={m.recordFrontierChartDescription()}
>
  {@const record = frontierRecord()}
  <RecordFrontier {record}>
    {#snippet chart()}
      <RecordFrontierChart {record} competitors={frontierCompetitors()} />
    {/snippet}
  </RecordFrontier>
  <Variant label={buildKindLabel("flying_machine")}>
    <RecordFrontierChart {...flightFrontier()} />
  </Variant>
</Story>

<Story name="RecordVariants" source="features/catalogue/records/RecordVariants.svelte">
  <Layout pattern="cluster" gap="xs">
    <RecordVariants
      record={{ record_id: 901, edition: "Java", build_kind: "door" }}
      scope="all_time"
      apiBaseUrl=""
    />
  </Layout>
</Story>

<Story name="OtherSizes" source="features/catalogue/records/SizeComparison.svelte">
  {#each doorSizes() as shown (shown.category.opening)}
    <OtherSizes spans={multiSizeFixtures()[911] ?? []} edition="Java">
      {#snippet sizes()}
        <SizeComparison {...shown} recordScope={{ edition: "Java", scope: "all_time" }} />
      {/snippet}
    </OtherSizes>
  {/each}
</Story>

<Story name="DoorSizeTable" source="features/catalogue/records/DoorSizeTable.svelte">
  <DoorSizeTable rows={doorSizeRows()} caption={m.recordsBySize()} />
  <UnclearDoors builds={buildFixtures().slice(0, 1)} />
</Story>

<Story
  name="RecentHolderChanges"
  source="features/catalogue/records/RecentHolderChanges.svelte"
  description={m.storyHolderChangesDescription()}
>
  <RecentHolderChanges changes={holderChanges()} />
</Story>

<Story name="RecordChangeCards" source="features/catalogue/records/RecordChangeCards.svelte">
  <RecordChangeCards changes={holderChanges()} limit={3} />
</Story>
