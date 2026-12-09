<script lang="ts">
  import Library from "@lucide/svelte/icons/library";
  import type { PublicBuildPreview } from "@/generated/types.gen";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Image from "@/ui/data/Image.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { previewUrl } from "./presentation";

  /**
   * A collection, or the visitor's favourites, as a card: up to four build thumbnails, the
   * title, and `facts` such as its size, visibility and last update, one per line.
   */
  type Props = {
    title: string;
    href: string;
    previews: PublicBuildPreview[];
    facts: string[];
  };
  let { title, href, previews, facts }: Props = $props();
</script>

<Card as="li" {href} {title} headingLevel={2}>
  {#snippet media()}
    <Layout pattern="grid" gap="2xs" class="grid-cols-2">
      {#each { length: 4 }, index (index)}
        <Image
          src={previewUrl({ url: previews[index]?.thumbnail_url ?? previews[index]?.url ?? "" })}
          alt=""
          width={160}
          height={160}
          aspect="square"
          fallback="icon"
          fallbackIcon={Library}
          fallbackLabel=""
        />
      {/each}
    </Layout>
  {/snippet}
  {#each facts as fact (fact)}<Text size="sm" tone="muted">{fact}</Text>{/each}
</Card>
