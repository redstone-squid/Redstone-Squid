<script lang="ts">
  import ThumbsDown from "@lucide/svelte/icons/thumbs-down";
  import ThumbsUp from "@lucide/svelte/icons/thumbs-up";
  import type { SubmissionView, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { decisionReasonLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Progress from "@/ui/feedback/Progress.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { votePart } from "./status";

  /**
   * The vote on a submission as far as the viewer may see it: its score, why voters denied it,
   * and their ballot, which posts to the current page.
   */
  type Props = { detail: SubmissionView; vote: VoteSessionDetail | null };
  let { detail, vote }: Props = $props();
  const choices: Record<
    string,
    { label: () => string; icon: typeof ThumbsUp; chosen: "success" | "danger" }
  > = {
    up: { label: m.submissionApprove, icon: ThumbsUp, chosen: "success" },
    down: { label: m.submissionReject, icon: ThumbsDown, chosen: "danger" },
  };
  const reasons = $derived(
    Object.entries(vote?.denial_reasons ?? {}).map(([code, count]) =>
      m.submissionVoteReason({ reason: decisionReasonLabel(code) ?? code, count }),
    ),
  );
  const { banned } = $derived(votePart(vote));
</script>

<Layout pattern="stack" gap="md">
  {#if vote?.tallies}
    <!-- The vote closes on the net score, so one meter runs from the reject threshold to
         the approve threshold rather than racing each side to its own total. -->
    {@const pass = vote.pass_threshold ?? 1}
    {@const fail = vote.fail_threshold ?? -1}
    {@const net = vote.tallies.net}
    {@const missing = (vote.quorum ?? 0) - vote.tallies.ballots}
    <Layout pattern="stack" gap="sm">
      <Progress
        kind="meter"
        tone={net > 0 ? "success" : net < 0 ? "danger" : "accent"}
        label={m.submissionScore()}
        value={net - fail}
        max={pass - fail}
        thresholds={[{ value: -fail, label: "0" }]}
        valueLabel={m.submissionScoreRange({ score: net, pass, fail })}
      />
      <Text size="sm" tone="muted">
        {m.submissionTally({ up: vote.tallies.upvotes, down: vote.tallies.downvotes })}
      </Text>
      {#if reasons.length > 0}
        <Text size="sm" weight="semibold">{m.submissionVoteReasons()}</Text>
        <BulletList items={reasons} />
      {/if}
      {#if vote.status === "open" && missing > 0}
        <Text size="sm" tone="muted">{m.submissionQuorum({ missing })}</Text>
      {/if}
    </Layout>
  {/if}
  {#if vote?.awaits_staff}
    <Notice tone="warning">{m.submissionAwaitsStaff()}</Notice>
  {/if}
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
  {:else if banned}
    <Notice tone="warning">{m.submissionVoteBanned()}</Notice>
  {/if}
</Layout>
