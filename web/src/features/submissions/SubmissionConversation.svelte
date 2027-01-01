<script lang="ts">
  import { untrack } from "svelte";
  import { cn } from "@/ui/cn";
  import type { SubmissionView, TimelineEntry } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import MessageForm from "./MessageForm.svelte";
  import ChangeList from "./ChangeList.svelte";
  import { changesField, reviewChanges, reviewFieldLabel, sameFact } from "./review-versions";
  import type { SubmissionFailure } from "./status";
  import { formatList, formatMessageParts } from "@/locales/format";
  import { creatorRoute } from "@/navigation/accounts";
  import { hoverCard } from "@/ui/overlays/hover-card";
  import { decisionReasonGuidanceLabel, decisionReasonLabel } from "@/locales/vocabulary.gen";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Timeline from "@/ui/data/Timeline.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /**
   * What happened to a submission, oldest first: its versions with what each changed, decisions
   * with their reasons, messages and, for staff, their notes. Then a box to write the next one,
   * unless it is `readOnly` or the viewer only votes. Renders nothing for a viewer who may not
   * read it.
   */
  type Props = {
    readOnly?: boolean;
    detail: SubmissionView;
    /** Why the last message was refused, with what was entered so it is not lost. */
    failure?: SubmissionFailure["conversation"];
  };
  let { detail, failure, readOnly = false }: Props = $props();
  let about = $state(untrack(() => failure?.field ?? ""));
  let form = $state<MessageForm>();
  const conversation = $derived(detail.conversation);
  const byId = $derived(new Map(conversation?.entries.map((entry) => [entry.id, entry])));
  const versions = $derived(conversation?.versions ?? []);

  /** Start a message about a form field. */
  export function write(field: string) {
    void form?.write(field);
  }

  function reasonText(reason: TimelineEntry["reasons"][number]): string {
    const parts = {
      reason: decisionReasonLabel(reason.code) ?? reason.code,
      guidance: decisionReasonGuidanceLabel(reason.code) ?? "",
    };
    const fields = (reason.fields ?? []).map((id) => reviewFieldLabel(id, detail));
    return fields.length === 0
      ? m.conversationReason(parts)
      : m.conversationReasonFields({ ...parts, fields: formatList(fields) });
  }

  function who(entry: TimelineEntry): string {
    if (entry.author?.name != null)
      return entry.from_staff
        ? m.conversationStaffMember({ name: entry.author.name })
        : entry.author.name;
    if (entry.from_staff) return m.conversationStaff();
    if (detail.as_voter) return m.conversationSubmitter();
    return entry.author === null ? m.conversationSquid() : m.conversationSomeone();
  }

  function sentence(entry: TimelineEntry, author: string): string {
    switch (entry.event) {
      case "approved": {
        return m.conversationApproved({ author });
      }
      case "rejected": {
        return m.conversationRejected({ author });
      }
      case "changes_requested": {
        return m.conversationChangesRequested({ author });
      }
      case "edited":
      case "resubmitted": {
        return m.conversationEdited({ author, version: entry.version ?? 1 });
      }
      case "reopened": {
        return m.conversationReopened({ author });
      }
      case null: {
        return entry.kind === "note" ? m.conversationNote({ author }) : author;
      }
    }
  }

  /** The sentence for an entry, linking its author when they are named. */
  function title(entry: TimelineEntry) {
    const { author } = entry;
    const link = author?.name != null && {
      href: creatorRoute({ id: author.account_id }).href(),
      hoverCard: hoverCard("creator", author.account_id),
    };
    return formatMessageParts({ author: who(entry) }, (markers) =>
      sentence(entry, markers.author),
    ).map(({ name, value }) => ({ label: value, ...(name !== null && link) }));
  }

  const tones = {
    approved: "success",
    rejected: "danger",
    changes_requested: "warning",
    resubmitted: "accent",
    edited: "accent",
    reopened: "accent",
  } as const;

  /** What a commented fact said then and says now, if it has changed since. */
  function since({ field, version = 1 }: TimelineEntry) {
    const changes = versions[version - 1]?.since.filter(
      (change) => field != null && changesField(change, field),
    );
    return reviewChanges(changes ?? [], detail)[0];
  }

  const first = $derived(versions[0]);
  const submitted = $derived(
    first && {
      id: "submitted",
      datetime: first.created_at,
      dateLabel: m.conversationWritten({ date: first.created_at }),
      title: m.conversationSubmitted({
        author: first.author?.name ?? m.conversationSubmitter(),
      }),
      tone: "accent" as const,
    },
  );
  const items = $derived([
    ...(submitted ? [submitted] : []),
    ...(conversation?.entries ?? []).map((entry) => ({
      id: entry.id,
      datetime: entry.created_at,
      dateLabel: m.conversationWritten({ date: entry.created_at }),
      title: [title(entry)],
      ...(entry.event === null ? {} : { tone: tones[entry.event] }),
    })),
  ]);
</script>

{#if conversation}
  <Section title={m.conversationTitle()} panel>
    <Layout pattern="stack" gap="lg">
      {#if items.length === 0}
        <Text size="sm" tone="muted">{m.conversationEmpty()}</Text>
      {:else}
        <Timeline {items} label={m.conversationTitle()}>
          {#snippet details(item)}
            {@const entry = byId.get(Number(item.id))}
            {#if entry}
              {#if entry.kind === "note" || entry.signed_as_staff}
                <Layout pattern="cluster" gap="xs">
                  {#if entry.kind === "note"}<Badge>{m.conversationNoteBadge()}</Badge>{/if}
                  {#if entry.signed_as_staff}<Badge>{m.conversationSignedBadge()}</Badge>{/if}
                </Layout>
              {/if}
              {#if entry.field != null}
                {@const changed = since(entry)}
                <p
                  class={cn(
                    "text-sm wrap-anywhere text-fg-muted",
                    about !== "" && sameFact(about, entry.field) && "font-semibold text-fg",
                  )}
                >
                  {m.conversationAboutField({ field: reviewFieldLabel(entry.field, detail) })}
                  {#if changed}
                    {m.conversationChangedSince()}
                    {#if changed.before !== null}<s class="inline-block">{changed.before}</s>{/if}
                    {changed.after}
                  {/if}
                </p>
              {/if}
              {#if entry.changes?.length}
                <ChangeList rows={reviewChanges(entry.changes, detail)} />
              {/if}
              {#if entry.reasons.length > 0}
                <BulletList items={entry.reasons.map(reasonText)} />
              {/if}
              {#if entry.body}<p class="text-sm wrap-break-word whitespace-pre-line">
                  {entry.body}
                </p>{/if}
            {/if}
          {/snippet}
        </Timeline>
      {/if}
      {#if !readOnly && conversation.can_write !== false}
        <MessageForm bind:this={form} {detail} {failure} bind:about />
      {/if}
    </Layout>
  </Section>
{/if}
