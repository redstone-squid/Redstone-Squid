<script lang="ts">
  import * as m from "@/locales/messages-buildpage.gen";
  import DoorSizes from "@/features/catalogue/builds/DoorSizes.svelte";
  import BuildVersions from "@/features/catalogue/builds/BuildVersions.svelte";
  import BuildOverview from "@/features/catalogue/builds/BuildOverview.svelte";
  import { buildKindLabel } from "@/locales/vocabulary.gen";
  import { recordMeasurements } from "@/features/catalogue/measurements";
  import SchematicViewer from "@/features/catalogue/builds/SchematicViewer.svelte";
  import VersionReport from "@/features/catalogue/builds/VersionReport.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import {
    DOOR_CHECKS,
    buildDetailScenarios,
    buildScenarios,
    buildVersionScenarios,
    recordPerCriterion,
  } from "@/workbench/fixtures";
  import BuildReference from "@/features/catalogue/builds/BuildReference.svelte";
  import FavouriteToggle from "@/features/catalogue/builds/FavouriteToggle.svelte";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const builds = buildScenarios();
  const buildPages = buildDetailScenarios();
  const versions = buildVersionScenarios();
  const [fastest] = recordPerCriterion().slice(3);
</script>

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
  <Variant label={buildKindLabel("flying_machine")}>
    <BuildOverview build={buildPages.flyingMachine} />
    <BuildReference build={buildPages.flyingMachine} />
  </Variant>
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

<Story name="BuildReference" source="features/catalogue/builds/BuildReference.svelte">
  <BuildReference build={buildPages.door} />
</Story>

<Story name="BuildVersions" source="features/catalogue/builds/BuildVersions.svelte">
  {#each [[m.storyVersionsUntested(), versions.untested], [m.storyVersionsTested(), versions.tested], [m.storyVersionsUnconfirmed(), versions.unconfirmed]] as const as [label, { build, results, signedIn }] (label)}
    {#snippet report()}<VersionReport {build} apiBaseUrl="" />{/snippet}
    <Variant {label}>
      <BuildVersions {build} {results} form={{}} report={signedIn ? report : undefined} />
    </Variant>
  {/each}
</Story>

<Story name="FavouriteToggle" source="features/catalogue/builds/FavouriteToggle.svelte" inert>
  <Layout pattern="cluster" gap="lg">
    <Variant label={m.storyOff()}>
      <FavouriteToggle buildId={1} favourite={false} apiBaseUrl="" />
    </Variant>
    <Variant label={m.storySaved()}>
      <FavouriteToggle buildId={1} favourite apiBaseUrl="" />
    </Variant>
  </Layout>
</Story>

<Story
  name="SchematicViewer"
  source="features/catalogue/builds/SchematicViewer.svelte"
  description={m.storySchematicViewerDescription()}
>
  <SchematicViewer
    title={m.storyCopperBolt55()}
    viewUrl="/fixtures/piston-door.view"
    previewUrl="/fixtures/copper-door.svg"
    resourcePackUrl="/v1/schematic-resource-pack"
    doorCycle={{
      uses: [
        { tick: 0, position: [0, 1, 2] },
        { tick: 20, position: [0, 1, 2] },
      ],
    }}
    measure={{ apiBaseUrl: "", buildId: 1, schematicId: 1 }}
  />
</Story>
