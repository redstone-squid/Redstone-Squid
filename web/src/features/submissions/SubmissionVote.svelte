<script lang="ts">
  import ThumbsDown from "@lucide/svelte/icons/thumbs-down";
  import ThumbsUp from "@lucide/svelte/icons/thumbs-up";
  import type { SubmissionDetail, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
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
        <Layout pattern="stack" gap="sm">
          <Progress
            kind="meter"
            tone="success"
            label={m.submissionApprove()}
            value={vote.tallies.upvotes}
            max={Math.max(vote.pass_threshold ?? 1, 1)}
            valueLabel={m.submissionVotesOf({
              count: vote.tallies.upvotes,
              needed: vote.pass_threshold ?? 0,
            })}
          />
          <Progress
            kind="meter"
            tone="danger"
            label={m.submissionReject()}
            value={vote.tallies.downvotes}
            max={Math.max(Math.abs(vote.fail_threshold ?? 1), 1)}
            valueLabel={m.submissionVotesOf({
              count: vote.tallies.downvotes,
              needed: Math.abs(vote.fail_threshold ?? 0),
            })}
          />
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
