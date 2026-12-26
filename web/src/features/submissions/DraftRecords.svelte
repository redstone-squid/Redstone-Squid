<script lang="ts">
  import { onDestroy, untrack, type Snippet } from "svelte";
  import { swapRegion } from "@/ui/lib/page-swap";

  /**
   * The records a draft's saved answers would hold. `children` is the server-rendered
   * `data-swap="records"` region, fetched again from `url` for each new saved `revision`. The
   * region also carries the generated title, which goes to `ontitle`.
   */
  type Props = {
    url?: string;
    /** The saved revision, or null while answers are unsent. */
    revision: number | null;
    /** The revision `children` was rendered from. */
    initialRevision: number;
    ontitle: (title: string | undefined) => void;
    children?: Snippet;
  };
  let { url, revision, initialRevision, ontitle, children }: Props = $props();

  let loaded = untrack(() => initialRevision);
  let request: AbortController | undefined;
  onDestroy(() => request?.abort());
  $effect(() => {
    if (url === undefined || revision === null || revision === loaded) return;
    loaded = revision;
    request?.abort();
    request = new AbortController();
    void swapRegion(url, "records", request.signal).then((region) => {
      if (region !== null) ontitle(region.dataset.title);
    });
  });
</script>

{@render children?.()}
