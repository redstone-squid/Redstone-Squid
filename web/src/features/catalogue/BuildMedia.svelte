<script lang="ts">
  import type { BuildDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Image from "@/ui/data/Image.svelte";
  import Gallery from "@/ui/data/Gallery.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import { previewUrl } from "./presentation";

  /**
   * A build's images: a gallery when it has several, otherwise its preview. The build page
   * hydrates this on its own so the gallery's viewer and lightbox work.
   */
  type Props = {
    build: Pick<BuildDetail, "media" | "catalogue_name" | "author_name" | "preview">;
  };
  let { build }: Props = $props();
  const gallery = $derived(
    build.media.flatMap((media) => {
      const src = media.kind === "video" ? null : previewUrl(media);
      if (src === null) return [];
      return [
        {
          kind: "image" as const,
          src,
          thumb: previewUrl({ url: media.thumbnail_url ?? media.url }) ?? src,
          width: media.width ?? 1600,
          height: media.height ?? 1000,
          alt: media.alt ?? m.buildPreviewAlt({ title: build.catalogue_name.formal.first_line }),
        },
      ];
    }),
  );
</script>

{#if gallery.length > 1}
  <Gallery
    items={gallery}
    labels={{
      previous: m.commonPrevious(),
      next: m.commonNext(),
      close: m.catalogueGalleryClose(),
      zoom: m.catalogueGalleryZoom(),
      download: m.catalogueGalleryDownload(),
      openItem: m.catalogueGalleryOpen(),
      fallback: m.buildImageUnavailable(),
      position: (current, total) => m.catalogueGalleryPosition({ current, total }),
    }}
  />
{:else if gallery[0]}
  <Image
    src={gallery[0].src}
    alt={gallery[0].alt}
    width={gallery[0].width}
    height={gallery[0].height}
    priority
    fallbackLabel={m.buildImageUnavailable()}
    class="rounded-md border border-line"
  />
{:else}
  <BuildPreview {build} fullSize priority class="rounded-md border border-line" />
{/if}
