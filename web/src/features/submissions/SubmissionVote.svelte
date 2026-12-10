<script lang="ts">
  import ThumbsDown from "@lucide/svelte/icons/thumbs-down";
  import ThumbsUp from "@lucide/svelte/icons/thumbs-up";
  import type { SubmissionDetail, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Progress from "@/ui/feedback/Progress.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /**
   * A submission's review, as far as the viewer may see it: the vote tallies, the ballot, and
   * the approve and reject form. Renders nothing for a viewer with no part in the review. Both
   * forms post to the current page, which handles them.
   */
  type Props = { detail: SubmissionDetail; vote: VoteSessionDetail | null };
  let { detail, vote }: Props = $props();
  const choices: Record<string, { label: () => string; icon: typeof ThumbsUp }> = {
    up: { label: m.submissionApprove, icon: ThumbsUp },
    down: { label: m.submissionReject, icon: ThumbsDown },
  };
  const deciding = $derived(detail.can_approve === true || detail.can_reject === true);
  const reviewing = $derived(vote?.tallies != null || vote?.viewer?.eligible === true || deciding);
</script>

{#if reviewing}
  <Section title={m.submissionReviewTitle()} surface>
    <Layout pattern="stack" gap="lg">
      {#if vote?.tallies}
        <!-- The vote closes on the net score, so one meter runs from the reject threshold to
             the approve threshold rather than racing each side to its own total. -->
        {@const pass = vote.pass_threshold ?? 1}
        {@const fail = vote.fail_threshold ?? -1}
        {@const net = vote.tallies.net}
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
        </Layout>
      {/if}
      {#if vote?.viewer?.eligible === true}
        <form method="post">
          <input type="hidden" name="vote_session_id" value={vote.id} />
          <Layout pattern="cluster" gap="xs">
            {#each vote.options as option (option.id)}
              {@const choice = choices[option.choice]}
              <Button
                type="submit"
                name="option"
                value={option.id}
                icon={choice?.icon}
                variant={vote.own_selection?.option_id === option.id ? "primary" : "secondary"}
                aria-pressed={vote.own_selection?.option_id === option.id}
              >
                {option.label ?? choice?.label() ?? option.id}
              </Button>
            {/each}
            {#if vote.own_selection}
              <Button type="submit" name="option" value="" variant="quiet">
                {m.submissionWithdraw()}
              </Button>
            {/if}
          </Layout>
        </form>
      {/if}
      {#if deciding}
        <form method="post">
          <input type="hidden" name="revision" value={detail.review_revision} />
          <Layout pattern="stack" gap="md">
            <!-- Kept apart from the ballot above, whose buttons also approve and reject. -->
            <Heading level={3} size="sm">{m.submissionDecideTitle()}</Heading>
            {#if detail.submission.kind === "edit"}
              <Text size="sm" tone="muted">{m.submissionDecideEditHint()}</Text>
            {/if}
            {#if detail.can_reject === true}
              <TextareaField
                label={m.submissionFeedback()}
                name="feedback"
                maxlength={2000}
                rows={3}
              />
            {/if}
            <!-- Not FormActions: its container query inside this narrow panel kept Chromium
                 relaying out the page for seconds at phone widths. -->
            <Layout pattern="cluster" gap="xs">
              {#if detail.can_approve === true}
                <Button type="submit" name="decision" value="approve" variant="primary">
                  {m.submissionDecideApprove()}
                </Button>
              {/if}
              {#if detail.can_reject === true}
                <!-- The accent is red, so a danger button would read like the approve button. -->
                <Button type="submit" name="decision" value="reject">
                  {m.submissionDecideReject()}
                </Button>
              {/if}
            </Layout>
          </Layout>
        </form>
      {/if}
    </Layout>
  </Section>
{/if}
