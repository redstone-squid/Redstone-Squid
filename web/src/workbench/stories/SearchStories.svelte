<script lang="ts">
  import type { SavedFilterDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages-search.gen";
  import SavedFilters from "@/features/catalogue/filters/SavedFilters.svelte";
  import { buildsFilter, recordsFilter } from "@/features/catalogue/filters/saved-filters";
  import { readRecordsState } from "@/features/catalogue/records/records-route";
  import { readBuildsState } from "@/features/catalogue/builds/builds-route";
  import OpeningFilter from "@/features/catalogue/filters/OpeningFilter.svelte";
  import List from "@/ui/data/List.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { creatorStats, recordEditions, searchHits } from "@/workbench/fixtures";
  import OtherCatalogues from "@/features/catalogue/OtherCatalogues.svelte";
  import BuildScopePicker from "@/features/catalogue/builds/BuildScopePicker.svelte";
  import LinkPreviewCard from "@/features/catalogue/link-previews/LinkPreviewCard.svelte";
  import PopularFilters from "@/features/catalogue/records/PopularFilters.svelte";
  import RecordCriterionPicker from "@/features/catalogue/records/RecordCriterionPicker.svelte";
  import RecordScopePicker from "@/features/catalogue/records/RecordScopePicker.svelte";
  import BaselineHint from "@/features/catalogue/search/BaselineHint.svelte";
  import PeopleResults from "@/features/catalogue/search/PeopleResults.svelte";
  import SearchResultRow from "@/features/catalogue/search/SearchResultRow.svelte";
  import { tagDetail, tagFixtures } from "@/workbench/tag-fixtures";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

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
  const doors = buildsFilter(readBuildsState(new URLSearchParams("kind=door&sort=title")));
  const fastestDoors = recordsFilter(
    readRecordsState("Java", new URLSearchParams("opening=3x3&criterion=fastest")),
  );
  const saved: SavedFilterDetail[] = [
    { id: "doors", name: m.storyDoorBuilds(), filter: doors, is_default: true },
    { id: "fastest", name: m.storyFastest33PistonDoor(), filter: fastestDoors, is_default: false },
  ];

  // Pickers and hints build their links from the address of the listing they sit on.
  const listing = new URL("https://squid.test/records/java");
  const doorRecords = readRecordsState(
    "Java",
    new URLSearchParams("kind=door&restriction=full-seamless"),
  );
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

<Story name="SavedFilters" source="features/catalogue/filters/SavedFilters.svelte">
  <Variant label={m.savedFiltersDefaultBadge()}>
    <SavedFilters current={doors} {saved} />
  </Variant>
  <Variant label={m.storyUnsaved()}>
    <SavedFilters current={{ ...fastestDoors, opening: "5x5" }} {saved} />
  </Variant>
</Story>

<Story name="RecordScopePicker" source="features/catalogue/records/RecordScopePicker.svelte">
  <RecordScopePicker url={listing} edition="Java" scope="all_time" editions={recordEditions()} />
</Story>

<Story name="BuildScopePicker" source="features/catalogue/builds/BuildScopePicker.svelte">
  <BuildScopePicker url={new URL("https://squid.test/builds")} edition="Java" apiBaseUrl="" />
</Story>

<Story
  name="RecordCriterionPicker"
  source="features/catalogue/records/RecordCriterionPicker.svelte"
>
  <RecordCriterionPicker
    url={listing}
    state={doorRecords}
    criteria={["smallest", "fastest", "first", "frontier"]}
  />
</Story>

<Story name="PopularFilters" source="features/catalogue/records/PopularFilters.svelte">
  <PopularFilters url={listing} filters={doorRecords} />
</Story>

<Story
  name="SearchResultRow"
  source="features/catalogue/search/SearchResultRow.svelte"
  description={m.storySearchHitsDescription()}
>
  <Variant label={m.storyComfortable()}>
    <List>
      {#each searchHits() as hit, index (index)}<SearchResultRow {hit} query="flush" />{/each}
    </List>
  </Variant>
  <Variant label={m.storyCompactRows()}>
    <List>
      {#each searchHits() as hit, index (index)}<SearchResultRow {hit} compact />{/each}
    </List>
  </Variant>
</Story>

<Story name="PeopleResults" source="features/catalogue/search/PeopleResults.svelte">
  <PeopleResults
    people={[{ value: "sage", label: "CircuitSage", description: null, kind: "creator" }]}
  />
</Story>

<Story name="BaselineHint" source="features/catalogue/search/BaselineHint.svelte">
  <BaselineHint
    option={{
      id: 1,
      name: m.storyNoObservers(),
      opposite: m.storyWithObservers(),
      aliases: [],
      kinds: [],
    }}
    url={new URL("https://squid.test/search")}
    query="flush"
  />
</Story>

<Story
  name="LinkPreviewCard"
  source="features/catalogue/link-previews/LinkPreviewCard.svelte"
  description={m.storyLinkPreviewDescription()}
>
  <Layout pattern="grid">
    <LinkPreviewCard
      preview={{
        kind: "creator",
        name: "CircuitSage",
        avatar: null,
        pronouns: null,
        bio: m.storyAFastFlush55Door(),
        stats: creatorStats(),
      }}
    />
    <LinkPreviewCard preview={{ kind: "tag", tag: tagDetail(tagFixtures().illustrated) }} />
  </Layout>
</Story>

<Story name="OtherCatalogues" source="features/catalogue/OtherCatalogues.svelte">
  <OtherCatalogues />
</Story>
