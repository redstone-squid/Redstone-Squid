<script lang="ts">
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import VisuallyHidden from "@/ui/content/VisuallyHidden.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import { buildHref, buildName, type BuildIdentity } from "./presentation";

  /**
   * A record's holder named by its creators, for places too narrow for build titles. The
   * thumbnail links to the first build; co-holders only add a count, since almost every record
   * has one holder and the record page lists them all. `linked: false` drops the build link, for
   * a holder that is only context, such as the one a new holder replaced.
   */
  type Props = { holders: BuildIdentity[]; linked?: boolean };
  let { holders, linked = true }: Props = $props();
  const [holder] = $derived(holders);
  // Every public build has creators; the build name only covers incomplete data.
  const name = $derived.by(() => {
    if (holder === undefined) return "";
    const creators = formatList((holder.creators ?? []).map((creator) => creator.name));
    return creators === "" ? buildName(holder) : creators;
  });
</script>

{#if holder !== undefined}
  <Layout pattern="cluster" gap="xs" align="center" wrap={false}>
    {#if linked}
      <Link
        href={buildHref(holder.id)}
        class="shrink-0"
        aria-label={buildName(holder)}
        title={buildName(holder)}
      >
        <BuildPreview build={holder} thumbnail="square" class="size-6 rounded-xs" />
      </Link>
    {/if}
    <Text as="span" size="sm" lines={1}>{name}</Text>
    {#if holders.length > 1}
      <Text as="span" size="sm" tone="muted">
        <span aria-hidden="true">+{holders.length - 1}</span>
        <VisuallyHidden>{m.recordOtherHolders({ count: holders.length - 1 })}</VisuallyHidden>
      </Text>
    {/if}
  </Layout>
{/if}
