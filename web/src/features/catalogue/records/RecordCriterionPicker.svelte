<script lang="ts">
  import type { BuildKind, RecordCriterion } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { recordCriterionLabel } from "@/locales/vocabulary.gen";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import { criterionName } from "./presentation";
  import { CRITERION_COLUMNS, recordsRoute, type RecordsState } from "./records-route";

  /**
   * Which record of each category the listing shows, or all of them side by side. The page
   * renders it into the filters' `criterion` slot: it needs no hydration, and swaps in place
   * with the results. It is empty when there is only one criterion to pick. `criteria` are
   * those the listing could show, whatever criteria `state` picks.
   */
  type Props = { url: URL; state: RecordsState; criteria: RecordCriterion[] };
  let { url, state, criteria }: Props = $props();

  const nav = $derived(recordsRoute(state.edition).at(url));
  const table = $derived(state.view === "grid");
  const shown = $derived(table ? undefined : state.record_criteria[0]);
  // These kinds keep their criteria when nothing matches, so the rows below don't jump.
  const usual: Partial<Record<BuildKind, readonly RecordCriterion[]>> = {
    door: CRITERION_COLUMNS,
    flying_machine: ["smallest", "fastest", "frontier"],
  };
  const available = $derived(criteria.length > 0 ? criteria : (usual[state.kind ?? "other"] ?? []));
  const offered = $derived(
    CRITERION_COLUMNS.filter((criterion) => available.includes(criterion) || criterion === shown),
  );
  // Compound criteria wait behind "More", each saying what it compares.
  const compound = {
    fastest_smallest: m.recordsCriterionFastestSmallestHint,
    smallest_fastest: m.recordsCriterionSmallestFastestHint,
    frontier: m.recordsCriterionFrontierHint,
  } as const;
  const isCompound = (criterion: RecordCriterion): criterion is keyof typeof compound =>
    criterion in compound;
  const choice = (criterion: RecordCriterion) => ({
    href: nav.update({
      criterion: criterion === "smallest" ? null : [criterion],
      view: null,
      page: null,
    }),
    current: criterion === shown,
  });
  const moreMenu = $derived({
    trigger: {
      variant: "segment" as const,
      label: table
        ? m.recordsCompare()
        : shown !== undefined && isCompound(shown)
          ? criterionName(shown)
          : m.recordsCriterionMore(),
      current: table || (shown !== undefined && isCompound(shown)),
    },
    items: [
      ...offered.filter(isCompound).map((criterion) => ({
        ...choice(criterion),
        label: criterionName(criterion),
        description: compound[criterion](),
      })),
      { kind: "separator" as const },
      {
        label: m.recordsCompare(),
        description: m.recordsCompareHint(),
        href: nav.update({ criterion: null, view: "table", page: null }),
        current: table,
      },
    ],
  });
</script>

{#snippet picker()}
  <SegmentedControl
    label={m.recordsCriterion()}
    items={offered
      .filter((criterion) => !isCompound(criterion))
      .map((criterion) => ({ ...choice(criterion), label: recordCriterionLabel(criterion) }))}
  >
    {#snippet more()}
      <Menu nojs align="start" label={m.recordsCriterionMore()} {...moreMenu} />
    {/snippet}
  </SegmentedControl>
{/snippet}

<div data-swap="records-criterion">
  {#if state.kind !== null && offered.length > 1}
    <FilterRow label={m.recordsCriterion()} children={picker} />
  {/if}
</div>
