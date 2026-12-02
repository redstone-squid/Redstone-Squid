<script lang="ts">
  import type { DoorRegionPage, OpeningCondition, OpeningGrid } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import RecordHolder from "./RecordHolder.svelte";

  let { listing }: { listing: DoorRegionPage } = $props();
  const holders = $derived(
    new Map(listing.holders.map((holder) => [holder.build_id, { ...holder, id: holder.build_id }])),
  );
  const variables = ["n", "m", "k"] as const;

  function opening(grid: OpeningGrid): string {
    return grid.origin
      .map((origin, axis) => {
        const stepIndex = (grid.steps ?? []).findIndex((step) => (step.delta[axis] ?? 0) !== 0);
        const step = grid.steps?.[stepIndex];
        if (step === undefined) return String(origin);
        const increment = step.delta[axis] ?? 0;
        return `(${origin}+${increment === 1 ? "" : increment}${variables[stepIndex] ?? ""})`;
      })
      .join(" × ");
  }

  function bounds(grid: OpeningGrid): string[] {
    return (grid.steps ?? []).map((step, index) => {
      const variable = variables[index] ?? "";
      return step.last === null
        ? m.recordsRegionUnbounded({ variable })
        : m.recordsRegionBounded({ variable, maximum: step.last });
    });
  }

  function condition({ terms, sign }: OpeningCondition): string {
    const axes = ["w", "h", "d"] as const;
    const polynomial = terms
      .map(([powers, coefficient]) => {
        const product = powers
          .map((power, axis) =>
            power === 0 ? "" : `${axes[axis] ?? ""}${power === 1 ? "" : `^${power}`}`,
          )
          .join("");
        const magnitude = Math.abs(coefficient);
        return `${coefficient < 0 ? " − " : " + "}${magnitude === 1 && product !== "" ? "" : magnitude}${product}`;
      })
      .join("")
      .replace(/^ \+ /, "")
      .trim();
    return `${polynomial === "" ? "0" : polynomial} ${sign < 0 ? "<" : sign > 0 ? ">" : "="} 0`;
  }
</script>

<List>
  {#each listing.items as entry (JSON.stringify(entry.query))}
    {@const result = entry.published?.result}
    {@const regions = result?.regions ?? []}
    <ListItem
      title={entry.category_name?.inline ?? entry.query.orientation ?? m.navRecords()}
      description={entry.version_label ??
        m.recordsRegionAllTime({ edition: entry.query.edition ?? "Java" })}
    >
      {#if entry.latest.result?.status !== "exact"}
        <Text size="sm" tone="muted">
          {regions.length > 0 ? m.recordsRegionPrevious() : m.recordsRegionUnavailable()}
        </Text>
      {/if}
      {#if regions.length > 0}
        <Disclosure summary={m.recordsRegionCount({ count: regions.length })}>
          <List>
            {#each regions as region, index (index)}
              {@const ids = region.resolution.holder_ids ?? []}
              {@const winners = ids.flatMap((id) => holders.get(id) ?? [])}
              {@const ranges = bounds(region.domain)}
              {@const conditions = (region.conditions ?? []).map(condition)}
              <ListItem title={opening(region.domain)} density="compact">
                {#if ranges.length > 0}
                  <Text size="sm" tone="muted">{formatList(ranges)}</Text>
                {/if}
                {#if conditions.length > 0}
                  <Text size="sm" tone="muted"
                    >{m.recordsRegionConditions({ conditions: formatList(conditions) })}</Text
                  >
                {/if}
                {#each region.excluded_lines ?? [] as excluded, line (line)}
                  <Text size="sm" tone="muted">
                    {m.recordsRegionExcept({
                      opening: opening(excluded),
                      bounds: formatList(bounds(excluded)),
                    })}
                  </Text>
                {/each}
                {#if winners.length > 0}
                  <RecordHolder holders={winners} />
                {:else}
                  <Text size="sm" tone="muted">{m.recordsRegionNoHolder()}</Text>
                {/if}
              </ListItem>
            {/each}
          </List>
        </Disclosure>
      {:else if entry.latest.result?.status === "exact"}
        <Text size="sm" tone="muted">{m.recordsRegionNoHolder()}</Text>
      {/if}
    </ListItem>
  {/each}
</List>
