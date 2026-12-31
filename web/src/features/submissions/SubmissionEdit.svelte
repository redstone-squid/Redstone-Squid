<script lang="ts">
  import type { Snippet } from "svelte";
  import type { SubmissionView } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Diff from "@/ui/data/Diff.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { changeRows } from "./status";
  import SubmissionStatus from "./SubmissionStatus.svelte";

  /**
   * A proposed edit to a published build: why the submitter asks for it and what it changes.
   * The build itself is a link away, because reviewers judge the change, not the
   * build. `children` follows the changes, for the records approval would change.
   */
  type Props = {
    historical?: boolean;
    title: string;
    /** The list this submission is in, for the breadcrumbs. */
    parent?: { label: string; href: string };
    detail: SubmissionView;
    buildHref: string;
    /** Controls for the queue the visitor came from. */
    position?: Snippet;
    children?: Snippet;
  };
  let {
    historical = false,
    title,
    parent,
    detail,
    buildHref,
    position,
    children,
  }: Props = $props();
  const rows = $derived(changeRows(detail.changes ?? []));
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader
    {title}
    eyebrow={m.submissionEdit()}
    breadcrumbs={parent && { label: m.navBreadcrumbs(), items: [parent, { label: title }] }}
    {position}
  >
    {#snippet actions()}<Button size="sm" href={buildHref}>{m.submissionEditViewBuild()}</Button
      >{/snippet}
    {#snippet notice()}{#if !historical}<SubmissionStatus {detail} />{/if}{/snippet}
  </PageHeader>
  <Section title={m.submissionEditChanges()}>
    {#if detail.comment}
      <Layout pattern="stack" gap="2xs">
        <Text size="sm" weight="semibold">{m.submissionEditComment()}</Text>
        <Text>{detail.comment}</Text>
      </Layout>
    {/if}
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
  {@render children?.()}
</Layout>
