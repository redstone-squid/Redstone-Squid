<script lang="ts">
  import { buildKindLabel } from "@/locales/vocabulary.gen";
  import { voteResultLabel } from "@/locales/review";
  import { submissionRoute } from "@/navigation/builds";
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import type { ReviewVoteSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { catalogueReference } from "@/locales/openings";
  import MetaList from "@/ui/content/MetaList.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import { waitingSince } from "./waiting";

  /**
   * Build votes, a line of facts each. A badge marks what is out of the ordinary: a proposed
   * edit, a vote staff must settle, or one the viewer already voted in.
   *
   * Each closed vote opens the revision from that round, even if the build was reopened.
   */
  let { votes, label }: { votes: ReviewVoteSummary[]; label: string } = $props();

  const href = (vote: ReviewVoteSummary) =>
    vote.submission_id != null
      ? submissionRoute({ id: vote.submission_id }).href({
          query: { review_session_id: vote.status === "closed" ? String(vote.id) : undefined },
        })
      : vote.build
        ? buildHref(vote.build.id)
        : undefined;
</script>

<List {label}>
  {#each votes as vote (vote.id)}
    {@const closed = vote.status === "closed"}
    <ListItem
      title={vote.build
        ? catalogueReference(vote.build.catalogue_name)
        : vote.build_id !== null
          ? m.submissionBuildNumber({ id: vote.build_id })
          : m.reviewBuildUnavailable()}
      href={href(vote)}
      description={vote.build || vote.submitted_by
        ? m.reviewSubmittedBy({ name: vote.submitted_by?.name ?? m.reportsFormerMember() })
        : undefined}
    >
      {#snippet meta()}
        <MetaList
          size="xs"
          items={[
            ...(vote.build ? [buildKindLabel(vote.build.category)] : []),
            vote.closed_at != null
              ? m.reviewDecidedOn({ date: vote.closed_at })
              : waitingSince(vote.created_at),
            ...(vote.tallies
              ? [
                  m.reviewTally({
                    score: vote.tallies.net,
                    up: vote.tallies.upvotes,
                    down: vote.tallies.downvotes,
                  }),
                ]
              : []),
          ]}
        />
        {#if vote.kind === "build_edit"}<Badge tone="info">{m.reviewCaseEdit()}</Badge>{/if}
        {#if closed}
          <Badge>{voteResultLabel(vote.result)}</Badge>
        {:else if vote.awaits_staff}
          <Badge tone="warning">{m.reviewAwaitsStaff()}</Badge>
        {:else if vote.own_selection}
          <Badge tone="success">{m.reviewVoted()}</Badge>
        {/if}
      {/snippet}
    </ListItem>
  {/each}
</List>
