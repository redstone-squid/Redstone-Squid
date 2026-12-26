<script lang="ts">
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";

  let { onswap }: { onswap: (url: URL, data: string[]) => void } = $props();
</script>

<FilterBar name="records" data={["Door"]} {onswap}>
  <FilterButton label="Door type" value="Any">
    <FilterPanel action="/records" hidden={[["view", "grid"]]} title="Door type" applyLabel="Apply">
      <ChoiceGroup
        name="door_type"
        label="Door type"
        options={[
          { value: "", label: "Any" },
          { value: "Door", label: "Door" },
        ]}
        value=""
      />
    </FilterPanel>
  </FilterButton>
  <FilterButton label="Pattern" value="Any">
    <FilterPanel action="/records" title="Pattern" applyLabel="Apply">
      <ChoiceGroup
        type="checkbox"
        name="pattern"
        label="Pattern"
        options={[
          { value: "regular", label: "Regular" },
          { value: "funnel", label: "Funnel" },
        ]}
        value={[]}
      />
    </FilterPanel>
  </FilterButton>
  <a href="/records?view=grid">Clear filters</a>
  <a href="/builds">Builds</a>
</FilterBar>
<div data-swap="results"></div>
