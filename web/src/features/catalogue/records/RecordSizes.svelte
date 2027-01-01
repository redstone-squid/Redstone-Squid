<script lang="ts">
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import { recordsOpeningSizes } from "@/generated/sdk.gen";
  import type { CategorySearch, OpeningSizes } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import { categoryRecordsHref } from "@/features/catalogue/filters/category-links";
  import type { RecordScope } from "./records-route";
  import SizeComparison from "./SizeComparison.svelte";

  /**
   * The smallest doors of `category` at sizes other than its own, loaded once this hydrates.
   * Until then, and when they can't load, it links to the records of every size.
   */
  type Props = { category: CategorySearch; recordScope: RecordScope; apiBaseUrl: string };
  let { category, recordScope, apiBaseUrl }: Props = $props();

  let loaded = $state.raw<OpeningSizes>();
  // A plain request, since this asks once and a query cache would weigh more than the answer.
  $effect(() => {
    const controller = new AbortController();
    recordsOpeningSizes({
      client: new BrowserApi(apiBaseUrl).client,
      query: {
        opening: category.opening ?? "",
        pattern_slug: category.pattern_slug ?? [],
        restriction_slug: category.restriction_slug,
        door_orientation: category.door_orientation ?? undefined,
        edition: category.edition,
        version: recordScope.scope,
      },
      signal: controller.signal,
    })
      .then(unwrap)
      .then((found) => {
        if (!controller.signal.aborted) loaded = found;
      })
      // The link stands in for them.
      .catch(() => undefined);
    return () => controller.abort();
  });
</script>

{#if loaded}
  <SizeComparison {category} {recordScope} sizes={loaded.sizes} />
{:else}
  <Text size="sm"
    ><Link href={categoryRecordsHref({ ...category, opening: null })}>{m.recordAllSizes()}</Link
    ></Text
  >
{/if}
