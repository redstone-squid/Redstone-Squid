<script lang="ts">
  import type { ComplexOpening } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { openingSummary } from "@/locales/openings";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /** Every formula of an opening its title leaves out, each under the condition it applies in. */
  let { opening }: { opening: ComplexOpening } = $props();
  const configurations = $derived(opening.configurations);
  const items = $derived(
    configurations.map(({ label, condition, formula }, index) => {
      const context = [label, condition].filter((part) => part != null);
      return {
        term:
          context.length > 0 ? context.join(" · ") : m.buildConfiguration({ number: index + 1 }),
        value: formula,
      };
    }),
  );
</script>

{#if configurations.length > 1}
  <Layout pattern="stack" gap="2xs">
    <Text size="sm" tone="muted">{m.buildOpeningFormulas()}</Text>
    <DescriptionList layout="inline" size="sm" {items} />
  </Layout>
{:else}
  <DescriptionList
    layout="inline"
    size="sm"
    items={[
      {
        term: m.buildOpeningFormulas(),
        value: configurations[0]?.formula ?? openingSummary(opening),
      },
    ]}
  />
{/if}
