<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import SubmissionRecords from "@/features/catalogue/SubmissionRecords.svelte";
  import DraftEditor from "@/features/submissions/DraftEditor.svelte";
  import { draftEditorScenarios, previewScenarios } from "@/workbench/submission-fixtures";
  import Story from "./Story.svelte";

  type Props = { scenario: keyof ReturnType<typeof draftEditorScenarios> };
  let { scenario }: Props = $props();
  const scenarios = draftEditorScenarios();
  const editor = $derived(scenarios[scenario]);
  const previews = previewScenarios();
</script>

<Story
  name="DraftEditor"
  source="features/submissions/DraftEditor.svelte"
  description={m.storyDraftEditorDescription()}
>
  <div class="min-w-0 rounded-md border border-dashed border-line-strong p-4">
    <DraftEditor baseUrl="" categoryLabel={m.storyDoorCategory()} {...editor}>
      {#snippet records()}
        {#if scenario === "submission"}
          <SubmissionRecords preview={previews.missingFacts} />
        {/if}
      {/snippet}
    </DraftEditor>
  </div>
</Story>
