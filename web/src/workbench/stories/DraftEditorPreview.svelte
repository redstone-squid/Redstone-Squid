<script lang="ts">
  import * as m from "@/locales/messages-workbench.gen";
  import SubmissionRecords from "@/features/catalogue/records/SubmissionRecords.svelte";
  import DraftEditor from "@/features/submissions/DraftEditor.svelte";
  import type { RecordPreview } from "@/generated/types.gen";
  import type { draftEditorScenarios } from "@/workbench/submission-fixtures";
  import Story from "./Story.svelte";

  type Scenarios = ReturnType<typeof draftEditorScenarios>;
  type Props = {
    editor: Scenarios[keyof Scenarios];
    records: RecordPreview | null;
  };
  let { editor, records: recordPreview }: Props = $props();
</script>

<Story
  name="DraftEditor"
  source="features/submissions/DraftEditor.svelte"
  description={m.storyDraftEditorDescription()}
>
  <div class="min-w-0 rounded-md border border-dashed border-line-strong p-4">
    <DraftEditor baseUrl="" categoryLabel={m.storyDoorCategory()} {...editor}>
      {#snippet records()}
        {#if recordPreview}
          <SubmissionRecords preview={recordPreview} />
        {/if}
      {/snippet}
    </DraftEditor>
  </div>
</Story>
