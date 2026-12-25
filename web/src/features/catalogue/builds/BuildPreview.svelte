<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Image from "@/ui/data/Image.svelte";
  import { hoverCard as card } from "@/ui/overlays/hover-card";
  import { buildName, type BuildIdentity } from "./presentation";
  import { previewUrl } from "./media";
  import { PREVIEW_FRAME } from "./preview-frame";

  /**
   * A build's preview image in the preview frame, or a placeholder when it has none or it fails
   * to load. A `thumbnail` is a small `square` or `wide` (preview-shaped) frame whose placeholder
   * shows only its icon. Inside a link, a thumbnail previews its larger image on hover, unless
   * `hoverCard` names another preview for its link.
   */
  type Props = {
    build: Pick<BuildIdentity, "catalogue_name" | "given_name" | "preview">;
    priority?: boolean;
    fullSize?: boolean;
    /** Link the thumbnail when the surrounding component does not already link it. */
    href?: string;
    thumbnail?: "square" | "wide";
    hoverCard?: string;
    class?: string;
  };
  let {
    build,
    priority = false,
    fullSize = false,
    href,
    thumbnail,
    hoverCard,
    class: className,
  }: Props = $props();
  const square = $derived(thumbnail === "square");
  const medium = $derived(previewUrl({ url: build.preview?.medium_url ?? "" }));
  const src = $derived(
    square
      ? previewUrl({ url: build.preview?.thumbnail_url ?? "" })
      : ((fullSize ? null : medium) ?? previewUrl(build.preview)),
  );
  const hint = $derived(
    hoverCard ??
      (thumbnail !== undefined && medium !== null && src !== null
        ? card("image", medium)
        : undefined),
  );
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
  {#if hint !== undefined}
    <span class="contents" data-hover-card={hint}>{@render frame()}</span>
  {:else}
    {@render frame()}
  {/if}
{/snippet}

{#if hint !== undefined && href !== undefined}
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
