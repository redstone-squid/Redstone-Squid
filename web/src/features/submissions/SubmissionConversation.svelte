<script lang="ts">
  import type { SubmissionView, TimelineEntry } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import type { SubmissionFailure } from "./status";
  import { formatList, formatMessageParts } from "@/locales/format";
  import { creatorRoute } from "@/navigation/accounts";
  import { hoverCard } from "@/ui/overlays/hover-card";
  import { decisionReasonGuidanceLabel, decisionReasonLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Timeline from "@/ui/data/Timeline.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /**
   * A submission's conversation between staff and its maintainers: decisions with their
   * reasons, messages, and for staff their notes, then a box to write the next one. Renders
   * nothing for a viewer who may not take part. The form posts to the current page.
   *
   * Staff start on a note, which never leaves staff, so a reply to the submitter is a choice.
   * A refused message keeps that choice.
   */
  type Props = {
    readOnly?: boolean;
    detail: SubmissionView;
    /** Why the last message was refused, with what was entered so it is not lost. */
    failure?: SubmissionFailure["conversation"];
  };
  let { detail, failure, readOnly = false }: Props = $props();
  const conversation = $derived(detail.conversation);
  const byId = $derived(new Map(conversation?.entries.map((entry) => [entry.id, entry])));
  const fieldLabels = $derived(new Map(detail.fields?.map((field) => [field.id, field.label])));

  function reasonText(reason: TimelineEntry["reasons"][number]): string {
    const parts = {
      reason: decisionReasonLabel(reason.code) ?? reason.code,
      guidance: decisionReasonGuidanceLabel(reason.code) ?? "",
    };
    const fields = (reason.fields ?? []).map((id) => fieldLabels.get(id) ?? id);
    return fields.length === 0
      ? m.conversationReason(parts)
      : m.conversationReasonFields({ ...parts, fields: formatList(fields) });
  }

  function who(entry: TimelineEntry): string {
    if (entry.author?.name != null) return entry.author.name;
    if (entry.from_staff) return m.conversationStaff();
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
      case "resubmitted": {
        return m.conversationResubmitted();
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
    reopened: "accent",
  } as const;

  const items = $derived(
    (conversation?.entries ?? []).map((entry) => ({
      id: entry.id,
      datetime: entry.created_at,
      dateLabel: m.conversationWritten({ date: entry.created_at }),
      title: [title(entry)],
      ...(entry.event === null ? {} : { tone: tones[entry.event] }),
    })),
  );
</script>

{#if conversation}
  <Section title={m.conversationTitle()} panel={!readOnly}>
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
      {#if !readOnly}<form method="post">
          <input type="hidden" name="submission_id" value={detail.submission.id} />
          <input type="hidden" name="action" value="converse" />
          <Layout pattern="stack" gap="md">
            {#if failure}
              <Notice tone="danger" role="alert">{failure.message}</Notice>
            {/if}
            {#if conversation.notes}
              <ChoiceGroup
                name="kind"
                label={m.conversationKind()}
                variant="inline"
                value={failure?.kind ?? "note"}
                options={[
                  {
                    value: "note",
                    label: m.conversationKindNote(),
                    description: m.conversationKindNoteHint(),
                  },
                  {
                    value: "message",
                    label: m.conversationKindMessage(),
                    description: m.conversationKindMessageHint(),
                  },
                ]}
              />
            {:else}
              <input type="hidden" name="kind" value="message" />
            {/if}
            <TextareaField
              label={m.conversationBody()}
              name="body"
              required
              maxlength={2000}
              rows={3}
              value={failure?.text ?? ""}
            />
            {#if conversation.as_staff}
              <!-- Notes are never sent, so there is nothing to sign. -->
              <div class="writing-note:hidden">
                <CheckField
                  name="signed"
                  value="true"
                  checked={failure?.signed}
                  label={m.conversationSign()}
                  hint={m.conversationSignHint()}
                />
              </div>
            {/if}
            <Layout pattern="cluster" gap="xs">
              <Button type="submit" variant="primary">{m.conversationSend()}</Button>
            </Layout>
          </Layout>
        </form>{/if}
    </Layout>
  </Section>
{/if}
