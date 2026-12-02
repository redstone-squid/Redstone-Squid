<script lang="ts">
  import * as m from "@/locales/messages-submissions.gen";
  import SubmissionRecords from "@/features/catalogue/SubmissionRecords.svelte";
  import DraftEditor from "@/features/submissions/DraftEditor.svelte";
  import DraftList from "@/features/submissions/DraftList.svelte";
  import FinalizationProgress from "@/features/submissions/FinalizationProgress.svelte";
  import SubmissionReview from "@/features/submissions/SubmissionReview.svelte";
  import {
    draftEditorScenarios,
    draftSummaries,
    previewScenarios,
    submissionScenarios,
  } from "@/workbench/submission-fixtures";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const submissions = submissionScenarios();
  const previews = previewScenarios();
  const editors = draftEditorScenarios();
  const categories = { door: m.storyDoorCategory() };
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
  name="DraftEditor"
  source="features/submissions/DraftEditor.svelte"
  description={m.storyDraftEditorDescription()}
>
  <Variant label={m.storyNewSubmission()}>
    <div class={pageFrame}>
      <DraftEditor baseUrl="" categoryLabel={m.storyDoorCategory()} {...editors.submission}>
        {#snippet records()}<SubmissionRecords preview={previews.missingFacts} />{/snippet}
      </DraftEditor>
    </div>
  </Variant>
  <Variant label={m.storyEditOfPublishedBuild()}>
    <div class={pageFrame}>
      <DraftEditor baseUrl="" categoryLabel={m.storyDoorCategory()} {...editors.edit} />
    </div>
  </Variant>
  <Variant label={m.storySharedReadOnly()}>
    <div class={pageFrame}>
      <DraftEditor baseUrl="" categoryLabel={m.storyDoorCategory()} {...editors.shared} />
    </div>
  </Variant>
</Story>

<Story name="DraftList" source="features/submissions/DraftList.svelte">
  <Variant label={m.storyEveryKindOfDraft()}>
    <DraftList drafts={draftSummaries()} {categories} label={m.storyDrafts()} />
  </Variant>
</Story>

<Story name="FinalizationProgress" source="features/submissions/FinalizationProgress.svelte">
  <Variant label={m.storyWaitingForFiles()}>
    <div class={pageFrame}>
      <FinalizationProgress
        title={m.storyCopperBolt55()}
        outcome={{
          draft_id: "story-draft",
          draft_revision: 3,
          status: "waiting_for_artifacts",
          issues: [],
        }}
      />
    </div>
  </Variant>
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
