<script lang="ts">
  import ThumbsDown from "@lucide/svelte/icons/thumbs-down";
  import ThumbsUp from "@lucide/svelte/icons/thumbs-up";
  import type { SubmissionView, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import type { SubmissionFailure } from "./status";
  import { decisionReasonGuidanceLabel, decisionReasonLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Progress from "@/ui/feedback/Progress.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /**
   * A submission's review, as far as the viewer may see it: the vote tallies, the ballot, and
   * the staff decision. Renders nothing for a viewer with no part in the review. The forms post
   * to the current page, which handles them.
   *
   * Asking for changes and rejecting each open with the reasons that fit them. Reasons that can point at edit-form fields offer them
   * under a disclosure as `fields.<code>`; the page keeps only those of chosen reasons.
   */
  type Decision = "request_changes" | "reject";
  type Props = {
    detail: SubmissionView;
    vote: VoteSessionDetail | null;
    /** Why the last decision was refused, with what was chosen so it is not lost. */
    failure?: SubmissionFailure["decision"];
  };
  let { detail, vote, failure }: Props = $props();
  const reasonsFor = (use: Decision) =>
    (detail.reasons ?? [])
      .filter((reason) => reason.uses.includes(use))
      .map((reason) => ({
        value: reason.code,
        label: decisionReasonLabel(reason.code) ?? reason.code,
        description: decisionReasonGuidanceLabel(reason.code),
        fields: reason.fields,
      }));
  const fieldOptions = $derived(
    (detail.fields ?? []).map((field) => ({ value: field.id, label: field.label })),
  );
  const decisions = $derived(
    detail.can_reject === true
      ? [
          {
            value: "request_changes" as const,
            summary: m.submissionRequestChanges(),
            hint:
              detail.submission.kind === "edit"
                ? m.submissionRequestEditChangesHint()
                : m.submissionRequestChangesHint(),
            submit: m.submissionRequestChangesSubmit(),
            reasons: reasonsFor("request_changes"),
          },
          {
            value: "reject" as const,
            summary: m.submissionDecideReject(),
            hint: m.submissionRejectHint(),
            submit: m.submissionDecideReject(),
            reasons: reasonsFor("reject"),
          },
        ]
      : [],
  );
  const choices: Record<string, { label: () => string; icon: typeof ThumbsUp }> = {
    up: { label: m.submissionApprove, icon: ThumbsUp },
    down: { label: m.submissionReject, icon: ThumbsDown },
  };
  const deciding = $derived(detail.can_approve === true || detail.can_reject === true);
  const banned = $derived(vote?.viewer?.refusal === "banned");
  const reviewing = $derived(
    vote?.tallies != null || vote?.viewer?.eligible === true || banned || deciding,
  );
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
      {:else if banned}
        <Notice tone="warning">{m.submissionVoteBanned()}</Notice>
      {/if}
      {#if deciding}
        <Layout
          pattern="stack"
          gap="md"
          data-hotkey-focus="d"
          data-hotkey-label={m.shortcutsDecide()}
        >
          <!-- Kept apart from the ballot above, whose buttons also approve and reject. -->
          <Heading level={3} size="sm">{m.submissionDecideTitle()}</Heading>
          {#if detail.submission.kind === "edit"}
            <Text size="sm" tone="muted">{m.submissionDecideEditHint()}</Text>
          {/if}
          {#if failure}
            <Notice tone="danger" role="alert">{failure.message}</Notice>
          {/if}
          {#if detail.can_approve === true}
            <form method="post">
              <input type="hidden" name="revision" value={detail.review_revision} />
              <!-- Not FormActions: its container query inside this narrow panel kept Chromium
                   relaying out the page for seconds at phone widths. -->
              <Layout pattern="cluster" gap="xs">
                <Button type="submit" name="decision" value="approve" variant="primary">
                  {m.submissionDecideApprove()}
                </Button>
              </Layout>
            </form>
          {/if}
          {#each decisions as decision (decision.value)}
            <Disclosure summary={decision.summary} open={failure?.decision === decision.value}>
              <form method="post">
                <input type="hidden" name="revision" value={detail.review_revision} />
                <Layout pattern="stack" gap="md">
                  <ChoiceGroup
                    type="checkbox"
                    name="reasons"
                    label={m.submissionReasons()}
                    hint={decision.hint}
                    options={decision.reasons}
                    value={failure?.decision === decision.value ? failure.reasons : []}
                  />
                  {#if fieldOptions.length > 0 && decision.reasons.some((reason) => reason.fields)}
                    <Disclosure summary={m.submissionReasonFields()}>
                      <Layout pattern="stack" gap="md">
                        <Text size="sm" tone="muted">{m.submissionReasonFieldsHint()}</Text>
                        {#each decision.reasons.filter((reason) => reason.fields) as reason (reason.value)}
                          <ChoiceGroup
                            type="checkbox"
                            variant="inline"
                            name={`fields.${reason.value}`}
                            label={reason.label}
                            options={fieldOptions}
                            value={failure?.decision === decision.value
                              ? (failure.fields[reason.value] ?? [])
                              : []}
                          />
                        {/each}
                      </Layout>
                    </Disclosure>
                  {/if}
                  <TextareaField
                    label={m.submissionDecisionMessage()}
                    hint={m.submissionDecisionMessageHint()}
                    name="message"
                    maxlength={2000}
                    rows={3}
                    value={failure?.decision === decision.value ? failure.text : ""}
                  />
                  <Layout pattern="cluster" gap="xs">
                    <!-- The accent is red, so a danger button would read like the approve button. -->
                    <Button type="submit" name="decision" value={decision.value}>
                      {decision.submit}
                    </Button>
                  </Layout>
                </Layout>
              </form>
            </Disclosure>
          {/each}
        </Layout>
      {/if}
    </Layout>
  </Section>
{/if}
