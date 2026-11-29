<script lang="ts">
  import * as m from "@/locales/messages-submissions.gen";
  import SubmissionRecords from "@/features/catalogue/SubmissionRecords.svelte";
  import DraftAttachments from "@/features/submissions/DraftAttachments.svelte";
  import SubmissionReview from "@/features/submissions/SubmissionReview.svelte";
  import {
    draftAttachmentScenarios,
    previewScenarios,
    submissionScenarios,
  } from "@/workbench/submission-fixtures";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const submissions = submissionScenarios();
  const previews = previewScenarios();
  const attachments = draftAttachmentScenarios();
  const pageFrame = "min-w-0 rounded-md border border-dashed border-line-strong p-4";
</script>

<Story
  name="SubmissionReview"
  source="features/submissions/SubmissionReview.svelte"
  description={m.storySubmissionreviewDescription()}
>
  {#each [[m.storyReviewerVoteOpen(), submissions.reviewer], [m.storyVoterWhoHasVoted(), submissions.voted], [m.storySubmittersView(), submissions.submitter], [m.storyApprovedAndPublished(), submissions.published], [m.storyRejectedWithFeedback(), submissions.rejected]] as const as [label, scenario] (label)}
    <Variant {label}>
      <div class={pageFrame}>
        <SubmissionReview
          title={scenario.detail.submission.title ?? ""}
          detail={scenario.detail}
          vote={scenario.vote}
        >
          <SubmissionRecords preview={previews.outcomes} />
        </SubmissionReview>
      </div>
    </Variant>
  {/each}
</Story>

<Story
  name="DraftAttachments"
  source="features/submissions/DraftAttachments.svelte"
  description={m.storyDraftattachmentsDescription()}
>
  {#each [[m.storyEmpty(), attachments.empty, true], [m.storyWithUploads(), attachments.uploaded, true], [m.storyReadOnly(), attachments.uploaded, false]] as const as [label, scenario, editable] (label)}
    <Variant {label}>
      <DraftAttachments baseUrl="" draftId="story-draft" {editable} {...scenario} />
    </Variant>
  {/each}
</Story>

<Story
  name="SubmissionRecords"
  source="features/catalogue/SubmissionRecords.svelte"
  description={m.storySubmissionrecordsDescription()}
>
  <Variant label={m.storyEveryOutcome()}>
    <div class={pageFrame}><SubmissionRecords preview={previews.outcomes} /></div>
  </Variant>
  <Variant label={m.storyFactsStillMissing()}>
    <div class={pageFrame}><SubmissionRecords preview={previews.missingFacts} /></div>
  </Variant>
</Story>
