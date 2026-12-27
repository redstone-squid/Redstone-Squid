<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { recordCriterionLabel } from "@/locales/vocabulary.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { linkPreview } from "@/features/catalogue/links";
  import { editionLabel } from "@/features/catalogue/releases";
  import type { heldRecords } from "./held-records";
  import { recordHref } from "./presentation";

  /** The records a build holds now, naming each category once above a link per criterion. */
  let { categories }: { categories: ReturnType<typeof heldRecords>["categories"] } = $props();
  const bothEditions = $derived(new Set(categories.map(({ edition }) => edition)).size > 1);
</script>

<Layout as="ul" pattern="stack" gap="sm">
  {#each categories as { key, name, edition, days } (key)}
    <li>
      <Text weight="semibold"
        >{bothEditions
          ? m.catalogueCategoryNameInEdition({ name, edition: editionLabel(edition) })
          : name}</Text
      >
      {#each days as { day, since, records } (day)}
        <Layout pattern="cluster" gap="sm" align="baseline">
          {#each records as record (record.record_id)}
            <Text as="span" size="sm"
              ><Link href={recordHref(record)} hoverCard={linkPreview.record(record)}
                >{recordCriterionLabel(record.criterion)}</Link
              ></Text
            >
          {/each}
          {#if since !== null}<Text as="span" size="sm" tone="muted"
              >{m.recordHeldSince({ date: since })}</Text
            >{/if}
        </Layout>
      {/each}
    </li>
  {/each}
</Layout>
