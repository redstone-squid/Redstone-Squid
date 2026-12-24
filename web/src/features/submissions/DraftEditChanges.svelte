<script lang="ts">
  import type { FormFieldResponse } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Diff from "@/ui/data/Diff.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import type { DraftForm } from "./draft-form";
  import type { AttachmentSelection } from "./DraftAttachments.svelte";
  import type { PlannedChange } from "./schematic-sharing";

  type Props = {
    name: string;
    category?: { before: string; after: string };
    answers: ReturnType<DraftForm["changes"]>;
    removed: { name: string }[];
    additions?: AttachmentSelection;
    planned: PlannedChange[];
    licenseField?: FormFieldResponse;
    comment: string;
    canComment: boolean;
    readonly: boolean;
  };
  let {
    name,
    category,
    answers,
    removed,
    additions,
    planned,
    licenseField,
    comment = $bindable(),
    canComment,
    readonly,
  }: Props = $props();

  const licenseLabel = (license: string | null) =>
    license == null
      ? m.draftSchematicReviewers()
      : m.draftSchematicPublic({
          license:
            licenseField?.options.find((option) => option.value === license)?.label ?? license,
        });
  const changes = $derived.by(() => {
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
        before: licenseLabel(item.sharing === "public" ? item.license : null),
        after: licenseLabel(plan.action === "publish" ? plan.license : null),
        kind: "changed",
      });
    }
    return rows;
  });
</script>

{#if changes.length > 0 || comment.trim() !== ""}
  <Section title={m.draftChangesTitle()} surface>
    {#if changes.length > 0}
      <Diff
        rows={changes}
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
        bind:value={comment}
        maxlength={1000}
        disabled={readonly}
      />
    {/if}
  </Section>
{/if}
