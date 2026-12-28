<script lang="ts">
  import BuildLabel from "./BuildLabel.svelte";
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Text from "@/ui/content/Text.svelte";
  import DataTable from "@/ui/table/DataTable.svelte";
  import type { DataTableColumn, DataTableSort, SortDirection } from "@/ui/table/types";
  import BuildPreview from "./BuildPreview.svelte";
  import { listedOpening, scalingFacts } from "./door-sizes";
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
   * A door of more than one size has measurements only at an opening the list is filtered to.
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

  /** What to compare a build by. An example's measurements don't compare with other doors'. */
  function compared(build: PublicBuildSummary) {
    const { scaling } = build;
    if (scaling == null)
      return {
        size: measurement(buildSize(build.dimensions), build.dimensions_approximate),
        volume: catalogueVolume(build) ?? m.buildTimingUnknown(),
        opening: { ticks: build.opening_time, approximate: build.opening_time_approximate },
        closing: { ticks: build.closing_time, approximate: build.closing_time_approximate },
      };
    const at = "at" in scaling ? scaling.at : null;
    if (at == null) return null;
    return {
      size: m.buildTimingUnknown(),
      volume: at.volume == null ? m.buildTimingUnknown() : m.buildBlocks({ count: at.volume }),
      opening: { ticks: at.opening_time ?? null, approximate: false },
      closing: { ticks: at.closing_time ?? null, approximate: false },
    };
  }

  // Each timing column picks its unit from every row, so a column never mixes units.
  const units = $derived({
    opening: timeUnit(builds.map((build) => compared(build)?.opening.ticks ?? null)),
    closing: timeUnit(builds.map((build) => compared(build)?.closing.ticks ?? null)),
  });
  const time = (build: PublicBuildSummary, column: "opening" | "closing") => {
    const measured = compared(build)?.[column];
    return measured === undefined
      ? m.doorSizesVaries()
      : timing(measured.ticks, units[column], measured.approximate);
  };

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
      value: (build) => compared(build)?.size ?? m.doorSizesVaries(),
      numeric: true,
      hideable: true,
    },
    {
      id: "volume",
      header: m.catalogueVolume(),
      value: (build) => compared(build)?.volume ?? m.doorSizesVaries(),
      numeric: true,
      sortKey: "volume",
      hideable: true,
    },
    {
      id: "opening",
      header: m.buildOpening(),
      value: (build) => valueText(time(build, "opening")),
      numeric: true,
      sortKey: "opening",
    },
    {
      id: "closing",
      header: m.buildClosing(),
      value: (build) => valueText(time(build, "closing")),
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
  rowHref={(build) => buildHref(build.id, listedOpening(build))}
  {sort}
  {sortHref}
  {hidden}
  {visibilityHref}
  labels={tableLabels()}
>
  {#snippet cell(build, column)}
    {#if column.id === "build"}
      {@const sizes = scalingFacts(build)}
      <Layout pattern="cluster" gap="xs" align="center" wrap={false}>
        <BuildPreview {build} thumbnail="square" class="size-8 shrink-0 rounded-xs" />
        <span>
          <BuildLabel {build} />
          {#if sizes !== null}
            <Text as="span" size="xs" tone="muted" class="block">{sizes.join(" · ")}</Text>
          {/if}
        </span>
        {#if highlight?.ids.includes(build.id)}
          <Badge tone="success">{highlight.label}</Badge>
        {/if}
      </Layout>
    {:else if column.id === "opening" || column.id === "closing"}
      {@const value = time(build, column.id)}
      {#if typeof value === "string"}{value}{:else}<Timestamp {...value} />{/if}
    {:else}
      {column.value(build) ?? ""}
    {/if}
  {/snippet}
  {#snippet empty()}
    <EmptyState title={m.catalogueBuildsEmpty()} />
  {/snippet}
</DataTable>
