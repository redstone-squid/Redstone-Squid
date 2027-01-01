<script lang="ts">
  import { tick } from "svelte";
  import type { SubmissionView } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { messageTargets } from "./review-versions";
  import type { SubmissionFailure } from "./status";

  /**
   * Writes the next message in a submission's conversation, posting to the current page. It may
   * name the fact it is `about`. Staff choose with the button they press whether it stays with
   * staff or goes to the submitter.
   */
  type Props = {
    detail: SubmissionView;
    /** Why the last message was refused, with what was entered so it is not lost. */
    failure?: SubmissionFailure["conversation"];
    /** The form field the message is about, empty for the whole submission. */
    about?: string;
  };
  let { detail, failure, about = $bindable("") }: Props = $props();
  const conversation = $derived(detail.conversation);
  const targets = $derived(messageTargets(detail));
  let form = $state<HTMLFormElement>();

  /** Start writing about a form field. */
  export async function write(field: string) {
    about = field;
    await tick();
    form?.querySelector("textarea")?.focus();
  }
</script>

{#if conversation}
  <form method="post" bind:this={form}>
    <input type="hidden" name="submission_id" value={detail.submission.id} />
    <input type="hidden" name="action" value="converse" />
    <Layout pattern="stack" gap="sm">
      {#if failure}
        <Notice tone="danger" role="alert">{failure.message}</Notice>
      {/if}
      {#if targets.length > 0}
        <SelectField
          label={m.conversationAbout()}
          name="field"
          placeholder={m.conversationAboutAll()}
          options={targets}
          bind:value={about}
        />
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
        <CheckField
          name="signed"
          value="true"
          checked={failure?.signed}
          label={m.conversationSign()}
          hint={m.conversationSignHint()}
        />
      {/if}
      <Layout pattern="cluster" gap="xs">
        {#if conversation.notes}
          <Button type="submit" name="kind" value="note">{m.conversationSendNote()}</Button>
        {/if}
        <Button type="submit" name="kind" value="message"
          >{conversation.as_staff
            ? m.conversationSendSubmitter()
            : m.conversationSendStaff()}</Button
        >
      </Layout>
    </Layout>
  </form>
{/if}
