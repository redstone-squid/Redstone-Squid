<script lang="ts">
  import type { Snippet } from "svelte";
  import type { SubmissionView, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import StickyBar from "@/ui/patterns/StickyBar.svelte";
  import VoteButtons from "./VoteButtons.svelte";
  import { votePart, type SubmissionFailure } from "./status";
  import SubmissionConversation from "./SubmissionConversation.svelte";
  import SubmissionVote from "./SubmissionVote.svelte";

  /**
   * What was submitted, for its submitter and voters, with the vote and timeline beside it and
   * the ballot in a bar. On a narrow screen they follow the submission. A viewer with neither gets the submission
   * alone. Staff decide in the review queue instead.
   */
  type Props = {
    detail: SubmissionView;
    vote: VoteSessionDetail | null;
    /** A past round of review, whose conversation takes no more messages. */
    historical?: boolean;
    failure?: SubmissionFailure;
    children: Snippet;
  };
  let { detail, vote, historical = false, failure, children }: Props = $props();
  const votes = $derived(!historical && (vote?.viewer?.eligible === true || votePart(vote).banned));
</script>

{#if votePart(vote).shown || detail.conversation}
  <SplitLayout sidebarLabel={m.submissionReviewTitle()} side="end" wide sticky collapse="follow">
    {#snippet sidebar()}
      <Layout pattern="stack" gap="md">
        <SubmissionVote {detail} {vote} />
        <SubmissionConversation readOnly={historical} {detail} failure={failure?.conversation} />
      </Layout>
    {/snippet}
    <Layout pattern="stack" gap="md">
      {@render children()}
    </Layout>
  </SplitLayout>
  {#if votes}
    <StickyBar side="bottom">
      {#snippet start()}
        {#if vote?.tallies}
          <Text as="span" size="sm"
            >{m.submissionTally({
              up: vote.tallies.upvotes,
              down: vote.tallies.downvotes,
            })}</Text
          >
        {/if}
      {/snippet}
      {#snippet end()}<VoteButtons {detail} {vote} />{/snippet}
    </StickyBar>
  {/if}
{:else}
  {@render children()}
{/if}
