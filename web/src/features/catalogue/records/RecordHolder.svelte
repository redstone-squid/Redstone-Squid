<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import CreatorLinks from "@/features/catalogue/creators/CreatorLinks.svelte";
  import {
    buildHref,
    buildName,
    type BuildIdentity,
  } from "@/features/catalogue/builds/presentation";
  import { HOLDER_LIMIT } from "./presentation";
  import { linkPreview } from "@/features/catalogue/links";

  /**
   * A record's holders named by their creators, one per line, for places too narrow for build
   * titles. Each thumbnail links to its build; holders past `HOLDER_LIMIT` are counted.
   * `linked: false` drops the linked thumbnails, for holders that are only context, such as the
   * ones a new holder replaced, or whose preview the row already shows.
   */
  type Props = { holders: BuildIdentity[]; linked?: boolean };
  let { holders, linked = true }: Props = $props();
  const shown = $derived(holders.slice(0, HOLDER_LIMIT));
  const hidden = $derived(holders.length - shown.length);
</script>

{#if shown.length > 0}
  <Layout pattern="stack" gap="2xs">
    {#each shown as holder (holder.id)}
      <Layout pattern="cluster" gap="xs" align="center" wrap={false}>
        {#if linked}
          <Link
            href={buildHref(holder.id)}
            hoverCard={linkPreview.build(holder.id)}
            class="shrink-0"
            aria-label={buildName(holder)}
            title={buildName(holder)}
          >
            <BuildPreview build={holder} thumbnail="square" class="size-6 rounded-xs" />
          </Link>
        {/if}
        {#if holder.creators?.length}
          <CreatorLinks as="span" creators={holder.creators} />
        {:else}
          <Text as="span" size="sm" lines={1}>{buildName(holder)}</Text>
        {/if}
      </Layout>
    {/each}
    {#if hidden > 0}
      <Text as="span" size="sm" tone="muted">{m.recordMoreHolders({ count: hidden })}</Text>
    {/if}
  </Layout>
{/if}
