<script lang="ts">
  import type { RecordSearchEntry, MultiSizeSearchEntry } from "@/generated/types.gen";
  import { releaseNumber } from "@/features/catalogue/releases";
  import {
    recordHref,
    multiSizeDestination,
    variantLabel,
  } from "@/features/catalogue/records/presentation";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import { searchRoute } from "./search-route";

  /**
   * The release a record result is for, unless it is all-time, and links to the other matches that
   * it stands for.
   */
  type Props = { record: RecordSearchEntry | MultiSizeSearchEntry; query: string };
  let { record, query }: Props = $props();
  const kind = $derived("span" in record ? "span" : "record");
  const variants = $derived(record.variants ?? []);
</script>

{#if record.release}
  <Text size="sm" tone="muted"
    >{m.searchRecordRelease({ release: releaseNumber(record.release) })}</Text
  >
{/if}
{#if variants.length > 0}
  <Text size="sm" tone="muted">
    {m.searchVariants()}
    {#each variants as variant, index (index)}
      {@const link = { ...variant, edition: record.edition }}
      {#if index > 0}&nbsp;·{/if}
      <Link href={kind === "span" ? multiSizeDestination(link).href() : recordHref(link)}
        >{variantLabel(variant, record)}</Link
      >
    {/each}
    {#if record.more_variants}
      · <Link
        href={searchRoute.href({
          query: { q: query, type: "records", variants: `${kind}:${String(record.record_id)}` },
        })}>{m.searchVariantsAll()}</Link
      >
    {/if}
  </Text>
{/if}
