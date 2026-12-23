<script lang="ts" generics="T">
  import Pause from "@lucide/svelte/icons/pause";
  import Play from "@lucide/svelte/icons/play";
  import { onMount, type Snippet } from "svelte";
  import { MediaQuery } from "svelte/reactivity";
  import Button from "@/ui/actions/Button.svelte";
  import Heading from "@/ui/content/Heading.svelte";

  /**
   * Rows of items that drift sideways, back and forth, to show off a collection. Each row is
   * a list that scrolls natively, so without JavaScript or with reduced motion it simply
   * stands still. A row stops while it is hovered, focused or touched, and `labels.pause`
   * names a button that stops every row.
   */
  type Props = {
    rows: { title: string; items: T[] }[];
    /** Rows' heading level, below the heading the marquee sits under. */
    headingLevel?: 2 | 3 | 4;
    key: (item: T) => string | number;
    item: Snippet<[T]>;
    labels: { pause: string; play: string };
  };
  let { rows, headingLevel = 3, key, item, labels }: Props = $props();

  /** Pixels per second; slow enough to read a card as it passes. */
  const SPEED = 24;
  /** How long a row waits after a touch before it moves again. */
  const TOUCH_REST_MS = 3000;

  const id = $props.id();
  const reducedMotion = new MediaQuery("prefers-reduced-motion: reduce");
  let hydrated = $state(false);
  let paused = $state(false);
  onMount(() => (hydrated = true));

  /** Move a row while it is on screen. Pausing or reduced motion detaches it. */
  function drift(track: HTMLElement) {
    if (paused || reducedMotion.current) return;
    // scrollLeft may round to whole pixels, so the row keeps its own fractional position.
    let position = track.scrollLeft;
    let direction = 1;
    let held = false;
    let last: number | undefined;
    let frame = 0;
    let rest: ReturnType<typeof setTimeout> | undefined;

    const release = () => {
      held = track.matches(":hover, :focus-within");
      position = track.scrollLeft;
    };
    const hold = () => {
      clearTimeout(rest);
      held = true;
    };
    const touched = (event: PointerEvent) => {
      if (event.pointerType !== "mouse") rest = setTimeout(release, TOUCH_REST_MS);
    };
    const step = (time: number) => {
      frame = requestAnimationFrame(step);
      const elapsed = last === undefined ? 0 : time - last;
      last = time;
      if (held) return;
      const end = track.scrollWidth - track.clientWidth;
      if (end <= 0) return;
      position += (direction * SPEED * elapsed) / 1000;
      if (position >= end) [position, direction] = [end, -1];
      if (position <= 0) [position, direction] = [0, 1];
      track.scrollLeft = position;
    };
    const observer = new IntersectionObserver(([entry]) => {
      cancelAnimationFrame(frame);
      last = undefined;
      if (entry?.isIntersecting === true) frame = requestAnimationFrame(step);
    });
    observer.observe(track);
    const listeners = [
      ["pointerenter", hold],
      ["focusin", hold],
      ["pointerdown", hold],
      ["pointerleave", release],
      ["focusout", release],
      ["pointerup", touched],
      ["pointercancel", touched],
    ] as const;
    for (const [type, listener] of listeners)
      track.addEventListener(type, listener as EventListener);
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(rest);
      observer.disconnect();
      for (const [type, listener] of listeners)
        track.removeEventListener(type, listener as EventListener);
    };
  }
</script>

<div class="grid min-w-0 gap-5">
  {#if hydrated && !reducedMotion.current}
    <div class="flex justify-end">
      <Button
        size="sm"
        variant="quiet"
        icon={paused ? Play : Pause}
        onclick={() => (paused = !paused)}>{paused ? labels.play : labels.pause}</Button
      >
    </div>
  {/if}
  {#each rows as row, index (row.title)}
    <div class="grid min-w-0 gap-2">
      <Heading level={headingLevel} size="sm" id="{id}-{index}">{row.title}</Heading>
      <ul
        data-marquee-track
        aria-labelledby="{id}-{index}"
        class="flex min-w-0 gap-3 overflow-x-auto overscroll-x-contain pb-2"
        {@attach drift}
      >
        {#each row.items as entry (key(entry))}
          <li class="flex w-56 shrink-0">{@render item(entry)}</li>
        {/each}
      </ul>
    </div>
  {/each}
</div>

<style>
  /* Fade the edges so a row reads as continuing past them. A mask reads only alpha, so any
     opaque color works. */
  [data-marquee-track] {
    scrollbar-width: thin;
    mask-image: linear-gradient(
      to right,
      transparent,
      var(--color-fg) 1.5rem,
      var(--color-fg) calc(100% - 1.5rem),
      transparent
    );
  }

  [data-marquee-track] > li > :global(*) {
    flex: 1;
  }
</style>
