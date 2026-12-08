<script lang="ts">
  import { buildRoute } from "@/navigation/builds";
  import type { SubmissionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import { statusLabel, statusTone } from "./status";

  /**
   * The banner atop a submission: where its review stands, when it was submitted, the
   * reviewer's feedback after a rejection, and a link to the build once it is published.
   */
  type Props = { detail: SubmissionDetail };
  let { detail }: Props = $props();
  const row = $derived(detail.submission);
</script>

{#snippet published()}
  <Button size="sm" href={buildRoute({ id: row.build_id }).href()}>
    {m.submissionViewPublic()}
  </Button>
{/snippet}

<Notice
  variant="banner"
  actions={row.published ? published : undefined}
  tone={row.published ? "success" : statusTone(row.status)}
  title={row.published ? m.submissionPublished() : statusLabel(row.status)}
>
  {#if detail.comment}
    <Text>{m.submissionEditComment()}</Text>
    <Text>{detail.comment}</Text>
  {/if}
  {#if detail.feedback}
    <Text weight="semibold">{m.submissionFeedbackTitle()}</Text>
    <Text>{detail.feedback}</Text>
  {/if}
  <Text size="sm" tone="muted">{m.submissionSubmittedOn({ date: row.submitted_at })}</Text>
</Notice>
