<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import BuildDetail from "@/features/catalogue/builds/BuildDetail.svelte";
  import SubmissionRecords from "@/features/catalogue/records/SubmissionRecords.svelte";
  import SubmissionConversation from "@/features/submissions/SubmissionConversation.svelte";
  import SubmissionEdit from "@/features/submissions/SubmissionEdit.svelte";
  import SubmissionReview from "@/features/submissions/SubmissionReview.svelte";
  import SubmissionStatus from "@/features/submissions/SubmissionStatus.svelte";
  import SubmissionVote from "@/features/submissions/SubmissionVote.svelte";
  import type { RecordPreview } from "@/generated/types.gen";
  import type { submissionScenarios } from "@/workbench/submission-fixtures";
  import Story from "./Story.svelte";

  type Scenarios = ReturnType<typeof submissionScenarios>;
  type Props = {
    review: Scenarios[keyof Scenarios];
    records: RecordPreview;
  };
  let { review, records: recordPreview }: Props = $props();
  const parent = { label: m.submissionReviewQueue(), href: "#" };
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
        {parent}
        detail={review.detail}
        vote={review.vote}
        buildHref="#"
      >
        <SubmissionRecords preview={recordPreview} />
      </SubmissionEdit>
    {:else if review.detail.build}
      <BuildDetail build={review.detail.build} {parent}>
        {#snippet notice()}<SubmissionStatus detail={review.detail} />{/snippet}
        {#snippet records()}<SubmissionRecords preview={recordPreview} />{/snippet}
        <SubmissionVote detail={review.detail} vote={review.vote} />
        <SubmissionConversation detail={review.detail} />
      </BuildDetail>
    {:else}
      <SubmissionReview
        title={review.detail.submission.title ?? ""}
        {parent}
        detail={review.detail}
        vote={review.vote}
      >
        <SubmissionRecords preview={recordPreview} />
      </SubmissionReview>
    {/if}
  </div>
</Story>
