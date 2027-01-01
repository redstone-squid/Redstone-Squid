<script lang="ts">
  import ThumbsDown from "@lucide/svelte/icons/thumbs-down";
  import ThumbsUp from "@lucide/svelte/icons/thumbs-up";
  import type { SubmissionView, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { votePart } from "./status";

  /** The viewer's ballot, which posts to the current page, or why they have none. */
  type Props = { detail: SubmissionView; vote: VoteSessionDetail | null };
  let { detail, vote }: Props = $props();
  const choices: Record<
    string,
    { label: () => string; icon: typeof ThumbsUp; chosen: "success" | "danger" }
  > = {
    up: { label: m.submissionApprove, icon: ThumbsUp, chosen: "success" },
    down: { label: m.submissionReject, icon: ThumbsDown, chosen: "danger" },
  };
</script>

{#if vote?.viewer?.eligible === true}
  <form method="post" data-hotkey-focus="v" data-hotkey-label={m.shortcutsVote()}>
    <input type="hidden" name="submission_id" value={detail.submission.id} />
    <input type="hidden" name="vote_session_id" value={vote.id} />
    <Layout pattern="cluster" gap="xs">
      {#each vote.options as option (option.id)}
        {@const choice = choices[option.choice]}
        <Button
          type="submit"
          size="sm"
          name="option"
          value={option.id}
          icon={choice?.icon}
          variant={vote.own_selection?.option_ids.includes(option.id)
            ? choice?.chosen
            : "secondary"}
          aria-pressed={vote.own_selection?.option_ids.includes(option.id) ?? false}
        >
          {option.label ?? choice?.label() ?? option.id}
        </Button>
      {/each}
      {#if vote.own_selection}
        <Button type="submit" size="sm" name="option" value="" variant="quiet">
          {m.submissionWithdraw()}
        </Button>
      {/if}
    </Layout>
  </form>
{:else if votePart(vote).banned}
  <Notice tone="warning">{m.submissionVoteBanned()}</Notice>
{/if}
