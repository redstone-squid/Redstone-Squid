<script lang="ts">
  // web/patches/openschematic-renderer.patch declares these types and limits the camera keys to the
  // canvas, until Schem-at/openschematic-renderer#1 and #2 are fixed.
  import Box from "@lucide/svelte/icons/box";
  import Maximize from "@lucide/svelte/icons/maximize";
  import Minimize from "@lucide/svelte/icons/minimize";
  import type { ParsedWorld, SchematicViewer } from "@openschematic/renderer";
  import { onDestroy, onMount, tick } from "svelte";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import { cn } from "@/ui/cn";
  import Text from "@/ui/content/Text.svelte";
  import Image from "@/ui/data/Image.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Spinner from "@/ui/feedback/Spinner.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { SchematicView } from "./media";
  import { PREVIEW_FRAME } from "./preview-frame";
  import type SimulationControls from "./SimulationControls.svelte";

  /**
   * A schematic shown as its preview image until the visitor opens it in 3D. The renderer
   * and textures weigh several megabytes, so they download only then; without JavaScript the
   * preview stays. Visitors can then run the build and use its levers and buttons.
   * `viewUrl` is the schematic's `view_url`, whose bytes the API sends in reverse order.
   * `resourcePackUrl` supplies the textures, normally the API's `/v1/schematic-resource-pack`.
   * A missing pack fails like a missing schematic. `doorCycle` can be replayed, and `measure`
   * lets the visitor time the door.
   */
  type Props = {
    title: string;
    viewUrl: string;
    previewUrl: string | null;
    resourcePackUrl: string;
  } & Pick<SchematicView, "doorCycle" | "measure">;
  let { title, viewUrl, previewUrl, resourcePackUrl, doorCycle, measure }: Props = $props();

  const helpId = $props.id();
  let status = $state<"closed" | "loading" | "ready" | "failed">("closed");
  let hydrated = $state(false);
  let canvas = $state<HTMLCanvasElement>();
  let frame = $state<HTMLElement>();
  let fullscreenElement = $state<Element | null>(null);
  const fullscreen = $derived(frame !== undefined && fullscreenElement === frame);
  let fullscreenFailed = $state(false);
  let request: AbortController | undefined;
  let viewer: SchematicViewer | undefined;
  /** What the open view shows, for simulating it. */
  let shown = $state.raw<{
    viewer: SchematicViewer;
    world: ParsedWorld;
    schematic: Uint8Array;
    Controls: typeof SimulationControls;
  }>();
  let simulating = $state(false);
  onMount(() => (hydrated = true));
  onDestroy(close);

  function close(): void {
    request?.abort();
    shown = undefined;
    simulating = false;
    if (viewer === undefined) return;
    viewer.onDeviceError = null;
    viewer.dispose();
    viewer = undefined;
  }

  async function download(url: string, signal: AbortSignal): Promise<ArrayBuffer> {
    const response = await fetch(url, { signal });
    if (!response.ok) throw new Error(`${url} answered ${response.status}`);
    return response.arrayBuffer();
  }

  async function open(): Promise<void> {
    close();
    request = new AbortController();
    const { signal } = request;
    status = "loading";
    fullscreenFailed = false;
    try {
      const [{ SchematicViewer, parseSchematicInWorker }, { default: Controls }, reversed, pack] =
        await Promise.all([
          import("@openschematic/renderer"),
          import("./SimulationControls.svelte"),
          download(viewUrl, signal),
          download(resourcePackUrl, signal),
        ]);
      signal.throwIfAborted();
      const schematic = new Uint8Array(reversed).reverse();
      // Parsing takes the bytes it is given.
      const world = await parseSchematicInWorker(schematic.slice(), title);
      // The canvas renders with the loading state; it is gone if the viewer was destroyed.
      await tick();
      signal.throwIfAborted();
      if (canvas === undefined) return;
      const opened = new SchematicViewer(canvas, { captureTouch: true });
      viewer = opened;
      opened.onDeviceError = fail;
      opened.dynamicFps = true;
      opened.setGridVisible(false);
      opened.setEntityOutlines(false);
      opened.setBackground(backgroundOf(canvas.parentElement ?? canvas));
      await opened.loadResourcePack(pack);
      signal.throwIfAborted();
      opened.loadWorldModel(world);
      await opened.whenReady();
      signal.throwIfAborted();
      // Its own framing leaves a wide margin. Schem-at/openschematic-renderer#3 asks for a public zoom.
      opened.camera.distance *= 0.75;
      opened.invalidate();
      await opened.whenLoaded();
      signal.throwIfAborted();
      status = "ready";
      shown = { viewer: opened, world, schematic, Controls };
      await tick();
      // The button that opened the view is gone. Leave visitors who moved on where they are.
      if (!signal.aborted && document.activeElement === document.body) focusCanvas();
    } catch {
      if (!signal.aborted) fail();
    }
  }

  function focusCanvas(): void {
    canvas?.focus({ preventScroll: true });
  }

  async function toggleFullscreen(): Promise<void> {
    // The keys should work straight away, without a click on the view first.
    focusCanvas();
    fullscreenFailed = false;
    try {
      await (fullscreen ? document.exitFullscreen() : frame?.requestFullscreen());
    } catch {
      fullscreenFailed = true;
    }
  }

  /** The element's background, whatever color space its theme uses, as 0 to 1 RGBA. */
  function backgroundOf(element: Element): [number, number, number, number] {
    const context = new OffscreenCanvas(1, 1).getContext("2d");
    if (context === null) return [1, 1, 1, 1];
    context.fillStyle = getComputedStyle(element).backgroundColor;
    context.fillRect(0, 0, 1, 1);
    const [red = 255, green = 255, blue = 255] = context.getImageData(0, 0, 1, 1).data;
    return [red / 255, green / 255, blue / 255, 1];
  }

  function fail(): void {
    close();
    // The message and retry button are outside the frame.
    if (fullscreen) void document.exitFullscreen().catch(() => undefined);
    status = "failed";
  }
</script>

<svelte:document bind:fullscreenElement />

<Layout gap="sm">
  {#if status === "closed"}
    <Image
      src={previewUrl}
      alt={m.buildPreviewAlt({ title })}
      width={PREVIEW_FRAME.width}
      height={PREVIEW_FRAME.height}
      fallbackLabel={m.buildNoPreview()}
    />
  {:else}
    <!-- eslint-disable svelte/no-inline-styles -- the frame's ratio is a shared constant -->
    <div
      bind:this={frame}
      class={cn("relative overflow-hidden bg-surface-muted", !fullscreen && "rounded-md")}
      style:aspect-ratio="{PREVIEW_FRAME.width} / {PREVIEW_FRAME.height}"
    >
      <!-- eslint-enable svelte/no-inline-styles -->
      <!-- A canvas whose viewer was disposed cannot draw again, so a retry gets a new one. -->
      {#if status !== "failed"}
        <!-- It moves with W, A, S and D, which screen readers pass on only to an application. -->
        <!-- svelte-ignore a11y_no_interactive_element_to_noninteractive_role -->
        <canvas
          bind:this={canvas}
          class={cn(
            "absolute inset-0 size-full -outline-offset-2",
            !fullscreen && "rounded-md",
            status !== "ready" && "invisible",
          )}
          tabindex="0"
          role="application"
          aria-label={m.schematicViewerLabel({ title })}
          aria-describedby={helpId}
          data-own-keys
          onpointerdown={focusCanvas}
        ></canvas>
      {/if}
      <!-- Some phones only let videos fill the screen. -->
      {#if status === "ready" && document.fullscreenEnabled}
        <div class="absolute top-2 right-2">
          <IconButton
            label={fullscreen ? m.schematicViewerExitFullscreen() : m.schematicViewerFullscreen()}
            icon={fullscreen ? Minimize : Maximize}
            size="sm"
            onclick={toggleFullscreen}
          />
        </div>
      {/if}
      {#if shown && canvas}
        {@const { Controls, ...view } = shown}
        <div class="absolute start-2 bottom-2">
          <Controls {...view} {canvas} {doorCycle} {measure} bind:started={simulating} />
        </div>
      {/if}
      {#if status === "loading"}
        <div class="absolute inset-0 grid place-items-center">
          <Spinner size="md" label={m.schematicViewerLoading()} />
        </div>
      {/if}
    </div>
  {/if}
  {#if status === "failed"}
    <Notice tone="danger" role="alert" title={m.schematicViewerFailed()}>
      {#snippet actions()}
        <Button size="sm" variant="secondary" onclick={open}>{m.schematicViewerRetry()}</Button>
      {/snippet}
    </Notice>
  {:else if status === "ready"}
    {#if fullscreenFailed}
      <Notice tone="warning" role="status">{m.schematicViewerFullscreenFailed()}</Notice>
    {/if}
    <Text id={helpId} size="sm" tone="muted">
      {m.schematicViewerHelp()}
      {#if simulating}{m.simulationHelp()}{/if}
    </Text>
  {:else if status === "closed" && hydrated}
    <div>
      <Button variant="secondary" icon={Box} onclick={open}>{m.schematicViewerOpen()}</Button>
    </div>
  {/if}
</Layout>
