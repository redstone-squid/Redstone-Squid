<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import ChevronUp from "@lucide/svelte/icons/chevron-up";
  import type { Snippet } from "svelte";
  import type { SvelteSet } from "svelte/reactivity";
  import * as m from "@/locales/messages.gen";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import FieldTable from "@/ui/forms/FieldTable.svelte";
  import { MOVEMENTS, type DraftField, type TimingRow } from "./draft-form";

  /**
   * A card's timings as a table, with the total times first. The visible and reset times, and
   * the card's `more` fields, wait behind a toggle until one is open or has a problem.
   */
  type Props = {
    rows: TimingRow[];
    more: DraftField[];
    category: string;
    /** The IDs of the detail fields that are open, which the toggle changes. */
    openDetails: SvelteSet<string>;
    issue: (field: DraftField) => boolean;
    fieldCell: Snippet<[DraftField, boolean?]>;
  };
  let { rows, more, category, openDetails, issue, fieldCell }: Props = $props();

  const movementLabels = {
    opening: m.draftTimingOpening,
    closing: m.draftTimingClosing,
    extension: m.draftTimingExtension,
    retraction: m.draftTimingRetraction,
  } satisfies Record<TimingRow["cells"][number]["movement"], () => string>;
  const kindLabels = {
    total: m.draftTimingTotal,
    visible: m.draftTimingVisible,
    reset: m.draftTimingReset,
  } satisfies Record<TimingRow["kind"], () => string>;
  const helps = $derived(
    (category === "extender"
      ? {
          total: m.draftExtenderTimeHelp,
          visible: m.draftExtenderTimeHelp,
          reset: m.draftExtenderResetHelp,
        }
      : {
          total: m.draftTimingTotalHelp,
          visible: m.draftTimingVisibleHelp,
          reset: m.draftTimingResetHelp,
        }) satisfies Record<TimingRow["kind"], () => string>,
  );

  const extras = $derived([
    ...rows
      .filter((row) => row.kind !== "total")
      .flatMap((row) => row.cells.map(({ field }) => field)),
    ...more,
  ]);
  const open = $derived(extras.some((field) => openDetails.has(field.id) || issue(field)));
  const shown = $derived(rows.filter((row) => row.kind === "total" || open));
  const movements = $derived(
    MOVEMENTS.filter((movement) =>
      shown.some((row) => row.cells.some((item) => item.movement === movement)),
    ),
  );
  const toggleLabel = $derived(
    rows.length > 0
      ? open
        ? m.draftFewerTimings()
        : m.draftMoreTimings()
      : open
        ? m.draftFewerDetails()
        : m.draftMoreDetails(),
  );

  function toggle() {
    const closing = open;
    for (const field of extras) {
      if (closing) openDetails.delete(field.id);
      else openDetails.add(field.id);
    }
  }
</script>

{#if shown.length > 0}
  <FieldTable
    label={m.draftTimingsLabel()}
    columns={movements.map((movement) => ({ id: movement, label: movementLabels[movement]() }))}
    rows={shown.map(({ kind, cells }) => ({
      id: kind,
      label: kindLabels[kind](),
      help: { label: m.draftHelpAbout({ label: kindLabels[kind]() }), text: helps[kind]() },
      cells: cells.map((item) => item.movement),
    }))}
  >
    {#snippet cell(kind, movement)}
      {@const found = shown
        .find((row) => row.kind === kind)
        ?.cells.find((item) => item.movement === movement)}
      {#if found}{@render fieldCell(found.field, true)}{/if}
    {/snippet}
  </FieldTable>
{/if}
{#if extras.length}
  {#if open}{#each more as field (field.id)}{@render fieldCell(field)}{/each}{/if}
  <div class="text-sm">
    <InlineButton
      icon={open ? ChevronUp : ChevronDown}
      aria-expanded={open}
      disabled={extras.some(issue)}
      onclick={toggle}>{toggleLabel}</InlineButton
    >
  </div>
{/if}
