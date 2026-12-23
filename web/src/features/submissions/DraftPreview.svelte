<script lang="ts">
  import { untrack, type Snippet } from "svelte";
  import * as m from "@/locales/messages.gen";
  import { draftPreviewRoute } from "@/navigation/builds";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Spinner from "@/ui/feedback/Spinner.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { swapRegion } from "@/ui/lib/page-swap";

  /**
   * The build page a draft's saved answers make. `children` is the server-rendered
   * `data-swap="preview"` region, fetched again while `shown` for each saved `revision` and
   * each change of `files`. A failed refresh keeps the last page and says it is out of date.
   */
  type Props = {
    draftId: string;
    /** False until the draft exists on the server, which has nothing to preview before. */
    saved: boolean;
    shown: boolean;
    /** The saved revision, or null while answers are unsent. */
    revision: number | null;
    /** Counts changes to the draft's files, which don't change its revision. */
    files: number;
    children?: Snippet;
  };
  let { draftId, saved, shown, revision, files, children }: Props = $props();

  let status = $state<"empty" | "loading" | "ready" | "failed">("empty");
  /** The last refresh failed, so the region still shows earlier answers. */
  let stale = $state(false);
  let retries = $state(0);
  let loadedKey = "";
  let request: AbortController | undefined;
  $effect(() => {
    if (!saved || !shown || revision === null) return;
    const key = `${revision}:${files}:${retries}`;
    if (key === loadedKey) return;
    loadedKey = key;
    request?.abort();
    const { signal } = (request = new AbortController());
    untrack(() => {
      if (status !== "ready") status = "loading";
    });
    void swapRegion(draftPreviewRoute({ id: draftId }).href(), "preview", signal).then((region) => {
      if (signal.aborted) return;
      stale = region === null && status === "ready";
      if (region !== null) status = "ready";
      else if (status !== "ready") status = "failed";
    });
  });
</script>

{#if !saved}
  <Text tone="muted">{m.draftPreviewUnsaved()}</Text>
{:else if status === "loading"}
  <Layout pattern="cluster" gap="xs">
    <Spinner />
    <Text tone="muted">{m.draftPreviewLoading()}</Text>
  </Layout>
{:else if status === "failed" || stale}
  <Notice tone="warning" role="status">
    {stale ? m.draftPreviewStale() : m.draftPreviewFailed()}
    {#snippet actions()}
      <Button size="sm" onclick={() => (retries += 1)}>{m.draftSaveRetry()}</Button>
    {/snippet}
  </Notice>
{/if}
<Card as="div" padding="lg">{@render children?.()}</Card>
