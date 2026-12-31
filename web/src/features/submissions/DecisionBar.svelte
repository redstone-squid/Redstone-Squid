<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import MessageSquare from "@lucide/svelte/icons/message-square";
  import Undo2 from "@lucide/svelte/icons/undo-2";
  import Vote from "@lucide/svelte/icons/vote";
  import X from "@lucide/svelte/icons/x";
  import type { Snippet } from "svelte";
  import type { SubmissionView, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { decisionReasonLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Popover from "@/ui/overlays/Popover.svelte";
  import StickyBar from "@/ui/patterns/StickyBar.svelte";
  import MessageForm from "./MessageForm.svelte";
  import { votePart, type SubmissionFailure } from "./status";
  import VotePanel from "./VotePanel.svelte";

  /**
   * What staff can do about a submission, always in view: see the vote and cast theirs, write a
   * note or message, and approve it, send it back or reject it. The last two ask why first. Its
   * forms post to the current page and work without JavaScript.
   *
   * `unsaved` takes the decision's place while the page has edits to save, since a decision is
   * on the saved build. `approve` binds the approval form, to send it from script.
   */
  type Props = {
    detail: SubmissionView;
    vote: VoteSessionDetail | null;
    failure?: SubmissionFailure;
    /** The build revision an approval is for, when it is newer than the page's. */
    revision?: number | null;
    unsaved?: Snippet;
    /** What those edits change. */
    edits?: string;
    approve?: HTMLFormElement;
  };
  let {
    detail,
    vote,
    failure,
    revision = detail.review_revision,
    unsaved,
    edits,
    approve = $bindable(),
  }: Props = $props();
  type Decision = "request_changes" | "reject";
  const refused = $derived(failure?.decision);
  const tally = $derived(
    vote?.tallies
      ? m.submissionTally({ up: vote.tallies.upvotes, down: vote.tallies.downvotes })
      : m.submissionVoteTitle(),
  );
</script>

{#snippet explain(decision: Decision, label: string, hint: string)}
  <Popover panel align="end" trigger={{ label, icon: decision === "reject" ? X : Undo2 }}>
    <form method="post">
      <Layout pattern="stack" gap="md">
        {@render target()}
        <ChoiceGroup
          type="checkbox"
          variant="inline"
          name="reasons"
          label={m.submissionReasons()}
          options={(detail.reasons ?? [])
            .filter((reason) => reason.uses.includes(decision))
            .map(({ code }) => ({ value: code, label: decisionReasonLabel(code) ?? code }))}
          value={refused?.decision === decision ? refused.reasons : []}
        />
        <TextareaField
          label={m.submissionDecisionMessage()}
          {hint}
          name="message"
          maxlength={2000}
          rows={3}
          value={refused?.decision === decision ? refused.text : ""}
        />
        <Button
          type="submit"
          name="decision"
          value={decision}
          variant={decision === "reject" ? "danger" : "primary"}>{label}</Button
        >
      </Layout>
    </form>
  </Popover>
{/snippet}

{#snippet target()}
  <input type="hidden" name="submission_id" value={detail.submission.id} />
  <input type="hidden" name="revision" value={revision} />
{/snippet}

{#snippet about()}
  {#if votePart(vote).shown}
    <Popover panel trigger={{ label: tally, icon: Vote, variant: "quiet" }}>
      <VotePanel {detail} {vote} />
    </Popover>
  {/if}
  {#if detail.conversation}
    <Popover
      panel
      trigger={{ label: m.conversationWrite(), icon: MessageSquare, variant: "quiet" }}
    >
      <MessageForm {detail} failure={failure?.conversation} />
    </Popover>
  {/if}
{/snippet}

{#snippet decide()}
  {#if detail.can_reject === true && !unsaved}
    {@render explain("reject", m.submissionDecideReject(), m.submissionDecisionMessageHint())}
    {@render explain(
      "request_changes",
      m.submissionSendBack(),
      detail.submission.kind === "edit"
        ? m.submissionRequestEditChangesHint()
        : m.submissionRequestChangesHint(),
    )}
  {/if}
  {@render unsaved?.()}
  {#if detail.can_approve === true}
    <!-- Kept while `unsaved` shows its own button, which sends this form once it has saved. -->
    <form method="post" bind:this={approve} hidden={unsaved !== undefined}>
      <Layout pattern="cluster">
        {@render target()}
        <Button type="submit" name="decision" value="approve" variant="success" icon={Check}
          >{m.submissionDecideApprove()}</Button
        >
      </Layout>
    </form>
  {/if}
{/snippet}

{#snippet decision()}
  <Layout pattern="cluster" gap="xs" data-hotkey-focus="d" data-hotkey-label={m.shortcutsDecide()}
    >{@render decide()}</Layout
  >
{/snippet}

<StickyBar side="bottom" start={about} end={decision}>
  {#snippet above()}
    {#if refused}<Notice tone="danger" role="alert">{refused.message}</Notice>{/if}
    {#if failure?.conversation}<Notice tone="danger" role="alert"
        >{failure.conversation.message}</Notice
      >{/if}
    {#if edits !== undefined}
      <Text as="p" size="sm" weight="semibold">{m.reviewUnsaved({ edits })}</Text>
    {/if}
    {#if detail.can_approve === true && detail.submission.kind === "edit"}
      <Text size="sm" tone="muted">{m.submissionDecideEditHint()}</Text>
    {/if}
  {/snippet}
</StickyBar>
