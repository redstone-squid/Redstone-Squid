<script lang="ts">
  import * as m from "@/locales/messages-builds.gen";
  import { recordFactLabel } from "@/locales/vocabulary.gen";
  import BuildCard from "@/features/catalogue/builds/BuildCard.svelte";
  import BuildFacts from "@/features/catalogue/builds/BuildFacts.svelte";
  import BuildMention from "@/features/catalogue/builds/BuildMention.svelte";
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import BuildRow from "@/features/catalogue/builds/BuildRow.svelte";
  import BuildTable from "@/features/catalogue/builds/BuildTable.svelte";
  import List from "@/ui/data/List.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { buildFixtures, buildScenarios } from "@/workbench/fixtures";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const builds = buildScenarios();
  const sortHref = (key: string, direction: string) =>
    `?sort=${direction === "desc" ? "-" : ""}${key}#buildtable`;
  const visibilityHref = (hidden: string[]) => `?hide=${hidden.join(",")}#buildtable`;
</script>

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
