<script lang="ts">
  import type { Snippet } from "svelte";
  import type { MultiSizeRecordRef } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { multiSizeDestination } from "./presentation";

  /**
   * A door record at other sizes: `sizes`, a hydrated `RecordSizes`, and links to the records
   * over many sizes that include it. Renders nothing without either.
   */
  type Props = { sizes?: Snippet; spans: MultiSizeRecordRef[]; edition: "Java" | "Bedrock" };
  let { sizes, spans, edition }: Props = $props();
</script>

{#if sizes !== undefined || spans.length > 0}
  <Section title={m.recordOtherSizes()}>
    <Layout pattern="stack" gap="md">
      {@render sizes?.()}
      {#if spans.length > 0}
        <Layout pattern="cluster" gap="md">
          <Text as="span" size="sm" tone="muted">{m.recordsSpanSizes()}</Text>
          {#each spans as span (span.record_id)}
            <Text as="span" size="sm"
              ><Link href={multiSizeDestination({ ...span, edition }).href()}
                >{span.catalogue_name.inline}</Link
              ></Text
            >
          {/each}
        </Layout>
      {/if}
    </Layout>
  </Section>
{/if}
