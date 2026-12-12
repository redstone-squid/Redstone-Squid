<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Image from "@/ui/data/Image.svelte";
  import { buildName, previewUrl, type BuildIdentity } from "./presentation";
  import { PREVIEW_FRAME } from "./preview-frame";

  /**
   * A build's preview image in the preview frame, or a placeholder when it has none or it fails
   * to load. A `thumbnail` is a small `square` or `wide` (preview-shaped) frame whose placeholder
   * shows only its icon.
   */
  type Props = {
    build: Pick<BuildIdentity, "catalogue_name" | "given_name" | "preview">;
    priority?: boolean;
    fullSize?: boolean;
    /** Link the thumbnail when the surrounding component does not already link it. */
    href?: string;
    thumbnail?: "square" | "wide";
    class?: string;
  };
  let {
    build,
    priority = false,
    fullSize = false,
    href,
    thumbnail,
    class: className,
  }: Props = $props();
  const square = $derived(thumbnail === "square");
  const medium = $derived(previewUrl({ url: build.preview?.medium_url ?? "" }));
  const src = $derived(
    square
      ? previewUrl({ url: build.preview?.thumbnail_url ?? "" })
      : ((fullSize ? null : medium) ?? previewUrl(build.preview)),
  );
  const hasHint = $derived(thumbnail !== undefined && medium !== null && src !== null);
</script>

{#snippet frame()}
  <Image
    {src}
    alt={m.buildPreviewAlt({ title: buildName(build) })}
    width={square ? 80 : PREVIEW_FRAME.width}
    height={square ? 80 : PREVIEW_FRAME.height}
    aspect={square ? "square" : "natural"}
    fit={square ? "cover" : "contain"}
    fallback={thumbnail === undefined ? "label" : "icon"}
    {priority}
    fallbackLabel={src === null ? m.buildNoPreview() : m.buildImageUnavailable()}
    class={className}
  />
{/snippet}

{#snippet preview()}
  {#if hasHint}
    <build-preview-hint class="contents" data-src={medium}>
      {@render frame()}
    </build-preview-hint>
  {:else}
    {@render frame()}
  {/if}
{/snippet}

{#if hasHint && href !== undefined}
  <Link
    {href}
    class="relative z-sticky block shrink-0"
    aria-label={m.buildPreviewAlt({ title: buildName(build) })}
  >
    {@render preview()}
  </Link>
{:else}
  {@render preview()}
{/if}
