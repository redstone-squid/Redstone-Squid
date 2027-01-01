<script lang="ts">
  import { buildEditRoute, buildRoute } from "@/navigation/builds";
  import type { SubmissionView } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import { statusLabel, statusTone } from "@/locales/review";

  /**
   * The banner atop a submission: where its review stands, when it was submitted, the
   * reviewer's message with a rejection or a request for changes, and a link to the build
   * once it is published. While changes are requested, its author can go make them: the
   * build's edit page opens the draft staff sent back.
   */
  type Props = { detail: SubmissionView };
  let { detail }: Props = $props();
  const row = $derived(detail.submission);
  const decision = $derived(
    detail.conversation?.entries.findLast(
      (entry) => entry.event === "rejected" || entry.event === "changes_requested",
    ),
  );
  const revising = $derived(
    row.status === "changes_requested" &&
      detail.conversation != null &&
      detail.conversation.can_write !== false &&
      !detail.conversation.as_staff,
  );
  const feedback = $derived(
    (row.status === "rejected" || row.status === "changes_requested") && decision?.body,
  );
</script>

{#snippet published()}
  <Button size="sm" href={buildRoute({ id: row.build_id }).href()}>
    {m.submissionViewPublic()}
  </Button>
{/snippet}

{#snippet revise()}
  <Button size="sm" variant="primary" href={buildEditRoute({ id: row.build_id }).href()}>
    {m.submissionMakeChanges()}
  </Button>
{/snippet}

<Notice
  variant="banner"
  actions={row.published ? published : revising ? revise : undefined}
  tone={row.published ? "success" : statusTone(row.status)}
  title={row.published ? m.submissionPublished() : statusLabel(row.status)}
>
  {#if feedback}
    <Text weight="semibold">{m.submissionFeedbackTitle()}</Text>
    <Text>{feedback}</Text>
  {/if}
  <Text size="sm" tone="muted">{m.submissionSubmittedOn({ date: row.submitted_at })}</Text>
</Notice>
