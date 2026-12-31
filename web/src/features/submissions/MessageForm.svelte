<script lang="ts">
  import type { SubmissionView } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { SubmissionFailure } from "./status";

  /**
   * Writes the next message in a submission's conversation, posting to the current page. Staff
   * start on a note, which never leaves staff, so a reply to the submitter is a choice. A
   * refused message keeps that choice.
   */
  type Props = {
    detail: SubmissionView;
    /** Why the last message was refused, with what was entered so it is not lost. */
    failure?: SubmissionFailure["conversation"];
  };
  let { detail, failure }: Props = $props();
  const conversation = $derived(detail.conversation);
</script>

{#if conversation}
  <form method="post">
    <input type="hidden" name="submission_id" value={detail.submission.id} />
    <input type="hidden" name="action" value="converse" />
    <Layout pattern="stack" gap="md">
      {#if failure}
        <Notice tone="danger" role="alert">{failure.message}</Notice>
      {/if}
      {#if conversation.notes}
        <ChoiceGroup
          name="kind"
          label={m.conversationKind()}
          variant="inline"
          value={failure?.kind ?? "note"}
          options={[
            {
              value: "note",
              label: m.conversationKindNote(),
              description: m.conversationKindNoteHint(),
            },
            {
              value: "message",
              label: m.conversationKindMessage(),
              description: m.conversationKindMessageHint(),
            },
          ]}
        />
      {:else}
        <input type="hidden" name="kind" value="message" />
      {/if}
      <TextareaField
        label={m.conversationBody()}
        name="body"
        required
        maxlength={2000}
        rows={3}
        value={failure?.text ?? ""}
      />
      {#if conversation.as_staff}
        <!-- Notes are never sent, so there is nothing to sign. -->
        <div class="writing-note:hidden">
          <CheckField
            name="signed"
            value="true"
            checked={failure?.signed}
            label={m.conversationSign()}
            hint={m.conversationSignHint()}
          />
        </div>
      {/if}
      <Layout pattern="cluster" gap="xs">
        <Button type="submit" variant="primary">{m.conversationSend()}</Button>
      </Layout>
    </Layout>
  </form>
{/if}
