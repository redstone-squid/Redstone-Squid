<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { BrowserApi } from "@/api-client/mutation";
  import { unwrap } from "@/api-client/api-error";
  import { minecraftVersionsList } from "@/generated/sdk.gen";
  import { pageQueryClient } from "@/ui/lib/query-client";
  import type {
    MinecraftVersionsListResponse,
    PageAnchor,
    VersionDetail,
    BuildTagChoices,
    OpeningChoice,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { formatList } from "@/locales/format";
  import Text from "@/ui/content/Text.svelte";
  import Link from "@/ui/content/Link.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import { buildsRoute, readBuildsState } from "./builds-route";
  import { hasFilters, NO_FILTERS } from "./records-route";
  import CatalogueFilterFields from "./CatalogueFilterFields.svelte";

  type Props = {
    url: URL;
    apiBaseUrl: string;
    choices: BuildTagChoices;
    /** Suggested door openings; empty unless the page lists doors. */
    openings: OpeningChoice[];
    /** Why the API rejected the opening expression; the listing then ignores it. */
    openingError?: string;
    queryError?: string;
  };
  let props: Props = $props();

  // The bar keeps its own address and data, since swapping the results doesn't reload it.
  // svelte-ignore state_referenced_locally
  let url = $state(props.url);
  // svelte-ignore state_referenced_locally
  let data = $state({
    choices: props.choices,
    openings: props.openings,
    openingError: props.openingError,
    queryError: props.queryError,
  });
  const filters = $derived(readBuildsState(url.searchParams));
  // Kinds with records share the records page's filters.
  const catalogueKind = $derived(
    filters.kind === "door" || filters.kind === "extender" ? filters.kind : null,
  );

  // The release catalogue is shared by every door and extender query and paged independently of the builds.
  const releases = createQuery(
    () => ({
      queryKey: ["build-filter-releases", props.apiBaseUrl],
      enabled: catalogueKind !== null,
      staleTime: 30 * 60_000,
      queryFn: async ({ signal }) => {
        const client = new BrowserApi(props.apiBaseUrl).client;
        const versions: VersionDetail[] = [];
        let next: PageAnchor | null = {};
        do {
          const page: MinecraftVersionsListResponse = unwrap(
            await minecraftVersionsList({ client, query: { ...next, page_size: 50 }, signal }),
          );
          versions.push(...page.items);
          next = page.next;
        } while (next);
        return versions;
      },
    }),
    () => pageQueryClient(),
  );
  const releaseOptions = $derived(
    (releases.data ?? [])
      .filter((v) => filters.edition === undefined || v.edition === filters.edition)
      .map((v) => ({ value: String(v.id), label: v.display_name })),
  );
  const releaseLabel = $derived(
    releaseOptions.find((option) => option.value === String(filters.version))?.label ??
      String(filters.version ?? ""),
  );
  const nav = $derived(buildsRoute.at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });
  const tagForm = $derived(nav.form(["tag"], { page: null }));
  const groups = $derived([
    { title: m.recordsFilterPattern(), options: data.choices.patterns },
    { title: m.recordsFilterRestrictions(), options: data.choices.restrictions },
    { title: m.buildsTags(), options: data.choices.tags },
  ]);
  const known = $derived(
    new Map(groups.flatMap(({ options }) => options.map((o) => [o.value, o.name] as const))),
  );
</script>

<FilterBar
  name="builds"
  {data}
  onswap={(next, swapped) => {
    url = next;
    data = swapped;
  }}
>
  {#if catalogueKind !== null}
    <CatalogueFilterFields
      {url}
      {filters}
      kind={catalogueKind}
      builds
      choices={{
        ...data.choices,
        tags: data.choices.tags.filter(
          (option) => option.available || filters.tags.includes(option.value),
        ),
        creators: data.choices.creators ?? [],
        door_orientations: data.choices.door_orientations ?? [],
        extender_directions: data.choices.extender_directions ?? [],
        openings: data.openings,
      }}
      searchLabel={m.navSearchBuilds()}
      queryError={data.queryError}
      openingError={data.openingError}
    />
    <FilterButton
      label={m.recordsEdition()}
      value={filters.edition ?? m.recordsFilterAny()}
      active={filters.edition !== undefined}
      clearHref={go({ edition: null, version: null })}
      labels={{ clear: m.recordsFilterClear({ filter: m.recordsEdition() }) }}
    >
      <FilterPanel
        {...nav.form(["edition"], { page: null, version: null })}
        title={m.recordsEdition()}
        applyLabel={m.recordsFilterApply()}
      >
        <ChoiceGroup
          name="edition"
          label={m.recordsEdition()}
          labelVisibility="hidden"
          value={filters.edition ?? ""}
          options={[
            { value: "", label: m.recordsFilterAny() },
            { value: "Java", label: m.recordsEditionJava() },
            { value: "Bedrock", label: m.recordsEditionBedrock() },
          ]}
        />
      </FilterPanel>
    </FilterButton>
    <FilterButton
      label={m.workbenchMinecraftVersion()}
      value={filters.version === undefined ? m.recordsFilterAny() : releaseLabel}
      active={filters.version !== undefined}
      clearHref={go({ version: null })}
      labels={{ clear: m.recordsFilterClear({ filter: m.workbenchMinecraftVersion() }) }}
    >
      <FilterPanel
        {...nav.form(["version"], { page: null })}
        title={m.workbenchMinecraftVersion()}
        applyLabel={m.recordsFilterApply()}
      >
        <ChoiceGroup
          name="version"
          label={m.workbenchMinecraftVersion()}
          labelVisibility="hidden"
          value={String(filters.version ?? "")}
          options={[{ value: "", label: m.recordsFilterAny() }, ...releaseOptions]}
          search={{ label: m.recordsScopeSearch(), empty: m.recordsScopeEmpty() }}
        />
        {#if releases.isPending || releases.isError}
          <Text size="sm" tone="muted"
            >{releases.isError ? m.recordsFilterFailed() : m.recordsFilterLoading()}</Text
          >
        {/if}
      </FilterPanel>
    </FilterButton>
    {#if hasFilters(filters) || filters.edition !== undefined || filters.version !== undefined || filters.q !== ""}
      <Link href={go({ ...NO_FILTERS, edition: null, version: null, q: null })} variant="standalone"
        >{m.buildsClearFilters()}</Link
      >
    {/if}
  {:else}
    {#each groups as group (group.title)}
      {@const selected = filters.tags.filter(
        (slug) =>
          group.options.some((o) => o.value === slug) ||
          (!known.has(slug) && group.title === m.buildsTags()),
      )}
      {@const others = filters.tags.filter((slug) => !selected.includes(slug))}
      {@const options = [
        ...selected.filter((slug) => !known.has(slug)).map((value) => ({ value, label: value })),
        ...group.options.map((o) => ({
          value: o.value,
          label: o.name,
          disabled: !o.available && !selected.includes(o.value),
        })),
      ]}
      <FilterButton
        label={group.title}
        value={selected.length > 0
          ? formatList(selected.map((slug) => known.get(slug) ?? slug))
          : m.recordsFilterAny()}
        active={selected.length > 0}
        muted={!group.options.some((option) => option.available)}
        clearHref={go({ tag: others })}
        labels={{ clear: m.buildsRemoveFilter({ filter: group.title }) }}
      >
        <FilterPanel
          action={tagForm.action}
          hidden={[...tagForm.hidden, ...others.map((value): [string, string] => ["tag", value])]}
          title={group.title}
          applyLabel={m.buildsApply()}
        >
          <ChoiceGroup
            type="checkbox"
            name="tag"
            label={group.title}
            labelVisibility="hidden"
            {options}
            value={selected}
          />
          {#if !group.options.some((option) => option.available)}
            <Text size="sm" tone="muted">{m.recordsFilterNoneLeft()}</Text>
          {/if}
        </FilterPanel>
      </FilterButton>
    {/each}
    {#if filters.opening !== "" || filters.tags.length > 0}
      <Link href={go({ opening: null, tag: null })} variant="standalone"
        >{m.buildsClearFilters()}</Link
      >
    {/if}
  {/if}
</FilterBar>
