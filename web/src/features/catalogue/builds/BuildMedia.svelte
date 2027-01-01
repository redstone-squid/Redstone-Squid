<script lang="ts">
  import Box from "@lucide/svelte/icons/box";
  import type { BuildDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Image from "@/ui/data/Image.svelte";
  import Gallery from "@/ui/data/Gallery.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import SchematicViewer from "./SchematicViewer.svelte";
  import { galleryItem, previewUrl, type SchematicView } from "./media";
  import { PREVIEW_FRAME } from "./preview-frame";

  /**
   * A build's media: a gallery of its images and playable videos, led by `schematic` in 3D
   * when it has one, or just its image when it has nothing else. The page hydrates this on its
   * own so the gallery's viewer and lightbox work.
   */
  type Props = {
    build: Pick<BuildDetail, "media" | "catalogue_name" | "given_name" | "preview">;
    schematic?: SchematicView;
    /** Which size of the door the media show. */
    caption?: string | null;
  };
  let { build, schematic, caption = null }: Props = $props();
  const title = $derived(build.given_name ?? build.catalogue_name.formal.first_line);
  const preview = $derived(previewUrl(build.preview));
  const gallery = $derived([
    ...(schematic
      ? [
          {
            kind: "custom" as const,
            content: viewer,
            icon: Box,
            src: preview ?? schematic.url,
            thumb: preview,
            ...PREVIEW_FRAME,
            alt: m.schematicViewerLabel({ title }),
          },
        ]
      : []),
    ...build.media.flatMap((media) => {
      const item = galleryItem(media);
      // The viewer already opens on the preview, usually the schematic's own render.
      if (item === null || (schematic && item.src === preview)) return [];
      const alt = media.kind === "video" ? m.buildVideo() : m.buildPreviewAlt({ title });
      return [{ ...item, alt: media.alt ?? alt }];
    }),
  ]);
</script>

{#snippet viewer()}
  {#if schematic}
    <SchematicViewer
      {title}
      viewUrl={schematic.url}
      previewUrl={preview}
      resourcePackUrl={schematic.resourcePackUrl}
      doorCycle={schematic.doorCycle}
      measure={schematic.measure}
    />
  {/if}
{/snippet}

<Layout pattern="stack" gap="xs">
  {#if gallery.length === 1 && gallery[0]?.kind === "image"}
    <Image
      src={gallery[0].src}
      alt={gallery[0].alt}
      width={gallery[0].width}
      height={gallery[0].height}
      aspect="video"
      fit="contain"
      priority
      fallbackLabel={m.buildImageUnavailable()}
      class="rounded-md border border-line"
    />
  {:else if gallery.length > 0}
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
  {:else}
    <BuildPreview {build} fullSize priority class="rounded-md border border-line" />
  {/if}
  {#if caption !== null}<Text size="sm" tone="muted">{caption}</Text>{/if}
</Layout>
