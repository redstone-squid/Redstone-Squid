<script lang="ts">
  import { onMount, tick } from "svelte";
  import * as m from "@/locales/messages.gen";
  import ErrorState from "@/ui/feedback/ErrorState.svelte";
  import Skeleton from "@/ui/feedback/Skeleton.svelte";
  import { swapRegion } from "@/ui/lib/page-swap";
  import Section from "@/ui/patterns/Section.svelte";

  /**
   * Holds the place of a submission's records while `url` works them out, which can take
   * seconds. The server-rendered `data-swap="records"` region from `url` then replaces it.
   */
  let { url }: { url: string } = $props();

  let failed = $state(false);
  let request: AbortController | undefined;
  async function fetchRecords() {
    request = new AbortController();
    const { signal } = request;
    const region = await swapRegion(url, "records", signal);
    if (region === null && !signal.aborted) failed = true;
  }
  function retry() {
    failed = false;
    void tick().then(fetchRecords);
  }
  onMount(() => {
    void fetchRecords();
    return () => request?.abort();
  });
</script>

{#if failed}
  <Section title={m.submissionRecords()}>
    <ErrorState
      title={m.submissionRecordsFailed()}
      retryLabel={m.draftSaveRetry()}
      onRetry={retry}
    />
  </Section>
{:else}
  <div data-swap="records">
    <Section title={m.submissionRecords()}>
      <Skeleton shape="row" />
      <noscript><a href={url}>{m.submissionRecords()}</a></noscript>
    </Section>
  </div>
{/if}
