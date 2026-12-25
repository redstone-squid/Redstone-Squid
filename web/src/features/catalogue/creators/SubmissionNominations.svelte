<script lang="ts">
  import type { PublicAccountDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { creatorHref, linkPreview } from "@/features/catalogue/links";

  /** The credits an edit would link to accounts. The credited name need not match the account's. */
  type Props = { nominations: { credit: string; account: PublicAccountDetail }[] };
  let { nominations }: Props = $props();
</script>

{#if nominations.length > 0}
  <Section title={m.submissionNominations()} description={m.submissionNominationsDescription()}>
    {#each nominations as { credit, account }, index (index)}
      {@const creator = { name: account.name ?? account.id, account_id: account.id }}
      <Text>
        {credit} →
        <Link href={creatorHref(creator)} hoverCard={linkPreview.creator(creator)}
          >{creator.name}</Link
        >
      </Text>
    {/each}
  </Section>
{/if}
