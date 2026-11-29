<script lang="ts">
  import Download from "@lucide/svelte/icons/download";
  import Maximize from "@lucide/svelte/icons/maximize-2";
  import "photoswipe/style.css";
  import type PhotoSwipe from "photoswipe";
  import { mount } from "svelte";
  import Button from "@/ui/actions/Button.svelte";
  import { cn } from "@/ui/cn";
  import Image from "./Image.svelte";

  type Item = {
    kind: "image" | "video" | "embed";
    src: string;
    thumb: string;
    width: number;
    height: number;
    alt: string;
    caption?: string;
  };

  /**
   * A main viewer over a strip of thumbnails. Images open in a full-screen lightbox that
   * zooms, pans, swipes, pages with arrow keys, and downloads the current image. Videos play in
   * native controls and embeds, such as a schematic viewer, load in a frame titled by `alt`;
   * the lightbox skips both.
   *
   * Without JavaScript the first item shows and each thumbnail and the full-size button link to
   * the file. Item sizes may be estimates: the lightbox corrects an image's shape once it loads.
   */
  type Props = {
    items: Item[];
    labels: {
      previous: string;
      next: string;
      close: string;
      zoom: string;
      download: string;
      openItem: string;
      fallback: string;
      position: (current: number, total: number) => string;
    };
    class?: string;
  };
  let { items, labels, class: className }: Props = $props();

  let index = $state(0);
  const current = $derived(items[index] ?? items[0]);
  const images = $derived(items.filter((item) => item.kind === "image"));

  // PhotoSwipe loads on first open, so pages that never open the lightbox don't download it.
  async function openLightbox(item: Item) {
    const { default: Lightbox } = await import("photoswipe");
    const pswp = new Lightbox({
      dataSource: images.map(({ src, thumb, width, height, alt }) => ({
        src,
        msrc: thumb,
        width,
        height,
        alt,
      })),
      index: Math.max(images.indexOf(item), 0),
      showHideAnimationType: matchMedia("(prefers-reduced-motion: reduce)").matches
        ? "none"
        : "fade",
      counter: false,
      closeTitle: labels.close,
      zoomTitle: labels.zoom,
      arrowPrevTitle: labels.previous,
      arrowNextTitle: labels.next,
      errorMsg: labels.fallback,
    });
    pswp.on("uiRegister", () => registerControls(pswp));
    pswp.on("loadComplete", ({ content, slide, isError }) => {
      // Correct estimated sizes, which would otherwise stretch the image.
      const element = content.element;
      if (isError === true || !(element instanceof HTMLImageElement)) return;
      const { naturalWidth: width, naturalHeight: height } = element;
      if (width === 0 || (width === content.width && height === content.height)) return;
      Object.assign(content.data, { width, height });
      content.width = width;
      content.height = height;
      Object.assign(slide, { width, height });
      slide.resize();
    });
    pswp.on("change", () => {
      pswp.element?.setAttribute(
        "aria-label",
        labels.position(pswp.currIndex + 1, pswp.getNumItems()),
      );
      // Keep the page's viewer on the image the visitor ends on.
      const shown = images[pswp.currIndex];
      if (shown !== undefined) index = items.indexOf(shown);
    });
    pswp.init();
  }

  function registerControls(pswp: PhotoSwipe) {
    pswp.ui?.registerElement({
      name: "position",
      className: "pswp__counter",
      order: 5,
      onInit: (element) => {
        pswp.on("change", () => {
          element.textContent = labels.position(pswp.currIndex + 1, pswp.getNumItems());
        });
      },
    });
    // A cross-origin file ignores `download`, so it opens in a new tab instead of replacing the page.
    pswp.ui?.registerElement({
      name: "download",
      tagName: "a",
      className: "pswp__button pswp__button--download",
      ariaLabel: labels.download,
      title: labels.download,
      order: 8,
      isButton: true,
      onInit: (element) => {
        element.setAttribute("download", "");
        element.setAttribute("target", "_blank");
        element.setAttribute("rel", "noopener");
        mount(Download, { target: element, props: { class: "pswp__icn", "aria-hidden": "true" } });
        pswp.on("change", () => {
          element.setAttribute("href", pswp.currSlide?.data.src ?? "");
        });
      },
    });
  }
</script>

{#snippet media(item: Item, eager: boolean)}
  {#if item.kind === "image"}
    <Image
      src={item.src}
      alt={item.alt}
      width={item.width}
      height={item.height}
      aspect="video"
      fit="contain"
      priority={eager}
      fallbackLabel={labels.fallback}
      class="rounded-md"
    />
  {:else if item.kind === "video"}
    <!-- Build showcases have no speech to caption. -->
    <!-- svelte-ignore a11y_media_has_caption -->
    <video
      src={item.src}
      poster={item.thumb}
      width={item.width}
      height={item.height}
      controls
      preload="metadata"
      aria-label={item.alt}
      class="aspect-video w-full rounded-md bg-surface-muted object-contain"
    ></video>
  {:else}
    <iframe
      src={item.src}
      title={item.alt}
      loading="lazy"
      referrerpolicy="no-referrer"
      class="aspect-video w-full rounded-md border border-line bg-surface-muted"
    ></iframe>
  {/if}
{/snippet}

{#if current !== undefined}
  <div class={cn("grid min-w-0 gap-3", className)}>
    <figure class="relative grid gap-2">
      {@render media(current, true)}
      {#if items.some((item) => item.caption !== undefined)}
        <!-- Every caption shares one cell, so it is as tall as the longest and switching items
             never moves the thumbnails. Only the current one is visible. -->
        <figcaption class="grid text-sm text-fg-muted">
          {#each items as item, position (position)}
            <span class={cn("col-start-1 row-start-1", position !== index && "invisible")}
              >{item.caption ?? ""}</span
            >
          {/each}
        </figcaption>
      {/if}
      {#if current.kind === "image"}
        <div class="absolute top-2 right-2">
          <Button
            href={current.src}
            label={labels.openItem}
            icon={Maximize}
            iconOnly
            variant="secondary"
            size="sm"
            onclick={(event: MouseEvent) => {
              if (event.metaKey || event.ctrlKey || event.shiftKey) return;
              event.preventDefault();
              void openLightbox(current);
            }}
          />
        </div>
      {/if}
    </figure>
    {#if items.length > 1}
      <ul class="flex gap-2 overflow-x-auto pb-1">
        {#each items as item, itemIndex (item.src)}
          <li class="shrink-0">
            <a
              href={item.src}
              aria-current={itemIndex === index ? "true" : undefined}
              class={cn(
                "block w-24 overflow-hidden rounded-sm border-2 no-underline",
                itemIndex === index
                  ? "border-accent"
                  : "border-transparent hover:border-line-strong",
              )}
              onclick={(event) => {
                if (event.metaKey || event.ctrlKey || event.shiftKey) return;
                event.preventDefault();
                index = itemIndex;
              }}
            >
              <Image
                src={item.thumb}
                alt={item.alt}
                width={item.width}
                height={item.height}
                aspect="video"
                fallbackLabel=""
              />
            </a>
          </li>
        {/each}
      </ul>
    {/if}
  </div>
{/if}

<style>
  /* A single tap can advance the image even when a swipe is difficult. */
  :global(.pswp--touch .pswp__button--arrow) {
    visibility: visible;
  }
  /* Lucide icons are stroked where PhotoSwipe's are filled, so the shadow replaces its outline. */
  :global(.pswp__button--download .pswp__icn) {
    top: 18px;
    left: 13px;
    width: 24px;
    height: 24px;
    fill: none;
    filter: drop-shadow(0 0 1px var(--pswp-icon-stroke-color));
  }
</style>
