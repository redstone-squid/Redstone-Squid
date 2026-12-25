<script lang="ts">
  import type { TagSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Image from "@/ui/data/Image.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { previewUrl } from "@/features/catalogue/builds/media";

  /**
   * What a pattern looks like: its reference pictures, closed beside open; otherwise the example
   * build's preview; otherwise an empty frame of the same size, so a grid of cards stays even.
   * The caller captions an example, since only it knows where the build's name fits.
   */
  type Props = {
    pattern: Pick<TagSummary, "name" | "illustration" | "example">;
    priority?: boolean;
  };
  let { pattern, priority = false }: Props = $props();

  const illustration = $derived(pattern.illustration ?? null);
  const example = $derived(pattern.example ?? null);
</script>

{#if illustration !== null}
  <Layout pattern="grid" gap="none" columns={2}>
    <Image
      src={previewUrl({ url: illustration.closed })}
      alt={m.tagsPictureClosed({ name: pattern.name })}
      width={400}
      height={400}
      aspect="square"
      {priority}
      fallbackLabel={m.tagsNoPicture()}
    />
    <Image
      src={previewUrl({ url: illustration.open })}
      alt={m.tagsPictureOpen({ name: pattern.name })}
      width={400}
      height={400}
      aspect="square"
      {priority}
      fallbackLabel={m.tagsNoPicture()}
    />
  </Layout>
{:else}
  <Image
    src={example === null ? null : previewUrl(example.preview)}
    alt={example === null ? "" : m.tagsExample({ build: example.name })}
    width={example?.preview.width ?? 800}
    height={example?.preview.height ?? 400}
    aspect="video"
    {priority}
    fallbackLabel={m.tagsNoPicture()}
  />
{/if}
