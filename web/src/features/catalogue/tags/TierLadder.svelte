<script lang="ts">
  import type { TagSummary } from "@/generated/types.gen";
  import { restrictionRoute } from "@/navigation/tags";
  import Link from "@/ui/content/Link.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
   * A family's tiers in rules order, strongest first, each linking to its page. `current` marks
   * the page's own tier.
   */
  type Props = { tiers: TagSummary[]; label: string; current?: number };
  let { tiers, label, current }: Props = $props();
</script>

<Layout as="ol" pattern="cluster" gap="xs" aria-label={label}>
  {#each tiers as tier, index (tier.id)}
    <li>
      {#if index > 0}<span aria-hidden="true" class="text-fg-muted">›</span>{/if}
      <Link
        href={restrictionRoute({ slug: tier.slug }).href()}
        variant="standalone"
        current={tier.id === current}>{tier.name}</Link
      >
    </li>
  {/each}
</Layout>
