<script lang="ts">
  import type { SchematicSharing, SubmissionSchematicLicense } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { schematicLicenseLabel } from "@/locales/vocabulary.gen";
  import Diff from "@/ui/data/Diff.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import type { DraftForm } from "./draft-form";
  import type { AttachmentSelection } from "./draft-actions.svelte";
  import type { EditChanges } from "./edit-changes.svelte";

  type Props = {
    name: string;
    category?: { before: string; after: string };
    answers: ReturnType<DraftForm["changes"]>;
    changes: EditChanges;
    additions?: AttachmentSelection;
    canComment: boolean;
    readonly: boolean;
  };
  let { name, category, answers, changes, additions, canComment, readonly }: Props = $props();

  const planned = $derived(changes.planned);
  const removed = $derived(changes.media.filter((item) => item.status === "removed"));
  const sharingLabel = (sharing: SchematicSharing, license: SubmissionSchematicLicense | null) =>
    sharing === "view"
      ? m.draftSchematicView()
      : sharing === "public" && license !== null
        ? m.draftSchematicPublic({ license: schematicLicenseLabel(license) })
        : m.draftSchematicReviewers();
  const diff = $derived.by(() => {
    const rows = [...answers];
    if (category) rows.unshift({ label: m.draftCategory(), ...category, kind: "changed" });
    for (const [label, deleted, added] of [
      [m.draftMedia(), removed, additions?.media ?? []],
      [
        m.draftSchematic(),
        planned.flatMap(({ item, plan }) =>
          plan.action === "remove" ? [{ name: m.draftSchematicNumber({ id: item.id }) }] : [],
        ),
        additions?.schematics ?? [],
      ],
    ] as const) {
      if (deleted.length > 0 || added.length > 0)
        rows.push({
          label,
          before: deleted.length > 0 ? formatList(deleted.map((item) => item.name)) : null,
          after: added.length > 0 ? formatList([...added]) : null,
          kind: deleted.length === 0 ? "added" : added.length === 0 ? "removed" : "changed",
        });
    }
    for (const { item, plan } of planned) {
      if (plan.action === "remove") continue;
      rows.push({
        label: m.draftSchematicDownloads({ name: m.draftSchematicNumber({ id: item.id }) }),
        before: sharingLabel(item.sharing, item.license),
        after: sharingLabel(
          plan.action === "publish" ? "public" : plan.action === "view" ? "view" : "reviewers",
          plan.license,
        ),
        kind: "changed",
      });
    }
    return rows;
  });
</script>

{#if diff.length > 0 || changes.comment.trim() !== ""}
  <Section title={m.draftChangesTitle()} panel={canComment}>
    {#if diff.length > 0}
      <Diff
        rows={diff}
        caption={m.draftChangesCaption({ build: name })}
        labels={{
          field: m.submissionDiffField(),
          before: m.draftDiffBefore(),
          after: m.draftDiffAfter(),
          empty: m.submissionDiffEmpty(),
          added: m.submissionDiffAdded(),
          removed: m.submissionDiffRemoved(),
          changed: m.submissionDiffChanged(),
          unchanged: m.submissionDiffUnchanged(),
        }}
      />
    {/if}
    {#if canComment}
      <TextareaField
        label={m.draftEditComment()}
        bind:value={changes.comment}
        maxlength={1000}
        disabled={readonly}
      />
    {/if}
  </Section>
{/if}
