<script lang="ts">
  import * as m from "@/locales/messages-workspace.gen";
  import Image from "@/ui/data/Image.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";

  /** A picture or video from a post, whole. `mime` is null for a file that has no preview. */
  type Props = { src: string; name: string; mime: string | null };
  let { src, name, mime }: Props = $props();
  let failed = $state("");
</script>

{#if mime === null}
  <Notice tone="warning">{m.filesNoPreview()}</Notice>
{:else if mime.startsWith("video/")}
  {#key src}
    <!-- Error events don't bubble, and one can fire before hydration. -->
    <video
      {src}
      controls
      playsinline
      preload="metadata"
      class="max-h-120 w-full rounded-sm bg-surface-muted"
      aria-label={name}
      {@attach (video: HTMLVideoElement) => {
        const fail = () => (failed = src);
        if (video.error !== null) fail();
        video.addEventListener("error", fail);
        return () => video.removeEventListener("error", fail);
      }}><track kind="captions" /></video
    >
  {/key}
  {#if failed === src}<Notice tone="warning">{m.issueUnavailable()}</Notice>{/if}
{:else}
  <a href={src} target="_blank" rel="noopener noreferrer" aria-label={m.issueOpen()}>
    {#key src}<Image
        {src}
        alt={name}
        width={960}
        height={640}
        fit="contain"
        fallbackLabel={m.issueUnavailable()}
      />{/key}
  </a>
{/if}
