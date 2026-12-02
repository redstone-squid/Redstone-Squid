<script lang="ts">
  import type { DraftPreparationResponse, SubmissionAttemptResponse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import StepFlow from "@/ui/patterns/StepFlow.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
   * A draft on its way to review: waiting for its schematic and media to finish processing,
   * then becoming a submission. The page reloads itself when the status changes.
   */
  type Props = { title: string; outcome: SubmissionAttemptResponse | DraftPreparationResponse };
  let { title, outcome }: Props = $props();
  const waiting = $derived(outcome.status === "waiting_for_artifacts");
  const steps = $derived([
    { id: "saved", label: m.draftStepSaved(), status: "done" as const },
    {
      id: "files",
      label: m.draftStepFiles(),
      status: waiting ? ("pending" as const) : ("done" as const),
    },
    { id: "submission", label: m.draftStepSubmission(), status: "pending" as const },
  ]);
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader {title} eyebrow={m.draftSubmitting()} />
  <StepFlow
    label={m.draftSubmitting()}
    {steps}
    current={waiting ? "files" : "submission"}
    labels={{
      pending: m.draftStepPending(),
      done: m.draftStepDone(),
      error: m.draftStepFailed(),
      current: m.draftStepCurrent(),
    }}
  >
    <Text tone="muted">{m.draftSubmittingBody()}</Text>
  </StepFlow>
</Layout>
