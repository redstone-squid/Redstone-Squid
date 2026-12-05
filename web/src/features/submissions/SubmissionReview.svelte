<script lang="ts">
  import type { Snippet } from "svelte";
  import type { SubmissionDetail, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Diff from "@/ui/data/Diff.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { factRows } from "./status";
  import SubmissionStatus from "./SubmissionStatus.svelte";
  import SubmissionVote from "./SubmissionVote.svelte";

  /**
   * A submission shown by its submitted details, for when there is no build page of the
   * reviewed revision to show instead: what was submitted, what the reviewed revision changed,
   * and the review. `children` follows the details, for the records approval would change.
   */
  type Props = {
    title: string;
    detail: SubmissionDetail;
    vote: VoteSessionDetail | null;
    children?: Snippet;
  };
  let { title, detail, vote, children }: Props = $props();
  const submitted = $derived(factRows(detail.facts));
  const changes = $derived.by(() => {
    const reviewed = factRows(detail.reviewed_facts);
    const keys = [...new Set([...submitted, ...reviewed].map((fact) => fact.key))];
    return keys.map((key) => {
      const before = submitted.find((fact) => fact.key === key);
      const after = reviewed.find((fact) => fact.key === key);
      const kind =
        before === undefined
          ? ("added" as const)
          : after === undefined
            ? ("removed" as const)
            : before.value === after.value
              ? ("unchanged" as const)
              : ("changed" as const);
      return {
        label: (after ?? before)?.term ?? key,
        before: before?.value ?? null,
        after: after?.value ?? null,
        kind,
      };
    });
  });
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader
    {title}
    eyebrow={detail.submission.kind === "edit" ? m.submissionEdit() : m.submissionNew()}
  >
    {#snippet notice()}<SubmissionStatus {detail} />{/snippet}
  </PageHeader>
  <Layout pattern="grid" min="card-wide" gap="xl" align="start">
    <Layout pattern="stack" gap="xl">
      <Section title={m.submissionReviewFacts()}>
        <DescriptionList layout="grid" items={submitted} />
      </Section>
      {#if Object.keys(detail.reviewed_facts).length > 0}
        <Section title={m.submissionReviewedVersion({ revision: detail.review_revision ?? 0 })}>
          {#if changes.some((change) => change.kind !== "unchanged")}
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
    <SubmissionVote {detail} {vote} />
  </Layout>
</Layout>
