<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import BuildDetail from "@/features/catalogue/BuildDetail.svelte";
  import SubmissionRecords from "@/features/catalogue/SubmissionRecords.svelte";
  import SubmissionEdit from "@/features/submissions/SubmissionEdit.svelte";
  import SubmissionReview from "@/features/submissions/SubmissionReview.svelte";
  import SubmissionStatus from "@/features/submissions/SubmissionStatus.svelte";
  import SubmissionVote from "@/features/submissions/SubmissionVote.svelte";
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
    {#if review.detail.submission.kind === "edit"}
      <SubmissionEdit
        title={review.detail.submission.title ?? ""}
        detail={review.detail}
        vote={review.vote}
        buildHref="#"
      >
        <SubmissionRecords preview={previews.outcomes} />
      </SubmissionEdit>
    {:else if review.detail.build}
      <BuildDetail build={review.detail.build}>
        {#snippet notice()}<SubmissionStatus detail={review.detail} />{/snippet}
        {#snippet records()}<SubmissionRecords preview={previews.outcomes} />{/snippet}
        <SubmissionVote detail={review.detail} vote={review.vote} />
      </BuildDetail>
    {:else}
      <SubmissionReview
        title={review.detail.submission.title ?? ""}
        detail={review.detail}
        vote={review.vote}
      >
        <SubmissionRecords preview={previews.outcomes} />
      </SubmissionReview>
    {/if}
  </div>
</Story>
