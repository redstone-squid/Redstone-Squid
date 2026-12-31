<script lang="ts">
  import ThumbsDown from "@lucide/svelte/icons/thumbs-down";
  import ThumbsUp from "@lucide/svelte/icons/thumbs-up";
  import type { SubmissionView, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { MEASUREMENTS_FORM } from "@/navigation/review";
  import { reviewParts, type SubmissionFailure } from "./status";
  import { decisionReasonGuidanceLabel, decisionReasonLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Progress from "@/ui/feedback/Progress.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /**
   * A submission's review, as far as the viewer may see it: the staff decision, then the vote
   * with its tallies and ballot. Renders nothing for a viewer with no part in the review. The
   * forms post to the current page, which handles them.
   *
   * Asking for changes and rejecting each open with the reasons that fit them. Reasons that
   * can point at edit-form fields offer them as `fields.<code>` once chosen; the page
   * keeps only those of chosen reasons.
   */
  type Decision = "request_changes" | "reject";
  type Props = {
    detail: SubmissionView;
    vote: VoteSessionDetail | null;
    /** Why the last decision was refused, with what was chosen so it is not lost. */
    failure?: SubmissionFailure["decision"];
    /** Whether the measurements beside it can be corrected, so approving saves them first. */
    correctable?: boolean;
  };
  let { detail, vote, failure, correctable = false }: Props = $props();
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
  const { deciding, voting, banned } = $derived(reviewParts(detail, vote));
</script>

{#if deciding}
  <Section title={m.submissionDecideTitle()} panel>
    <Layout pattern="stack" gap="sm" data-hotkey-focus="d" data-hotkey-label={m.shortcutsDecide()}>
      {#if detail.submission.kind === "edit"}
        <Text size="sm" tone="muted">{m.submissionDecideEditHint()}</Text>
      {/if}
      {#if failure}
        <Notice tone="danger" role="alert">{failure.message}</Notice>
      {/if}
      {#if detail.can_approve === true}
        <form method="post">
          <input type="hidden" name="submission_id" value={detail.submission.id} />
          <input type="hidden" name="revision" value={detail.review_revision} />
          <!-- Not FormActions: its container query inside this narrow panel kept Chromium
                   relaying out the page for seconds at phone widths. -->
          <Layout pattern="cluster" gap="xs">
            {#if correctable}
              <!-- Enter in a measurement presses its form's first button, which must save, not approve. -->
              <Button type="submit" name="action" value="correct" form={MEASUREMENTS_FORM} hidden
                >{m.submissionMeasurementsSave()}</Button
              >
            {/if}
            <Button
              type="submit"
              name="decision"
              value="approve"
              variant="success"
              form={correctable ? MEASUREMENTS_FORM : undefined}
            >
              {m.submissionDecideApprove()}
            </Button>
          </Layout>
        </form>
      {/if}
      {#each decisions as decision (decision.value)}
        {#snippet pointAt(reason: { value: string })}
          <ChoiceGroup
            type="checkbox"
            variant="inline"
            name={`fields.${reason.value}`}
            label={m.submissionReasonFields()}
            hint={m.submissionReasonFieldsHint()}
            options={fieldOptions}
            value={failure?.decision === decision.value ? (failure.fields[reason.value] ?? []) : []}
          />
        {/snippet}
        <Disclosure summary={decision.summary} open={failure?.decision === decision.value}>
          <form method="post">
            <input type="hidden" name="submission_id" value={detail.submission.id} />
            <input type="hidden" name="revision" value={detail.review_revision} />
            <Layout pattern="stack" gap="md">
              <ChoiceGroup
                type="checkbox"
                name="reasons"
                label={m.submissionReasons()}
                hint={decision.hint}
                options={decision.reasons}
                value={failure?.decision === decision.value ? failure.reasons : []}
                followUp={{
                  for:
                    fieldOptions.length === 0
                      ? []
                      : decision.reasons.filter(({ fields }) => fields).map(({ value }) => value),
                  content: pointAt,
                }}
              />
              <TextareaField
                label={m.submissionDecisionMessage()}
                hint={m.submissionDecisionMessageHint()}
                name="message"
                maxlength={2000}
                rows={3}
                value={failure?.decision === decision.value ? failure.text : ""}
              />
              <Layout pattern="cluster" gap="xs">
                <Button type="submit" name="decision" value={decision.value}>
                  {decision.submit}
                </Button>
              </Layout>
            </Layout>
          </form>
        </Disclosure>
      {/each}
    </Layout>
  </Section>
{/if}
{#if voting}
  <Section title={m.submissionVoteTitle()} panel>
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
  </Section>
{/if}
