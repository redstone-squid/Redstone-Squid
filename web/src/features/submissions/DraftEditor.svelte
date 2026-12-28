<script lang="ts">
  import { draftRoute, myBuildsRoute } from "@/navigation/builds";
  import Trash from "@lucide/svelte/icons/trash-2";
  import ExternalLink from "@lucide/svelte/icons/external-link";
  import Copy from "@lucide/svelte/icons/copy";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import InfoTip from "@/ui/overlays/InfoTip.svelte";
  import Popover from "@/ui/overlays/Popover.svelte";
  import DraftSharing from "./DraftSharing.svelte";
  import Eye from "@lucide/svelte/icons/eye";
  import Pencil from "@lucide/svelte/icons/pencil";
  import { partition } from "es-toolkit";
  import Dimensions from "./Dimensions.svelte";
  import { onMount, tick, untrack, type Snippet } from "svelte";
  import { SvelteSet } from "svelte/reactivity";
  import { ApiError } from "@/api-client/api-error";
  import { BrowserApi, errorMessage } from "@/api-client/mutation";
  import type {
    DraftMediaListResponse,
    DraftSchematicResponse,
    FormManifestResponse,
    StoredDraftResponse,
  } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { submissionOriginLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import Link from "@/ui/content/Link.svelte";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import SaveStatus from "@/ui/feedback/SaveStatus.svelte";
  import type { SaveState } from "@/ui/feedback/save-state";
  import Layout from "@/ui/layout/Layout.svelte";
  import ConfirmDialog from "@/ui/patterns/ConfirmDialog.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import StickyBar from "@/ui/patterns/StickyBar.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import DraftAttachments from "./DraftAttachments.svelte";
  import DraftEditChanges from "./DraftEditChanges.svelte";
  import EditSchematics from "./EditSchematics.svelte";
  import DraftCategory from "./DraftCategory.svelte";
  import DraftField from "./DraftField.svelte";
  import DraftPreview from "./DraftPreview.svelte";
  import DraftRecords from "./DraftRecords.svelte";
  import DraftCompatibility from "./DraftCompatibility.svelte";
  import DraftTags from "./DraftTags.svelte";
  import DraftTimings from "./DraftTimings.svelte";
  import { DraftActions } from "./draft-actions.svelte";
  import { DraftAnswers } from "./draft-answers.svelte";
  import { formCards } from "./draft-layout";
  import {
    DraftForm,
    FILES_ANCHOR,
    WEB_CAPABILITIES,
    fieldAnchor,
    readStrings,
    cardAnchor,
    type DraftField as Field,
    type OptionSets,
  } from "./draft-form";
  import DraftChecklist from "./DraftChecklist.svelte";
  import { compatibilityConflicts, validateDraft } from "./draft-validation";
  import { EditChanges } from "./edit-changes.svelte";
  import type { EditTarget } from "./edit-target";
  import { OPENING_AXES, readAxis, readExpansion, type Opening } from "./expansion";
  import { publicLookups } from "./public-lookups";
  import { SchematicSuggestions } from "./schematic-suggestions.svelte";
  import { DraftSync, draftTransport, type DraftSnapshot, type SyncStatus } from "./draft-sync";

  /**
   * The draft editor: the schematic and media, then the form's sections in the manifest's
   * order, with autosave, and beside them the build page and records the saved answers make.
   * On a narrow screen the preview takes the form's place behind an Edit/Preview toggle. A bar
   * that stays in view shows the save state, the count of required answers and the submit
   * button; what still blocks submitting is listed after the form. An edit draft (`edit` set)
   * shows its file and answer changes instead of records.
   *
   * `records` and `preview` are server-rendered `data-swap` regions, which `DraftRecords` and
   * `DraftPreview` refresh as answers are saved.
   *
   * An `unsaved` edit draft exists only in this page until the first change, upload or submit
   * saves it; the address then becomes the draft's.
   */
  type Props = {
    baseUrl: string;
    draft: StoredDraftResponse;
    unsaved?: boolean;
    manifest: FormManifestResponse;
    options: OptionSets;
    categoryLabel: string;
    edit?: EditTarget;
    files?: { schematics: DraftSchematicResponse[]; media: DraftMediaListResponse };
    records?: Snippet;
    recordsUrl?: string;
    preview?: Snippet;
    /** The catalogue title the saved answers generate, as the page loaded it. */
    generatedTitle?: string;
  };
  let {
    baseUrl,
    draft,
    unsaved = false,
    manifest,
    options,
    categoryLabel,
    edit,
    files,
    records,
    recordsUrl,
    preview,
    generatedTitle,
  }: Props = $props();

  const SCHEMATIC_RIGHTS = new Set([
    "schematic_visibility",
    "schematic_license",
    "rights_attestation",
  ]);

  /** Width in pixels from which the preview sits beside the form; Tailwind's `@5xl`. */
  const WIDE_EDITOR = 1024;

  // Saving replaces the address but not the page, so the editor tracks the draft from here.
  const opened = untrack(() => ({ draft, unsaved }));
  const form = untrack(() => new DraftForm(manifest, draft, options));
  const api = untrack(() => new BrowserApi(baseUrl));
  let draftId = $state(opened.draft.id);
  let saved = $state(!opened.unsaved);
  const sync = new DraftSync(opened.draft, {
    transport: draftTransport(
      api,
      opened.unsaved
        ? {
            origin: "web",
            category: opened.draft.category,
            source_build_id: opened.draft.source_build_id,
            client_capabilities: WEB_CAPABILITIES,
          }
        : undefined,
    ),
    unsaved: opened.unsaved,
    onChange: (next) => (snapshot = next),
    onSaved: (next) => {
      draftId = next.id;
      saved = true;
      history.replaceState(history.state, "", draftRoute({ id: next.id }).href());
    },
    storage: typeof sessionStorage === "undefined" ? null : sessionStorage,
  });
  let snapshot = $state<DraftSnapshot>(sync.snapshot);
  onMount(() => sync.connect(window));

  const answers = new DraftAnswers({
    form,
    sync,
    snapshot: () => snapshot,
    editions: () => conflicts.selectedEditions,
    error: (field): string | undefined => fieldError(field),
    onEdit: (field) => draftActions.clearIssues(field.id),
  });
  let view = $state<"edit" | "preview">("edit");
  let attachments = $state<DraftAttachments>();
  const changes = untrack(() => edit && new EditChanges(edit, baseUrl));
  const draftActions = new DraftActions({
    api,
    sync,
    changes,
    attachments: () => attachments,
    blocked: (): boolean => held,
    // What stopped the submission is explained beside the form, which the preview can hide.
    onStopped: () => (view = "edit"),
  });

  onMount(() => changes?.restore(draftId));
  $effect(() => changes?.keep(draftId));

  const owner = $derived(draft.viewer.role !== "editor");
  const readonly = $derived(!draft.viewer.can_edit || draftActions.submitting);
  const values = $derived(snapshot.values);
  const additions = $derived(attachments?.selection());
  // Only a draft with a schematic is asked how to share it.
  const sharesSchematic = $derived(
    additions !== undefined
      ? additions.schematics.length > 0
      : (files?.schematics ?? []).some((item) => !item.discarded),
  );
  const visible = (field: Field) =>
    form.visible(field, values) && (sharesSchematic || !SCHEMATIC_RIGHTS.has(field.id));
  const visibleFields = $derived(
    form.sections.flatMap((section) => section.fields.filter(visible)),
  );
  // Companions render inside their owner's control.
  const shownFields = $derived(visibleFields.filter((field) => !form.companion(field)));
  /**
   * The detail fields that are open; the others show as their toggle button alone. One with a
   * problem stays open.
   */
  const openDetails = new SvelteSet<string>();
  const links = $derived(files ? shownFields.filter((field) => field.id === "links") : []);
  const publishing = $derived(
    files ? shownFields.filter((field) => SCHEMATIC_RIGHTS.has(field.id)) : [],
  );
  const cards = $derived(
    formCards(
      form,
      categoryLabel,
      shownFields.filter((field) => !publishing.includes(field) && !links.includes(field)),
    ),
  );
  function issue(field: Field) {
    return (
      fieldError(field) !== undefined ||
      answers.unsaved.has(field.id) ||
      snapshot.conflicts.has(field.id)
    );
  }

  async function focusField(id: string) {
    view = "edit";
    const field = shownFields.find((item) => fieldAnchor(item.id) === id);
    if (field) openDetails.add(field.id);
    await tick();
    const target = document.getElementById(id);
    target?.scrollIntoView({ block: "center" });
    (target?.querySelector<HTMLElement>("input, select, textarea, button") ?? target)?.focus({
      preventScroll: true,
    });
  }
  const unresolved = $derived(draft.unresolved_fields ?? []);
  const conflicts = $derived(
    compatibilityConflicts(form, values, visibleFields, edit?.testedReleases),
  );
  const { blockers, held, fieldError } = $derived(
    validateDraft({
      form,
      fields: shownFields,
      snapshot,
      local: answers.unsaved,
      attempted: draftActions.attempted,
      attemptIssues: draftActions.issues,
      unresolved,
      compatibilityIssues: conflicts.compatibilityIssues,
    }),
  );

  const measured = $derived(
    (["opening_width", "opening_height", "opening_depth"] as const).map((id) => {
      const size = values[id];
      return typeof size === "number" && Number.isInteger(size) && size > 0 ? size : null;
    }) as Opening,
  );
  const restrictions = form.field("restrictions");
  /** The restrictions the question about a door's sizes sets, which the picker leaves out. */
  const tiers =
    restrictions && form.field("door_form")
      ? form.options(restrictions).filter((option) => option.door_form != null)
      : [];
  const isTier = (tag: string) => tiers.some((option) => option.value === tag);
  const [tierTags, pickedTags] = $derived(partition(readStrings(values.restrictions), isTier));
  const lookups = publicLookups(api, opened.draft.source_build_id);
  const expansion = {
    get measured() {
      return measured;
    },
    get unbounded() {
      const document = readExpansion(values.door_expansion);
      return OPENING_AXES.some((axis) => {
        const size = readAxis(document, axis);
        return size.kind === "adjustable" && size.maximum_kind === "unbounded";
      });
    },
    tiers,
    get tags() {
      return tierTags;
    },
    ontags: (next: string[]) => {
      if (restrictions) answers.edit(restrictions, [...pickedTags, ...next], "now");
    },
    review: lookups.reviewExpansion,
  };

  function approximate(field: Field) {
    const flag = form.companionOf(field.approximate_field);
    return (
      flag && {
        checked: answers.value(flag) === true,
        onchange: (checked: boolean) => answers.edit(flag, checked || null, "now"),
      }
    );
  }

  function proposals(field: Field) {
    const names = form.companionOf(field.proposals_field);
    return (
      names && {
        names: readStrings(answers.value(names)),
        onchange: (next: string[]) => answers.edit(names, next, "now"),
      }
    );
  }

  // Answers the draft came with and fields staff asked about start open.
  untrack(() => {
    for (const field of shownFields)
      if (
        (field.detail || field.control === "duration") &&
        (form.display(field, answers.value(field)) !== null ||
          edit?.requested?.fields[field.id] !== undefined)
      )
        openDetails.add(field.id);
  });
  // A field opened by its problem stays open while the reader fixes it.
  $effect(() => {
    for (const field of shownFields) if (issue(field)) openDetails.add(field.id);
  });

  const suggestions = new SchematicSuggestions(answers, visible);
  const measuredFields = $derived(shownFields.filter((field) => suggestions.filled(field)));

  /** The saved revision, or null while answers are unsent. */
  const savedRevision = $derived(snapshot.status === "saved" ? sync.revision : null);
  const saveStates = {
    saved: "saved",
    pending: "dirty",
    saving: "saving",
    offline: "offline",
    error: "error",
    conflict: "conflict",
  } as const satisfies Record<SyncStatus, SaveState>;
  const saveState = $derived<SaveState>(
    !answers.touched && snapshot.status === "saved" ? "idle" : saveStates[snapshot.status],
  );
  const required = $derived(
    (snapshot.progress?.sections ?? []).reduce(
      (total, section) => ({
        filled: total.filled + section.filled,
        required: total.required + section.required,
      }),
      { filled: 0, required: 0 },
    ),
  );
  const submitLabel = $derived(
    edit?.pending === true
      ? m.draftSaveBuild()
      : edit !== undefined
        ? {
            direct: m.draftPublishChanges,
            field_dependent: m.draftSaveChanges,
            propose: m.draftProposeChanges,
            unavailable: m.draftProposeChanges,
          }[edit.mode]()
        : m.draftSubmit(),
  );

  /** The editor's width; wide enough, the preview sits beside the form instead of behind a toggle. */
  let width = $state(0);
  const wide = $derived(width >= WIDE_EDITOR);
  /** Changes to the draft's files, which the preview shows but its revision doesn't count. */
  let fileChanges = $state(0);

  /** Uploads change what the preview shows and which answers are required. */
  function filesChanged(): void {
    fileChanges += 1;
    draftActions.issues = draftActions.issues.filter(
      (issue) => form.target(issue) !== FILES_ANCHOR,
    );
    // A failed reload is made up for by the next save.
    void sync.refresh().catch(() => undefined);
  }
  const newSchematics = $derived((additions?.schematics.length ?? 0) > 0);
  const megabytes = (bytes: number) => Math.floor(bytes / (1024 * 1024));
  function togglePublished(id: string) {
    changes?.toggleMedia(id);
    if (!saved)
      void sync.save().catch((error: unknown) => {
        draftActions.failure = errorMessage(ApiError.from(error));
      });
  }
  const present = (text: string | undefined) => (text?.trim() === "" ? undefined : text?.trim());
  let generated = $state(untrack(() => present(generatedTitle)));
  const name = $derived(
    typeof values.display_name === "string" ? present(values.display_name) : undefined,
  );
  const title = $derived(
    edit
      ? m.draftEditingTitle({ build: edit.name })
      : (name ?? generated ?? m.draftUntitled({ category: categoryLabel })),
  );
  // A chosen name is shown next to the generated title, which then takes the eyebrow. A new
  // draft's generated title is just the category, which isn't worth saying twice.
  const eyebrow = $derived.by(() => {
    const above =
      !edit && name !== undefined && generated !== undefined ? generated : categoryLabel;
    return above === title ||
      (above === categoryLabel && draft.predecessor_id == null && manifest.categories.length > 1)
      ? undefined
      : above;
  });
  const expiresAt = $derived(draft.expires_at);
  const expiresSoon = $derived(
    expiresAt !== null && Date.parse(expiresAt) - Date.now() < 24 * 60 * 60 * 1000,
  );
</script>

<!-- The page measures itself, so the preview's place follows the space the editor has. -->
<div class="@container" bind:clientWidth={width}>
  <Layout pattern="stack" gap="md">
    <PageHeader {title} {eyebrow} pinActions>
      {#snippet meta()}
        <Layout pattern="cluster">
          {#if draft.predecessor_id == null && draft.viewer.can_edit && edit?.fixedCategory !== true}
            <DraftCategory
              {api}
              {draft}
              {manifest}
              {options}
              {form}
              {values}
              {sync}
              disabled={readonly}
              onchanging={() => draftActions.finishRemovals()}
            />
          {/if}
          {#if draft.origin !== "web"}<Badge>{submissionOriginLabel(draft.origin)}</Badge>{/if}
          {#if draft.viewer.role === "editor"}<Badge tone="info">{m.draftSharedWithYou()}</Badge
            >{/if}
        </Layout>
      {/snippet}
      {#snippet actions()}
        {#if edit}
          <IconButton
            href={edit.href}
            icon={ExternalLink}
            variant="quiet"
            label={m.draftViewBuild()}
          />
        {:else if saved && draft.viewer.role === "owner" && draft.viewer.can_edit}
          <DraftSharing {api} {draftId} />
          <IconButton
            variant="quiet"
            icon={Copy}
            label={m.draftDuplicate()}
            title={m.draftDuplicateHelp()}
            pending={draftActions.duplicating}
            onclick={() => void draftActions.duplicate()}
          />
        {/if}
        {#if saved && draft.viewer.can_discard}
          <ConfirmDialog
            title={m.draftDeleteNamed({ name: edit?.name ?? title })}
            consequences={edit ? [m.draftPublishedSafe()] : []}
            fallbackHref={myBuildsRoute.href({
              query: { confirm: draftId },
              fragment: `draft-${draftId}`,
            })}
            description={m.draftDiscardDescription()}
            confirmLabel={m.draftDelete()}
            cancelLabel={m.draftKeep()}
            closeLabel={m.draftClose()}
            pendingLabel={m.draftDiscarding()}
            error={draftActions.discardFailure}
            trigger={{ label: m.draftDelete(), icon: Trash, iconOnly: true, variant: "quiet" }}
            onConfirm={() => draftActions.discard()}
          />
        {/if}
      {/snippet}
    </PageHeader>

    {#if snapshot.restored}
      <Notice role="status">{m.draftRestored()}</Notice>
    {/if}
    {#if !draft.viewer.can_edit}
      <Notice>{m.draftReadOnly()}</Notice>
    {/if}
    {#if draftActions.duplicateFailure !== null}
      <Notice tone="danger" role="alert">{draftActions.duplicateFailure}</Notice>
    {/if}
    {#if edit?.requested}
      <Notice tone="warning" title={m.draftChangesRequested()}>
        <Layout pattern="stack" gap="sm">
          <Text>{m.draftChangesRequestedHint()}</Text>
          <BulletList items={edit.requested.reasons} />
          {#if edit.requested.message}
            <Text class="whitespace-pre-line">{edit.requested.message}</Text>
          {/if}
        </Layout>
      </Notice>
    {/if}
    {#if expiresSoon && expiresAt !== null}
      <Notice tone="warning">{m.draftExpiresSoon({ date: new Date(expiresAt) })}</Notice>
    {/if}
    {#if draft.inferred}
      <Notice title={m.draftInferredTitle()}>
        <Layout pattern="stack" gap="sm">
          <Text>{m.draftInferredBody()}</Text>
          {#each draft.source_messages ?? [] as message, index (index)}
            {#if message.content}<Text tone="muted">{message.content}</Text>{/if}
            {#if message.url}<Link href={message.url}>{m.draftInferredSource()}</Link>{/if}
          {/each}
        </Layout>
      </Notice>
    {/if}

    <!-- Stays in view, so saving, progress and submitting are never a scroll away. -->
    <StickyBar fullBleed>
      {#snippet start()}
        <div class="@5xl:hidden">
          <SegmentedControl
            compact
            mode="radio"
            name="draft-view"
            label={m.draftView()}
            items={[
              { label: m.draftViewEdit(), value: "edit", icon: Pencil },
              { label: m.draftViewPreview(), value: "preview", icon: Eye },
            ]}
            bind:value={view}
            onchange={(next) => {
              if (next === "preview") void sync.flush();
            }}
          />
        </div>
      {/snippet}
      {#snippet end()}
        {#if draft.viewer.can_edit && (saved || saveState !== "idle")}
          <SaveStatus
            compact
            state={saveState === "idle" ? "saved" : saveState}
            labels={{
              idle: m.draftSaveSaved(),
              dirty: m.draftSaveDirty(),
              saving: m.commonSaving(),
              saved: m.draftSaveSaved(),
              offline: m.draftSaveOffline(),
              error: m.draftSaveError(),
              conflict: m.draftSaveConflict(),
              retry: m.draftSaveRetry(),
            }}
            onRetry={() => void sync.flush()}
          />
        {/if}
        {#if required.required > 0 || blockers.length > 0}
          {@const label = m.draftRequiredProgress({
            filled: required.filled,
            required: required.required,
          })}
          <Popover
            panel="compact"
            align="end"
            trigger={{
              label:
                required.required > 0 ? m.draftProgressShort(required) : m.draftChecklistTitle(),
              name: required.required > 0 ? label : undefined,
              icon: ChevronDown,
              size: "sm",
              variant: "quiet",
            }}
          >
            <Layout gap="2xs">
              {#if required.required}<Text weight="semibold">{label}</Text>{/if}
              {#each blockers as blocker, i (i)}
                <Link
                  href={`#${blocker.fieldId}`}
                  onclick={(event) => {
                    event.preventDefault();
                    event.currentTarget.closest<HTMLElement>("[popover]")?.hidePopover();
                    void focusField(blocker.fieldId);
                  }}>{blocker.checklist ?? blocker.message}</Link
                >
              {/each}
            </Layout>
          </Popover>
        {/if}
        {#if owner && draft.viewer.can_edit}
          <Button
            variant="primary"
            size="sm"
            pending={draftActions.submitting}
            onclick={() => void draftActions.submit()}
          >
            {submitLabel}
          </Button>
        {/if}
      {/snippet}
    </StickyBar>

    <SplitLayout
      sidebarLabel={m.draftViewPreview()}
      side="end"
      even
      sticky="under-bar"
      collapse="swap"
      shown={view === "edit" ? "content" : "sidebar"}
    >
      {#snippet sidebar()}
        <!-- Beside the form, each answer's effect on the build page and its records stays in view. -->
        <Layout pattern="stack" gap="lg">
          {#if !edit}
            <DraftRecords
              url={recordsUrl}
              revision={savedRevision}
              initialRevision={draft.revision}
              ontitle={(next) => (generated = present(next))}>{@render records?.()}</DraftRecords
            >
          {/if}
          <DraftPreview
            {draftId}
            {saved}
            shown={wide || view === "preview"}
            revision={savedRevision}
            removed={changes?.removedMedia ?? []}
            files={fileChanges}>{@render preview?.()}</DraftPreview
          >
        </Layout>
      {/snippet}
      <Layout pattern="stack" gap="xl">
        {#if files}
          {@const limits = files.media.limits}
          <Section id={FILES_ANCHOR} title={m.draftFilesTitle()} panel>
            {#snippet info()}
              <InfoTip label={m.draftFormats()}>
                <span class="grid">
                  <span
                    >{m.draftSchematicLimit({ size: megabytes(limits.max_schematic_bytes) })}</span
                  >
                  <span
                    >{m.draftMediaLimits({
                      images: limits.max_images,
                      videos: limits.max_videos,
                      imageMegabytes: megabytes(limits.max_image_bytes),
                      videoMegabytes: megabytes(limits.max_video_bytes),
                      totalMegabytes: megabytes(limits.max_source_bytes),
                    })}</span
                  >
                </span>
              </InfoTip>
            {/snippet}
            {#if changes}
              <EditSchematics {changes} adding={newSchematics} {owner} disabled={readonly} />
            {/if}
            <DraftAttachments
              bind:this={attachments}
              published={changes?.media.map((item) => ({ ...item, removable: owner }))}
              onpublished={togglePublished}
              {baseUrl}
              {draftId}
              save={() => sync.save()}
              editable={!readonly}
              schematics={files.schematics}
              media={files.media}
              describe={(suggestion, review) => suggestions.describe(suggestion, review)}
              onapply={(items) => suggestions.apply(items)}
              onmeasured={(items) => {
                if (draft.viewer.can_edit) suggestions.fill(items);
              }}
              onfiles={filesChanged}
            />
            {#if measuredFields.length > 0}
              <Notice role="status" title={m.draftMeasuredTitle()}>
                <Text>{formatList(measuredFields.map((field) => field.label))}</Text>
                {#if measuredFields.some((field) => field.id === "restrictions")}
                  <Text>{m.draftRestrictionInventory()}</Text>
                {/if}
                {#snippet actions()}
                  <Button
                    size="sm"
                    disabled={readonly}
                    onclick={() => suggestions.undo(visibleFields)}>{m.draftMeasuredUndo()}</Button
                  >
                {/snippet}
              </Notice>
            {/if}
            {@render fieldRows(publishing)}
            {@render fieldRows(links)}
          </Section>
        {/if}
        {#each cards as card (card.id)}
          <Section id={cardAnchor(card.id)} title={card.title} panel>
            <Layout pattern="stack">
              {@render fieldRows(card.first)}
              {#each card.sizes as fields (fields[0]?.id)}
                <Dimensions {fields} category={draft.category} {values} cell={fieldCell} />
              {/each}
              {@render fieldRows(card.after)}
              <DraftTimings
                rows={card.timings}
                more={card.more}
                category={draft.category}
                {openDetails}
                {issue}
                {fieldCell}
              />
            </Layout>
          </Section>
        {/each}

        {#if edit && changes}
          <DraftEditChanges
            name={edit.name}
            category={edit.category}
            answers={form.changes(draft.source_answers ?? {}, values)}
            {changes}
            {additions}
            canComment={owner && draft.viewer.can_edit}
            {readonly}
          />
        {/if}
        <DraftChecklist
          viewer={draft.viewer}
          mode={edit?.mode}
          pending={edit?.pending}
          {blockers}
          attempted={draftActions.attempted}
          summaryKey={draftActions.stops}
          failure={draftActions.failure}
          stale={draftActions.stale}
          rebase={() => draftActions.rebase()}
        />
      </Layout>
    </SplitLayout>
  </Layout>
</div>

{#snippet fieldRows(fields: Field[])}
  {#each fields as field (field.id)}
    {@render fieldCell(field)}
  {/each}
{/snippet}

{#snippet fieldCell(field: Field, tabled = false, axis?: string, calculated?: string)}
  <div id={fieldAnchor(field.id)} tabindex="-1" onfocusout={() => void sync.flush()}>
    <Layout pattern="stack" gap="xs">
      {#if field.id === "community_tags"}
        <DraftTags {answers} {field} disabled={readonly} />
      {:else if field.control === "compatibility"}
        <DraftCompatibility
          {answers}
          {field}
          {conflicts}
          submitting={edit === undefined}
          reportsHref={edit && `${edit.href.replace(/#.*$/, "")}#versions`}
          disabled={readonly}
        />
      {:else}
        {@const restricts = field === restrictions}
        <DraftField
          {baseUrl}
          {form}
          {field}
          {tabled}
          {axis}
          {calculated}
          measured={suggestions.filled(field)}
          value={restricts ? pickedTags : answers.value(field)}
          choices={answers.available(field).filter((option) => !restricts || !isTier(option.value))}
          error={fieldError(field)}
          disabled={readonly}
          onedit={(value, when) =>
            answers.edit(field, restricts ? [...tierTags, ...readStrings(value)] : value, when)}
          onerror={(message) => answers.reject(field, message)}
          approximate={approximate(field)}
          proposals={proposals(field)}
          {expansion}
          builds={lookups.builds}
        />
      {/if}
      {#each [field, ...form.companions(field)] as item (item.id)}
        {#if edit?.requested?.fields[item.id]}
          <Notice tone="warning">{edit.requested.fields[item.id]}</Notice>
        {/if}
      {/each}
      {#each [field, ...form.companions(field)] as item (item.id)}
        {#if snapshot.conflicts.has(item.id)}
          <Notice
            tone="warning"
            title={item === field
              ? m.draftConflictTitle()
              : m.draftConflictField({ field: item.label })}
          >
            <Text>
              {m.draftConflictTheirs({
                value: form.display(item, values[item.id]) ?? m.draftEmpty(),
              })}
            </Text>
            {#snippet actions()}
              <Button size="sm" onclick={() => sync.resolve(item.id, "mine")}>
                {m.draftConflictMine()}
              </Button>
              <Button size="sm" variant="quiet" onclick={() => sync.resolve(item.id, "theirs")}>
                {m.draftConflictUseTheirs()}
              </Button>
            {/snippet}
          </Notice>
        {/if}
      {/each}
    </Layout>
  </div>
{/snippet}
