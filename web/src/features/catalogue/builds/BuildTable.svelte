<script lang="ts">
  import BuildLabel from "./BuildLabel.svelte";
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import { openingSummary } from "@/locales/openings";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Text from "@/ui/content/Text.svelte";
  import DataTable from "@/ui/table/DataTable.svelte";
  import type { DataTableColumn, DataTableSort, SortDirection } from "@/ui/table/types";
  import BuildPreview from "./BuildPreview.svelte";
  import {
    buildHref,
    buildName,
    buildSize,
    buildVersionLines,
    catalogueVolume,
  } from "./presentation";
  import { measurement, timing, valueText } from "@/features/catalogue/measurements";
  import { tableLabels } from "@/features/catalogue/tables";

  /**
   * Builds side by side for comparing measurements, such as the doors competing for a record.
   * Sorting and hidden columns are links the page answers: the sort keys are `title`,
   * `volume`, `opening`, and `submitted`, and `sortHref` maps them to the API's sort.
   * `highlight` marks builds by id with `highlightLabel`, such as the current holder.
   */
  type Props = {
    builds: PublicBuildSummary[];
    caption: string;
    captionHidden?: boolean;
    sort?: DataTableSort;
    sortHref?: (key: string, direction: SortDirection) => string;
    hidden?: string[];
    visibilityHref?: (hidden: string[]) => string;
    highlight?: { ids: number[]; label: string };
  };
  let {
    builds,
    caption,
    captionHidden = false,
    sort = null,
    sortHref,
    hidden = [],
    visibilityHref,
    highlight,
  }: Props = $props();

  // Each timing column picks its unit from every row, so a column never mixes units.
  const units = $derived({
    opening: timeUnit(builds.map((build) => build.opening_time)),
    closing: timeUnit(builds.map((build) => build.closing_time)),
  });
  const timings = $derived({
    opening: (build: PublicBuildSummary) =>
      timing(build.opening_time, units.opening, build.opening_time_approximate),
    closing: (build: PublicBuildSummary) =>
      timing(build.closing_time, units.closing, build.closing_time_approximate),
  });

  const columns: DataTableColumn<PublicBuildSummary>[] = [
    { id: "build", header: m.catalogueBuild(), value: buildName, sortKey: "title", width: "lg" },
    {
      id: "creators",
      header: m.buildCreators(),
      value: (build) => formatList(build.creators.map((creator) => creator.name)),
      truncate: true,
      hideable: true,
    },
    {
      id: "size",
      header: m.buildDimensions(),
      value: (build) => measurement(buildSize(build.dimensions), build.dimensions_approximate),
      numeric: true,
      hideable: true,
    },
    {
      id: "volume",
      header: m.catalogueVolume(),
      value: (build) => catalogueVolume(build) ?? m.buildTimingUnknown(),
      numeric: true,
      sortKey: "volume",
      hideable: true,
    },
    {
      id: "opening",
      header: m.buildOpening(),
      value: (build) => valueText(timings.opening(build)),
      numeric: true,
      sortKey: "opening",
    },
    {
      id: "closing",
      header: m.buildClosing(),
      value: (build) => valueText(timings.closing(build)),
      numeric: true,
      hideable: true,
    },
    {
      id: "versions",
      header: m.recordVersionScope(),
      value: (build) => buildVersionLines(build).join(" · "),
      hideable: true,
    },
    {
      id: "submitted",
      header: m.catalogueSubmitted(),
      value: (build) =>
        build.created_at === null ? "" : m.catalogueDate({ date: build.created_at }),
      sortKey: "submitted",
      hideable: true,
    },
  ];
</script>

<DataTable
  {caption}
  {captionHidden}
  {columns}
  rows={builds}
  getRowId={(build) => String(build.id)}
  rowHref={(build) => buildHref(build.id)}
  {sort}
  {sortHref}
  {hidden}
  {visibilityHref}
  labels={tableLabels()}
>
  {#snippet cell(build, column)}
    {#if column.id === "build"}
      <Layout pattern="cluster" gap="xs" align="center" wrap={false}>
        <BuildPreview {build} thumbnail="square" class="size-8 shrink-0 rounded-xs" />
        <span>
          <BuildLabel {build} />
          {#if build.catalogue_name.opening != null}
            <Text as="span" size="xs" tone="muted" class="block"
              >{openingSummary(build.catalogue_name.opening)}</Text
            >
          {/if}
        </span>
        {#if highlight?.ids.includes(build.id)}
          <Badge tone="success">{highlight.label}</Badge>
        {/if}
      </Layout>
    {:else if column.id === "opening" || column.id === "closing"}
      {@const value = timings[column.id](build)}
      {#if typeof value === "string"}{value}{:else}<Timestamp {...value} />{/if}
    {:else}
      {column.value(build) ?? ""}
    {/if}
  {/snippet}
  {#snippet empty()}
    <EmptyState title={m.catalogueBuildsEmpty()} />
  {/snippet}
</DataTable>
