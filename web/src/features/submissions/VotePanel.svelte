<script lang="ts">
  import type { SubmissionView, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { decisionReasonLabel } from "@/locales/vocabulary.gen";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Progress from "@/ui/feedback/Progress.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import VoteButtons from "./VoteButtons.svelte";

  /**
   * The vote on a submission as far as the viewer may see it: its score, why voters denied it,
   * and their ballot unless the page shows it elsewhere.
   */
  type Props = { detail: SubmissionView; vote: VoteSessionDetail | null; ballot?: boolean };
  let { detail, vote, ballot = true }: Props = $props();
  const reasons = $derived(
    Object.entries(vote?.denial_reasons ?? {}).map(([code, count]) =>
      m.submissionVoteReason({ reason: decisionReasonLabel(code) ?? code, count }),
    ),
  );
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
  {#if ballot}<VoteButtons {detail} {vote} />{/if}
</Layout>
