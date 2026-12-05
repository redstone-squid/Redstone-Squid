<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import SubmissionRecords from "@/features/catalogue/SubmissionRecords.svelte";
  import DraftEditor from "@/features/submissions/DraftEditor.svelte";
  import SubmissionReview from "@/features/submissions/SubmissionReview.svelte";
  import {
    draftEditorScenarios,
    previewScenarios,
    submissionScenarios,
  } from "@/workbench/submission-fixtures";
  import Story from "./Story.svelte";

  type Props = {
    scenario:
      keyof ReturnType<typeof draftEditorScenarios> | keyof ReturnType<typeof submissionScenarios>;
  };
  let { scenario }: Props = $props();

  const previews = previewScenarios();
  const pageFrame = "min-w-0 rounded-md border border-dashed border-line-strong p-4";
</script>

{#if scenario === "submission" || scenario === "edit" || scenario === "shared"}
  {@const editor = draftEditorScenarios()[scenario]}
  <Story
    name="DraftEditor"
    source="features/submissions/DraftEditor.svelte"
    description={m.storyDraftEditorDescription()}
  >
    <div class={pageFrame}>
      <DraftEditor baseUrl="" categoryLabel={m.storyDoorCategory()} {...editor}>
        {#snippet records()}
          {#if scenario === "submission"}
            <SubmissionRecords preview={previews.missingFacts} />
          {/if}
        {/snippet}
      </DraftEditor>
    </div>
  </Story>
{:else}
  {@const review = submissionScenarios()[scenario]}
  <Story
    name="SubmissionReview"
    source="features/submissions/SubmissionReview.svelte"
    description={m.storySubmissionreviewDescription()}
  >
    <div class={pageFrame}>
      <SubmissionReview
        title={review.detail.submission.title ?? ""}
        detail={review.detail}
        vote={review.vote}
      >
        <SubmissionRecords preview={previews.outcomes} />
      </SubmissionReview>
    </div>
  </Story>
{/if}
