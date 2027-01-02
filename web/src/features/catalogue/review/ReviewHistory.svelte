<script lang="ts">
  import { reviewRoute, type ReviewTab } from "@/navigation/review";
  import { submissionRoute } from "@/navigation/builds";
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import { creatorHref, linkPreview } from "@/features/catalogue/links";
  import { formatMessageParts } from "@/locales/format";
  import { statusLabel } from "@/locales/review";
  import type { HistoryActor, ReviewRecord } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Text from "@/ui/content/Text.svelte";

  let {
    items,
    tab,
    label,
    proposals = false,
    canUndo = false,
  }: {
    items: ReviewRecord[];
    tab: ReviewTab;
    label: string;
    proposals?: boolean;
    /** Whether the viewer may separate two merged people again. */
    canUndo?: boolean;
  } = $props();
  const outcomes = new Map<string, () => string>([
    ["actioned", m.reviewActioned],
    ["dismissed", m.reviewDismissed],
    ["confirmed", m.reviewConfirmed],
    ["mapped", m.reviewMapped],
    ["dropped", m.reviewDropped],
    ["archived", m.reviewArchived],
    ["merged", m.reviewMerged],
    ["reassigned", m.reviewReassigned],
    ["resolve", m.reviewResolved],
    ["exclude", m.reviewExcluded],
    ["assign", m.reviewAssigned],
    ["measurements", m.reviewMeasured],
    ["batch", m.issueSaved],
    ["undo", m.reviewResolvedUndo],
    ["undone", m.personUndone],
  ]);
  const kinds = new Map<string, () => string>([
    ["incorrect_data", m.reportsIncorrectData],
    ["wrong_category", m.reportsWrongCategory],
    ["invalid", m.reportsInvalid],
    ["better_build", m.reportsBetterBuild],
    ["attested", m.reviewCompatible],
    ["incompatible", m.reviewIncompatible],
    ["compatible", m.reviewCompatible],
    ["submission_date", m.reviewSubmissionDate],
    ["dismissed", m.reviewDismissed],
    ["pattern", m.reviewPattern],
    ["showcase", m.reviewShowcase],
    ["restriction", m.reviewRestriction],
  ]);
</script>

{#snippet builds(ids: number[], heading: string)}
  {#if ids.length}
    <Layout pattern="cluster" gap="xs">
      <Text size="sm">{heading}</Text>
      {#each ids as id, i (`${id}-${i}`)}
        <Link href={buildHref(id)}>{m.submissionBuildNumber({ id })}</Link>
      {/each}
    </Layout>
  {/if}
{/snippet}

{#snippet reviewedBy(reviewer: HistoryActor & { name: string })}
  {@const person = { name: reviewer.name, creator_id: reviewer.account_id }}
  <span
    >{#each formatMessageParts({ name: reviewer.name }, m.reviewedBy) as { name, value }, i (i)}{#if name === null}{value}{:else}<Link
          href={creatorHref(person)}
          hoverCard={linkPreview.creator(person)}>{value}</Link
        >{/if}{/each}</span
  >
{/snippet}

<List {label}>
  {#each items as item (item.id)}
    {@const subject =
      item.subject ??
      (item.record_id != null
        ? m.reviewRecord({ id: item.record_id })
        : m.submissionBuildNumber({ id: item.build_id ?? 0 }))}
    {@const outcome = outcomes.get(item.outcome)?.() ?? statusLabel(item.outcome)}
    <ListItem
      title={item.participant != null
        ? m.reviewParticipant({ name: item.participant, subject })
        : subject}
      href={item.submission_id != null
        ? submissionRoute({ id: item.submission_id }).href()
        : proposals
          ? undefined
          : reviewRoute.href({ query: { tab, status: "history", item: item.id } })}
      description={item.filed
        ? m.submissionSubmittedOn({ date: item.occurred_at })
        : m.reviewDecidedOn({ date: item.occurred_at })}
    >
      {#snippet meta()}
        <Layout pattern="cluster" gap="xs">
          <Badge>{outcome}</Badge>
          {#if item.kind != null && tab !== "people"}<Badge
              >{kinds.get(item.kind)?.() ?? item.kind}</Badge
            >{/if}
          {#if item.revision}<Badge>{m.reviewTagRevision({ revision: item.revision })}</Badge>{/if}
          {#if item.reviewer?.name != null}{@render reviewedBy({
              ...item.reviewer,
              name: item.reviewer.name,
            })}{/if}
        </Layout>
      {/snippet}
      {#if item.target}<Text
          >{tab === "versions"
            ? m.reviewSettlement({ result: kinds.get(item.target)?.() ?? item.target })
            : tab === "people"
              ? m.personAsksMerge({ name: item.target })
              : item.outcome === "merged"
                ? m.reviewTagMergedInto({ tag: item.target })
                : m.reviewTagMappedNamed({ tag: item.target })}</Text
        >{/if}
      {#if item.note}<Text>{item.note}</Text>{/if}
      {#if item.build_id != null && item.submission_id == null}<Link href={buildHref(item.build_id)}
          >{m.submissionBuildNumber({ id: item.build_id })}</Link
        >{/if}
      {@render builds(
        item.accepted ?? [],
        tab !== "tags"
          ? m.creatorClaimApproved()
          : item.outcome === "approved"
            ? m.reviewMapped()
            : outcome,
      )}
      {@render builds(
        item.declined ?? [],
        tab === "tags" ? m.reviewFailed() : m.creatorClaimRejected(),
      )}
      {#if canUndo && item.kind === "merge" && item.outcome === "approved"}
        <form method="post" action={reviewRoute.href({ query: { tab } })}>
          <input type="hidden" name="suggestion_id" value={item.id} />
          <Button type="submit" size="xs" name="action" value="merge-undo"
            >{m.personUndoMerge()}</Button
          >
        </form>
      {/if}
      {#if item.batch}<Text size="sm" tone="muted"
          >{m.reviewBatch({ batch: item.batch.slice(0, 8) })}</Text
        >{/if}
    </ListItem>
  {/each}
</List>
