<script lang="ts">
  import type { Snippet } from "svelte";
  import type { SubmissionView } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Diff from "@/ui/data/Diff.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { changeRows, factRows } from "./status";
  import SubmissionStatus from "./SubmissionStatus.svelte";

  /**
   * A new build's submission shown by its submitted details, for when there is no build page of the
   * reviewed revision to show instead: what was submitted and what the reviewed revision
   * changed. `children` follows the details, for the records approval would change.
   */
  type Props = {
    historical?: boolean;
    title: string;
    /** The list this submission is in, for the breadcrumbs. */
    parent?: { label: string; href: string };
    detail: SubmissionView;
    /** Controls for the queue the visitor came from. */
    position?: Snippet;
    children?: Snippet;
  };
  let { historical = false, title, parent, detail, position, children }: Props = $props();
  const submitted = $derived(factRows(detail.facts));
  const changes = $derived(changeRows(detail.changes ?? []));
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader
    {title}
    eyebrow={m.submissionNew()}
    breadcrumbs={parent && { label: m.navBreadcrumbs(), items: [parent, { label: title }] }}
    {position}
  >
    {#snippet notice()}{#if !historical}<SubmissionStatus {detail} />{/if}{/snippet}
  </PageHeader>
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
