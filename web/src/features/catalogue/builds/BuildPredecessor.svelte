<script lang="ts">
  import type { BuildDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildRoute } from "@/navigation/builds";
  import Link from "@/ui/content/Link.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /** The build another is a new version of, and what changed since. Renders nothing without one. */
  let { build }: { build: BuildDetail } = $props();
</script>

{#if build.predecessor_id}
  <Section title={m.buildIterationChanges()}>
    <Link href={buildRoute({ id: build.predecessor_id }).href()}
      >{m.buildIterationBasedOn({ id: build.predecessor_id })}</Link
    >
    <p>{build.iteration_note}</p>
    {#each build.measurement_changes ?? [] as change (change.label)}
      <p>
        {change.label} · {change.before ?? m.buildIterationNew()} → {change.after ??
          m.buildTimingUnknown()}
        {change.unit === "blocks" ? m.draftUnitBlocks() : m.draftUnitGameTicks()}
      </p>
    {/each}
  </Section>
{/if}
