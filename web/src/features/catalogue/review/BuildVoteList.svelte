<script lang="ts">
  import { voteResultLabel } from "@/locales/review";
  import { submissionRoute } from "@/navigation/builds";
  import { buildHref, categoryLabel } from "@/features/catalogue/builds/presentation";
  import type { ReviewVoteSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { catalogueReference } from "@/locales/openings";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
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
        <Layout pattern="cluster" gap="xs">
          <Badge tone="info"
            >{vote.kind === "build_edit" ? m.submissionEdit() : m.submissionNew()}</Badge
          >
          {#if vote.build}<Badge>{categoryLabel(vote.build.category)}</Badge>{/if}
          {#if vote.status === "closed"}
            <Badge>{voteResultLabel(vote.result)}</Badge>
          {:else}
            {#if vote.awaits_staff}
              <Badge tone="warning">{m.reviewAwaitsStaff()}</Badge>
            {/if}
            {#if vote.own_selection}
              <Badge tone="success">{m.reviewVoted()}</Badge>
            {:else}
              <Badge tone="warning">{m.reviewNotVoted()}</Badge>
            {/if}
          {/if}
        </Layout>
      {/snippet}
      <Text size="sm" tone="muted">
        <time datetime={vote.closed_at ?? vote.created_at}
          >{vote.closed_at != null
            ? m.reviewDecidedOn({ date: vote.closed_at })
            : m.submissionSubmittedOn({ date: new Date(vote.created_at) })}</time
        >
      </Text>
      {#if vote.tallies}
        <Text size="sm" tone="muted">
          {m.reviewTally({
            score: vote.tallies.net,
            up: vote.tallies.upvotes,
            down: vote.tallies.downvotes,
          })}
        </Text>
      {/if}
    </ListItem>
  {/each}
</List>
