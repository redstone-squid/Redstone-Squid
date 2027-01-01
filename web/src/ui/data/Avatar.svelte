<script module lang="ts">
  // eslint-disable-next-line no-restricted-globals -- Segment user names into graphemes for display.
  const graphemes = new Intl.Segmenter();
</script>

<script lang="ts">
  import { cn } from "@/ui/cn";
  import { hideWhenBroken } from "./hide-when-broken";

  /**
   * A person's picture, falling back to their initials when there is none or it fails to
   * load. Decorative by default because the name is usually shown beside it; pass `alt` when
   * the avatar stands alone.
   */
  type Props = {
    src?: string | null;
    name: string;
    alt?: string;
    priority?: boolean;
    size?: "sm" | "md" | "lg";
    class?: string;
  };
  let {
    src = null,
    name,
    alt = "",
    size = "md",
    priority = false,
    class: className,
  }: Props = $props();
  const sizes = { sm: "size-6 text-xs", md: "size-10 text-sm", lg: "size-20 text-2xl" };
  const pixels = { sm: 24, md: 40, lg: 80 };
  const initials = $derived(
    name
      .trim()
      .split(/\s+/)
      .slice(0, 2)
      .map((word) => graphemes.segment(word).containing(0)?.segment.toUpperCase() ?? ""),
  );
</script>

<span
  class={cn(
    "group relative inline-grid shrink-0 place-items-center overflow-hidden rounded-full bg-accent-soft font-semibold text-accent",
    sizes[size],
    className,
  )}
  role={alt === "" ? undefined : "img"}
  aria-label={alt === "" ? undefined : alt}
>
  <!-- Center each flex line independently and show only the first line. -->
  <span
    aria-hidden="true"
    class="absolute inset-x-0 flex h-lh flex-wrap content-start justify-center overflow-hidden"
  >
    {#each initials as initial, index (index)}
      <span class="shrink-0 whitespace-nowrap">{initial}</span>
    {/each}
  </span>
  {#if src !== null}
    <img
      {src}
      alt=""
      width={pixels[size]}
      height={pixels[size]}
      loading={priority ? "eager" : "lazy"}
      decoding={priority ? "sync" : "async"}
      referrerpolicy="no-referrer"
      data-fallback
      {@attach hideWhenBroken}
      class="absolute inset-0 size-full object-cover"
    />
  {/if}
</span>
