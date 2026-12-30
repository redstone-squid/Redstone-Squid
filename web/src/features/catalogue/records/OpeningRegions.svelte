<script lang="ts">
  import { sortBy } from "es-toolkit";
  import type { RecordView } from "@/generated/types.gen";
  import { openingSides } from "@/features/catalogue/filters/door-opening";
  import { describeRegion, regionContains, regionDistance } from "./door-regions";
  import type { DoorSizeRow } from "./DoorSizeTable.svelte";
  import OtherSizes from "./OtherSizes.svelte";
  import { openingHref, scopeOf } from "./presentation";
  import type { RecordScope } from "./records-route";

  /** Who holds a smallest door record's category at the sizes around its own, and at every size. */
  type Props = {
    record: Pick<
      RecordView,
      | "record_id"
      | "catalogue_name"
      | "edition"
      | "release"
      | "criterion"
      | "contenders"
      | "opening_regions"
      | "multi_size_records"
    >;
    recordScope?: RecordScope;
  };
  let { record, recordScope }: Props = $props();
  /** How many sizes to show before the rest go behind a summary line. */
  const NEARBY = 5;

  const category = $derived(record.contenders);
  const own = $derived(openingSides(category?.opening ?? ""));
  const builds = $derived(
    new Map((record.opening_regions?.builds ?? []).map((build) => [build.id, build])),
  );
  const regions = $derived(
    sortBy(record.opening_regions?.regions ?? [], [
      ({ region }) => region.domain.origin[0],
      ({ region }) => region.domain.origin[1],
      ({ region }) => region.domain.origin[2],
    ]).map(({ region, volume }, index) => {
      const { opening, limits } = describeRegion(region);
      const single = (region.domain.steps ?? []).length === 0;
      const row: DoorSizeRow = {
        id: String(index),
        sizes: opening,
        limits,
        href:
          single && category != null && (category.pattern_slug ?? []).length > 0
            ? openingHref(
                { ...category, opening: region.domain.origin.join("x") },
                record.criterion,
                scopeOf(record, recordScope),
              )
            : undefined,
        volume,
        holders: (region.ranking.holder_ids ?? []).flatMap((id) => builds.get(id) ?? []),
        current: own !== null && regionContains(region, own),
      };
      return {
        row,
        distance: own === null ? 0 : row.current === true ? -1 : regionDistance(region, own),
      };
    }),
  );
  const nearby = $derived.by(() => {
    const nearest = new Set(sortBy(regions, [({ distance }) => distance]).slice(0, NEARBY));
    return regions.filter((region) => nearest.has(region));
  });
</script>

<OtherSizes
  rows={nearby.map(({ row }) => row)}
  all={regions.map(({ row }) => row)}
  spans={record.multi_size_records ?? []}
  edition={record.edition}
  unsettled={record.opening_regions?.unsettled}
/>
