<script lang="ts">
  import * as m from "@/locales/messages-workbench.gen";
  import BuildDetail from "@/features/catalogue/builds/BuildDetail.svelte";
  import SubmissionRecords from "@/features/catalogue/records/SubmissionRecords.svelte";
  import DecisionBar from "@/features/submissions/DecisionBar.svelte";
  import SubmissionConversation from "@/features/submissions/SubmissionConversation.svelte";
  import SubmissionEdit from "@/features/submissions/SubmissionEdit.svelte";
  import SubmissionLayout from "@/features/submissions/SubmissionLayout.svelte";
  import SubmissionReview from "@/features/submissions/SubmissionReview.svelte";
  import SubmissionStatus from "@/features/submissions/SubmissionStatus.svelte";
  import VersionChanges from "@/features/submissions/VersionChanges.svelte";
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

{#snippet submitted()}
  {#if review.detail.submission.kind === "edit"}
    <SubmissionEdit
      title={review.detail.submission.title ?? ""}
      {parent}
      detail={review.detail}
      buildHref="#"
    >
      <SubmissionRecords preview={recordPreview} />
    </SubmissionEdit>
  {:else if review.detail.build}
    <BuildDetail build={review.detail.build} {parent}>
      {#snippet notice()}<SubmissionStatus detail={review.detail} />{/snippet}
      {#snippet records()}<SubmissionRecords preview={recordPreview} />{/snippet}
    </BuildDetail>
  {:else}
    <SubmissionReview title={review.detail.submission.title ?? ""} {parent} detail={review.detail}>
      <SubmissionRecords preview={recordPreview} />
    </SubmissionReview>
  {/if}
{/snippet}

<Story
  name="SubmissionLayout"
  source="features/submissions/SubmissionLayout.svelte"
  description={m.storySubmissionreviewDescription()}
>
  <div class="min-w-0 rounded-md border border-dashed border-line-strong p-4">
    {#if review.detail.can_reject === true}
      {@render submitted()}
      <SubmissionConversation readOnly detail={review.detail} />
      <DecisionBar detail={review.detail} vote={review.vote} />
    {:else}
      <SubmissionLayout detail={review.detail} vote={review.vote}>
        <VersionChanges detail={review.detail} />
        {@render submitted()}
      </SubmissionLayout>
    {/if}
  </div>
</Story>
