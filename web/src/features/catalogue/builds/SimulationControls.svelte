<script lang="ts">
  import Pause from "@lucide/svelte/icons/pause";
  import Play from "@lucide/svelte/icons/play";
  import RotateCcw from "@lucide/svelte/icons/rotate-ccw";
  import StepForward from "@lucide/svelte/icons/step-forward";
  import Zap from "@lucide/svelte/icons/zap";
  import type { ParsedWorld, SchematicViewer } from "@openschematic/renderer";
  import { onDestroy, tick } from "svelte";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import {
    Simulation,
    UnsupportedBuildError,
    type Position,
    type SimulationFrame,
    type SimulationInput,
  } from "./simulation";

  /**
   * Runs the build shown in `viewer`: visitors use its levers and buttons in the view or from
   * these controls. The engine weighs about 2 MB, so it downloads when a visitor asks for it.
   */
  type Props = {
    viewer: SchematicViewer;
    canvas: HTMLCanvasElement;
    world: ParsedWorld;
    schematic: Uint8Array;
    /** Whether the simulation has started. */
    started?: boolean;
  };
  let { viewer, canvas, world, schematic, started = $bindable(false) }: Props = $props();

  const TICK_MS = 50;
  /** Pointer travel, in pixels, beyond which a click was a drag of the camera. */
  const DRAG_PX = 5;

  let status = $state<"idle" | "loading" | "ready" | "stopped" | "unsupported" | "failed">("idle");
  let playing = $state(false);
  let inputs = $state.raw<SimulationInput[]>([]);
  let selected = $state("0");
  let playButton = $state<HTMLElement>();
  let simulation: Simulation | undefined;
  /** Identifies the current playback, so that an earlier one ends. */
  let playback = 0;

  const input = $derived(inputs[Number(selected)]);
  const useLabel = $derived(
    input?.kind === "lever" ? m.simulationFlipLever() : m.simulationPressButton(),
  );
  const options = $derived.by(() => {
    const counts = { lever: 0, button: 0 };
    return inputs.map(({ kind }, index) => {
      const number = ++counts[kind];
      return {
        value: String(index),
        label: kind === "lever" ? m.simulationLever({ number }) : m.simulationButton({ number }),
      };
    });
  });

  onDestroy(close);

  function close(): void {
    pause();
    simulation?.close();
    simulation = undefined;
  }

  function fail(): void {
    close();
    started = false;
    status = "failed";
  }

  async function start(): Promise<void> {
    status = "loading";
    simulation = new Simulation(fail);
    try {
      const loaded = await simulation.load(schematic);
      inputs = loaded.inputs;
      if (loaded.items.length > 0) {
        // The renderer prepares item models only while it builds the scene.
        viewer.itemIds = loaded.items;
        viewer.loadWorldModel(world, false);
        await viewer.whenReady();
      }
      // The simulation draws these itself.
      const replaced = world.entities.filter(({ type }) => /[:_](?:item|minecart)$/.test(type));
      loaded.diff.removedEntityIds.push(...replaced.map(({ id }) => id));
      await draw(loaded);
    } catch (error) {
      fail();
      if (error instanceof UnsupportedBuildError) status = "unsupported";
      return;
    }
    started = true;
    void play();
    await tick();
    // The button that started it is gone.
    if (document.activeElement === document.body) playButton?.querySelector("button")?.focus();
  }

  async function draw({ diff, stopped }: SimulationFrame): Promise<void> {
    const animate = playing && !matchMedia("(prefers-reduced-motion: reduce)").matches;
    status = stopped ? "stopped" : "ready";
    if (stopped) pause();
    await viewer.applySimulationDiff(diff, {
      timing: { animate, interval: TICK_MS, startedAtMs: performance.now() },
    });
  }

  async function play(): Promise<void> {
    if (simulation === undefined) return;
    const current = ++playback;
    playing = true;
    viewer.simRunning = true;
    let due = performance.now();
    while (playback === current) {
      await draw(await simulation.step());
      // A slow device runs behind the clock; it should not rush to catch up afterwards.
      due = Math.max(due + TICK_MS, performance.now());
      await new Promise((resolve) => setTimeout(resolve, due - performance.now()));
    }
  }

  function pause(): void {
    playback += 1;
    playing = false;
    viewer.simRunning = false;
  }

  async function step(): Promise<void> {
    pause();
    if (simulation) await draw(await simulation.step());
  }

  async function reset(): Promise<void> {
    pause();
    if (simulation) await draw(await simulation.reset());
  }

  async function use(position: Position): Promise<void> {
    if (simulation && status === "ready") await draw(await simulation.use(position));
  }

  function outline(position: Position | undefined): void {
    viewer.showCursorForPick(position ? { type: "block", position, normal: [0, 1, 0] } : null);
  }

  /** The lever or button under the pointer. */
  function inputAt(event: MouseEvent): SimulationInput | undefined {
    const block = viewer.pick(event.clientX, event.clientY)?.block;
    if (block === undefined) return undefined;
    return inputs.find(
      ({ position: [x, y, z] }) => x === block.x && y === block.y && z === block.z,
    );
  }

  // The canvas belongs to the viewer, which moves the camera with the same pointer.
  $effect(() => {
    if (!started) return;
    const listeners = new AbortController();
    const { signal } = listeners;
    let pressed = { x: 0, y: 0 };
    canvas.addEventListener(
      "pointerdown",
      ({ clientX, clientY }) => (pressed = { x: clientX, y: clientY }),
      { signal },
    );
    canvas.addEventListener(
      "pointermove",
      (event) => {
        if (event.buttons === 0) canvas.style.cursor = inputAt(event) ? "pointer" : "";
      },
      { signal },
    );
    canvas.addEventListener(
      "click",
      (event) => {
        const distance = Math.hypot(event.clientX - pressed.x, event.clientY - pressed.y);
        const target = distance > DRAG_PX ? undefined : inputAt(event);
        if (target) void use(target.position);
      },
      { signal },
    );
    return () => {
      listeners.abort();
      canvas.style.cursor = "";
    };
  });
</script>

{#if started}
  <Layout gap="xs">
    {#if status === "stopped"}
      <Notice tone="warning" role="status">{m.simulationStopped()}</Notice>
    {/if}
    <div role="group" aria-label={m.simulationControls()}>
      <Layout pattern="cluster" gap="xs" align="center" wrap>
        <span bind:this={playButton} class="contents">
          <IconButton
            label={playing ? m.simulationPause() : m.simulationPlay()}
            icon={playing ? Pause : Play}
            size="sm"
            disabled={status === "stopped"}
            onclick={() => (playing ? pause() : void play())}
          />
        </span>
        <IconButton
          label={m.simulationStep()}
          icon={StepForward}
          size="sm"
          disabled={status === "stopped"}
          onclick={step}
        />
        <IconButton label={m.simulationReset()} icon={RotateCcw} size="sm" onclick={reset} />
        {#if inputs.length > 1}
          <SelectField
            label={m.simulationInput()}
            labelVisibility="hidden"
            {options}
            bind:value={selected}
            onfocus={() => outline(input?.position)}
            onchange={() => outline(input?.position)}
            onblur={() => outline(undefined)}
          />
        {/if}
        {#if input}
          <Button size="sm" disabled={status === "stopped"} onclick={() => use(input.position)}>
            {useLabel}
          </Button>
        {/if}
      </Layout>
    </div>
  </Layout>
{:else if status === "unsupported"}
  <Notice role="status">{m.simulationUnsupported()}</Notice>
{:else}
  <Layout gap="xs">
    {#if status === "failed"}
      <Notice tone="danger" role="alert">{m.simulationFailed()}</Notice>
    {/if}
    <div>
      <Button
        size="sm"
        icon={Zap}
        pending={status === "loading"}
        pendingLabel={m.simulationLoading()}
        onclick={start}
      >
        {m.simulationStart()}
      </Button>
    </div>
  </Layout>
{/if}
