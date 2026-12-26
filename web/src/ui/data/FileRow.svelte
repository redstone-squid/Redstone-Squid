<script lang="ts">
  import Download from "@lucide/svelte/icons/download";
  import ExternalLink from "@lucide/svelte/icons/external-link";
  import FileBox from "@lucide/svelte/icons/file-box";
  import Video from "@lucide/svelte/icons/video";
  import type { ComponentProps } from "svelte";
  import ListItem from "./ListItem.svelte";

  /**
   * One file in a `List`: its name, and `meta` such as its size, license or site. The icon at
   * the end tells a file that downloads from a video that opens elsewhere.
   */
  type Props = {
    name: string;
    href: string;
    kind?: "download" | "video";
    meta?: ComponentProps<typeof ListItem>["meta"];
  };
  let { name, href, kind = "download", meta }: Props = $props();
  const icons = {
    download: { start: FileBox, end: Download },
    video: { start: Video, end: ExternalLink },
  };
  const { start: Start, end: End } = $derived(icons[kind]);
</script>

<ListItem title={name} {href} {meta} density="compact">
  {#snippet leading()}<Start class="mt-0.5 size-5 text-fg-muted" aria-hidden="true" />{/snippet}
  {#snippet trailing()}<End class="mt-1 size-4 text-fg-muted" aria-hidden="true" />{/snippet}
</ListItem>
