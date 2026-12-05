<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import SubmissionRecords from "@/features/catalogue/SubmissionRecords.svelte";
  import SubmissionReview from "@/features/submissions/SubmissionReview.svelte";
  import { submissionScenarios, previewScenarios } from "@/workbench/submission-fixtures";
  import Story from "./Story.svelte";

  type Props = { scenario: keyof ReturnType<typeof submissionScenarios> };
  let { scenario }: Props = $props();
  const scenarios = submissionScenarios();
  const review = $derived(scenarios[scenario]);
  const previews = previewScenarios();
</script>

<Story
  name="SubmissionReview"
  source="features/submissions/SubmissionReview.svelte"
  description={m.storySubmissionreviewDescription()}
>
  <div class="min-w-0 rounded-md border border-dashed border-line-strong p-4">
    <SubmissionReview
      title={review.detail.submission.title ?? ""}
      detail={review.detail}
      vote={review.vote}
    >
      <SubmissionRecords preview={previews.outcomes} />
    </SubmissionReview>
  </div>
</Story>
