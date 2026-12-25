<script lang="ts">
  import Library from "@lucide/svelte/icons/library";
  import type { PublicBuildPreview } from "@/generated/types.gen";
  import { cn } from "@/ui/cn";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Image from "@/ui/data/Image.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { previewUrl } from "@/features/catalogue/builds/media";

  /**
   * A collection, or the visitor's favourites, as a card: a mosaic of up to four build
   * thumbnails, the title, and `facts` such as its size, visibility and last update, one per
   * line. The mosaic fills the same wide frame whatever the count, so cards in a row line up.
   */
  type Props = {
    title: string;
    href: string;
    previews: PublicBuildPreview[];
    facts: string[];
  };
  let { title, href, previews, facts }: Props = $props();

  const sources = $derived(
    previews
      .flatMap((preview) => previewUrl({ url: preview.thumbnail_url ?? preview.url }) ?? [])
      .slice(0, 4),
  );
  // One tile fills the frame; three put the first in a tall column beside the other two.
  const tile = (index: number) =>
    sources.length <= 1 ? "col-span-2" : sources.length === 3 && index === 0 ? "row-span-2" : "";
</script>

<Card as="li" {href} {title} headingLevel={2}>
  {#snippet media()}
    <Layout
      pattern="grid"
      gap="2xs"
      columns={2}
      class={cn("aspect-video bg-surface", sources.length >= 3 && "grid-rows-2")}
    >
      {#each sources.length > 0 ? sources : [null] as src, index (index)}
        <Image
          {src}
          alt=""
          width={320}
          height={180}
          fallback="icon"
          fallbackIcon={Library}
          fallbackLabel=""
          class={cn("size-full", tile(index))}
        />
      {/each}
    </Layout>
  {/snippet}
  {#each facts as fact (fact)}<Text size="sm" tone="muted">{fact}</Text>{/each}
</Card>
