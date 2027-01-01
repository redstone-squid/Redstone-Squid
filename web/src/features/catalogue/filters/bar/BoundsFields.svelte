<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { searchFieldLabel } from "@/locales/vocabulary.gen";
  import { metricLabel } from "@/features/catalogue/measurements";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import type { Measurement } from "@/features/catalogue/filters/catalogue-filters";
  import { unitOf, type ListingFilters } from "./listing-filters.svelte";

  /** The lowest and highest value of each measurement in `fields`. The panel's title names a lone one. */
  type Props = { bar: ListingFilters; fields: readonly Measurement[] };
  let { bar, fields }: Props = $props();
  const ends = $derived([
    ["min", m.recordsFilterMinimum()],
    ["max", m.recordsFilterMaximum()],
  ] as const);
</script>

{#each fields as field (field)}
  <FieldGroup
    label={searchFieldLabel(field === "length" ? "extender_length" : field) ?? metricLabel(field)}
    labelVisibility={fields.length === 1 ? "hidden" : "visible"}
    hint={field === "pinhole_size" ? m.draftMovementPinholeHelp() : undefined}
    layout="row"
    compound
  >
    {#each ends as [end, label] (end)}
      <TextField
        name={`${field}_${end}`}
        {label}
        value={String(bar.chosen.measurements[`${field}_${end}`] ?? "")}
        suffix={unitOf(field)}
        width="sm"
        inputmode={field === "speed" ? "decimal" : "numeric"}
        pattern={field === "speed" ? "[0-9]+([.][0-9]+)?" : "[0-9]+"}
      />
    {/each}
  </FieldGroup>
{/each}
