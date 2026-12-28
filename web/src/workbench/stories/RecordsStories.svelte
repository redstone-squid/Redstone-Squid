<script lang="ts">
  import * as m from "@/locales/messages-records.gen";
  import { recordCriterionLabel } from "@/locales/vocabulary.gen";
  import RecordCard from "@/features/catalogue/records/RecordCard.svelte";
  import RecordList from "@/features/catalogue/records/RecordList.svelte";
  import RecordRow from "@/features/catalogue/records/RecordRow.svelte";
  import RecordSeriesCards from "@/features/catalogue/records/RecordSeriesCards.svelte";
  import RecordTable from "@/features/catalogue/records/RecordTable.svelte";
  import List from "@/ui/data/List.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import {
    frontierSeriesFixtures,
    openingRecords,
    recordPerCriterion,
    recordScenarios,
    recordSeriesFixtures,
    recordTableFixtures,
    seriesSpanFixtures,
  } from "@/workbench/fixtures";
  import FollowRecord from "@/features/catalogue/records/FollowRecord.svelte";
  import OpeningRecordRow from "@/features/catalogue/records/OpeningRecordRow.svelte";
  import RecordCategoryTable from "@/features/catalogue/records/RecordCategoryTable.svelte";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const records = recordScenarios();
</script>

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

<Story name="RecordCategoryTable" source="features/catalogue/records/RecordCategoryTable.svelte">
  <RecordCategoryTable
    records={recordPerCriterion().map((record) => ({ ...record, category_id: 1 }))}
    criteria={["smallest", "fastest", "first"]}
    caption={m.recordsTitle()}
  />
</Story>

<Story name="OpeningRecordRow" source="features/catalogue/records/OpeningRecordRow.svelte">
  <List>
    {#each openingRecords() as record, index (index)}
      <OpeningRecordRow
        {record}
        title={record.catalogue_name.inline}
        recordScope={{ edition: "Java", scope: "all_time" }}
      />
    {/each}
  </List>
</Story>

<Story name="FollowRecord" source="features/catalogue/records/FollowRecord.svelte" inert>
  <Layout pattern="cluster" gap="lg">
    <Variant label={m.storyOff()}><FollowRecord follow={{ subscription: null }} /></Variant>
    <Variant label={m.storySaved()}><FollowRecord follow={{ subscription: 1 }} /></Variant>
  </Layout>
</Story>
