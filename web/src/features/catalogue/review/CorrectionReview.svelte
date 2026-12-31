<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import type { ComponentProps } from "svelte";
  import OpeningHint from "@/features/catalogue/builds/OpeningHint.svelte";
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import type { RecalculationProposalResponse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Diff from "@/ui/data/Diff.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import StickyBar from "@/ui/patterns/StickyBar.svelte";

  /**
   * What the bot would change after someone edited their build-log post, to apply or leave to
   * lapse. A post about several builds has to be matched to one on Discord first.
   */
  type Props = {
    proposal: RecalculationProposalResponse;
    rows: ComponentProps<typeof Diff>["rows"];
    failure?: string;
  };
  let { proposal, rows, failure }: Props = $props();
  const build = $derived(proposal.build);
</script>

<Layout pattern="stack" gap="lg">
  <PageHeader eyebrow={m.reviewLogEdit()}>
    {#snippet title()}{#if build}<OpeningHint
          title={build.catalogue_name.inline}
          opening={build.catalogue_name.opening}
        />{:else}{m.reviewUnmatched()}{/if}{/snippet}
    {#snippet actions()}
      {#if build}<Button size="sm" href={buildHref(build.id)}>{m.submissionEditViewBuild()}</Button
        >{/if}
      {#if proposal.source_link !== null}<Button size="sm" href={proposal.source_link}
          >{m.buildOriginalMessage()}</Button
        >{/if}
    {/snippet}
  </PageHeader>
  {#if build}
    <Section title={m.submissionEditChanges()}>
      <Diff
        {rows}
        caption={m.submissionEditChanges()}
        labels={{
          field: m.submissionDiffField(),
          before: m.submissionDiffCurrent(),
          after: m.submissionDiffProposed(),
          empty: m.submissionDiffEmpty(),
          added: m.submissionDiffAdded(),
          removed: m.submissionDiffRemoved(),
          changed: m.submissionDiffChanged(),
          unchanged: m.submissionDiffUnchanged(),
        }}
      />
    </Section>
  {:else}
    <Notice tone="info">{m.reviewLogEditUnmatched()}</Notice>
  {/if}
  <StickyBar side="bottom">
    {#snippet above()}
      {#if failure !== undefined}<Notice tone="danger" role="alert">{failure}</Notice>{/if}
    {/snippet}
    {#snippet start()}
      <Text as="span" size="sm" tone="muted"
        >{m.reviewExpires({ date: new Date(proposal.expires_at) })}</Text
      >
    {/snippet}
    {#snippet end()}
      {#if build}
        <form method="post">
          <Button
            type="submit"
            name="correction_id"
            value={proposal.id}
            variant="success"
            icon={Check}>{m.reviewLogEditApply()}</Button
          >
        </form>
      {/if}
    {/snippet}
  </StickyBar>
</Layout>
