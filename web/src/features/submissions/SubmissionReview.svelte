<script lang="ts">
  import type { Snippet } from "svelte";
  import type { SubmissionView, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Diff from "@/ui/data/Diff.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { changeRows, factRows, type SubmissionFailure } from "./status";
  import SubmissionStatus from "./SubmissionStatus.svelte";
  import SubmissionConversation from "./SubmissionConversation.svelte";
  import SubmissionVote from "./SubmissionVote.svelte";

  /**
   * A new build's submission shown by its submitted details, for when there is no build page of the
   * reviewed revision to show instead: what was submitted, what the reviewed revision changed,
   * and the review. `children` follows the details, for the records approval would change.
   */
  type Props = {
    historical?: boolean;
    title: string;
    /** The list this submission is in, for the breadcrumbs. */
    parent: { label: string; href: string };
    detail: SubmissionView;
    vote: VoteSessionDetail | null;
    failure?: SubmissionFailure;
    /** Controls for the queue the visitor came from. */
    position?: Snippet;
    children?: Snippet;
  };
  let {
    historical = false,
    title,
    parent,
    detail,
    vote,
    failure,
    position,
    children,
  }: Props = $props();
  const submitted = $derived(factRows(detail.facts));
  const changes = $derived(changeRows(detail.changes ?? []));
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader
    {title}
    eyebrow={m.submissionNew()}
    breadcrumbs={{ label: m.navBreadcrumbs(), items: [parent, { label: title }] }}
    {position}
  >
    {#snippet notice()}{#if !historical}<SubmissionStatus {detail} />{/if}{/snippet}
  </PageHeader>
  <Layout pattern="panes" align="start">
    <Layout pattern="stack" gap="xl">
      <Section title={m.submissionReviewFacts()}>
        <DescriptionList layout="grid" items={submitted} />
      </Section>
      {#if Object.keys(detail.reviewed_facts).length > 0}
        <Section title={m.submissionReviewedVersion({ revision: detail.review_revision ?? 0 })}>
          {#if changes.length > 0}
            <Diff
              rows={changes}
              caption={m.submissionReviewedChanges()}
              labels={{
                field: m.submissionDiffField(),
                before: m.submissionDiffSubmitted(),
                after: m.submissionDiffReviewed(),
                empty: m.submissionDiffEmpty(),
                added: m.submissionDiffAdded(),
                removed: m.submissionDiffRemoved(),
                changed: m.submissionDiffChanged(),
                unchanged: m.submissionDiffUnchanged(),
              }}
            />
          {:else}
            <Text tone="muted">{m.submissionReviewedSame()}</Text>
          {/if}
        </Section>
      {/if}
      {@render children?.()}
    </Layout>
    <SubmissionVote {detail} {vote} failure={failure?.decision} />
    <SubmissionConversation readOnly={historical} {detail} failure={failure?.conversation} />
  </Layout>
</Layout>
