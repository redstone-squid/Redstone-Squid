<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { pollsRoute } from "@/navigation/polls";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Progress from "@/ui/feedback/Progress.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { pollResults, pollStatus, pollTurnout, type Poll } from "./presentation";

  /**
   * One poll: the visitor's ballot while voting is open, then the results it shows. The form
   * posts to the current page with an `option` for each choice, or `withdraw`. `signInHref` is set
   * for anonymous visitors, who get a sign-in link instead of the form. `failure` says why the last
   * vote was refused.
   */
  type Props = { poll: Poll; signInHref?: string; failure?: string };
  let { poll, signInHref, failure }: Props = $props();
  const results = $derived(pollResults(poll));
  const own = $derived(poll.own_selection?.option_ids ?? []);
  const edited = $derived(poll.poll.edited_at);
  const several = $derived(poll.poll.multiple_choice);
  // Without an answer about the visitor, the form stays and the API decides.
  const refused = $derived(poll.viewer?.eligible === false);
  const breadcrumbs = $derived({
    label: m.navBreadcrumbs(),
    items: [{ label: m.pollsTitle(), href: pollsRoute.href() }, { label: poll.poll.question }],
  });
</script>

<Layout pattern="stack" gap="lg">
  <PageHeader title={poll.poll.question} {breadcrumbs}>
    {#snippet meta()}
      <Text size="sm" tone="muted">
        {[
          pollStatus(poll),
          ...(poll.poll.winner_count > 1 ? [m.pollWinners({ count: poll.poll.winner_count })] : []),
          ...(edited === null ? [] : [m.pollEdited({ date: new Date(edited) })]),
        ].join(" · ")}
      </Text>
    {/snippet}
  </PageHeader>
  {#if poll.poll.description}
    <Text class="wrap-break-word whitespace-pre-line">{poll.poll.description}</Text>
  {/if}
  {#if poll.status === "open"}
    <Section title={m.pollYourVote()} panel>
      {#if failure}<Notice tone="danger" role="alert">{failure}</Notice>{/if}
      {#if signInHref !== undefined}
        <Layout pattern="stack" gap="sm">
          <Text>{m.pollSignInHint()}</Text>
          <Layout pattern="cluster" gap="xs">
            <Button href={signInHref} variant="primary">{m.navSignIn()}</Button>
          </Layout>
        </Layout>
      {:else if refused}
        <Notice tone="warning">
          {poll.viewer?.refusal === "banned" ? m.submissionVoteBanned() : m.pollNotEligible()}
        </Notice>
      {:else}
        <form method="post">
          <Layout pattern="stack" gap="md">
            <ChoiceGroup
              type={several ? "checkbox" : "radio"}
              name="option"
              label={several ? m.pollChooseSeveral() : m.pollChoose()}
              labelVisibility={several ? "visible" : "hidden"}
              variant="cards"
              hint={poll.poll.visibility === "visible_live"
                ? m.pollVotersVisible()
                : m.pollAnonymous()}
              options={poll.options.map(({ id, label }) => ({ value: id, label: label ?? id }))}
              value={several ? own : (own[0] ?? "")}
              required
            />
            <Layout pattern="cluster" gap="xs">
              <Button type="submit" variant="primary">
                {own.length === 0 ? m.pollVote() : m.pollChange()}
              </Button>
              {#if own.length > 0}
                <Button type="submit" name="withdraw" value="1" variant="quiet" formnovalidate>
                  {m.submissionWithdraw()}
                </Button>
              {/if}
            </Layout>
          </Layout>
        </form>
      {/if}
    </Section>
  {/if}
  {#if poll.status !== "void"}
    <Section title={m.pollResults()}>
      {#if results === null}
        <Text tone="muted">{m.pollResultsHidden()}</Text>
      {:else}
        <Layout pattern="stack" gap="md">
          {#each results as result (result.id)}
            <Layout pattern="stack" gap="xs">
              <Progress
                kind="meter"
                tone={result.won ? "success" : "accent"}
                label={[result.label, ...result.notes].join(" · ")}
                value={result.share}
                max={1}
                valueLabel={m.pollShare({ share: result.share, count: result.votes })}
              />
              {#if result.voters.length > 0}
                <Text size="sm" tone="muted">{result.voters.join(", ")}</Text>
              {/if}
            </Layout>
          {/each}
          <Text size="sm" tone="muted">{pollTurnout(poll)}</Text>
        </Layout>
      {/if}
    </Section>
  {/if}
</Layout>
