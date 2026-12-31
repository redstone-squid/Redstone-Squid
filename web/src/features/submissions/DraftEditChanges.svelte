<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Diff from "@/ui/data/Diff.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import type { EditChanges } from "./edit-changes.svelte";

  type Props = {
    name: string;
    diff: ReturnType<EditChanges["diff"]>;
    changes: EditChanges;
    canComment: boolean;
    readonly: boolean;
  };
  let { name, diff, changes, canComment, readonly }: Props = $props();
</script>

{#if diff.length > 0 || changes.comment.trim() !== ""}
  <Section title={m.draftChangesTitle()} panel={canComment}>
    {#if diff.length > 0}
      <Diff
        rows={diff}
        caption={m.draftChangesCaption({ build: name })}
        labels={{
          field: m.submissionDiffField(),
          before: m.draftDiffBefore(),
          after: m.draftDiffAfter(),
          empty: m.submissionDiffEmpty(),
          added: m.submissionDiffAdded(),
          removed: m.submissionDiffRemoved(),
          changed: m.submissionDiffChanged(),
          unchanged: m.submissionDiffUnchanged(),
        }}
      />
    {/if}
    {#if canComment}
      <TextareaField
        label={m.draftEditComment()}
        bind:value={changes.comment}
        maxlength={1000}
        disabled={readonly}
      />
    {/if}
  </Section>
{/if}
