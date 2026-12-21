<script lang="ts">
  import { draftPreviewRoute, draftRoute, myBuildsRoute } from "@/navigation/builds";
  import Eye from "@lucide/svelte/icons/eye";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Plus from "@lucide/svelte/icons/plus";
  import { isEqual } from "es-toolkit";
  import { onMount, tick, untrack, type Snippet } from "svelte";
  import { SvelteMap, SvelteSet } from "svelte/reactivity";
  import { ApiError } from "@/api-client/api-error";
  import { BrowserApi, errorMessage } from "@/api-client/mutation";
  import { unwrap } from "@/api-client/api-error";
  import {
    buildsReviewDoorExpansion,
    buildsList,
    buildsGet,
    submissionDraftDelete,
    submissionDraftRebase,
    submissionFinalizationStart,
  } from "@/generated/sdk.gen";
  import type {
    DoorParameterization,
    DraftSubmitRequest,
    PublicBuildSummary,
    SubmissionSchematicLicense,
    SubmissionSchematicVisibility,
    DraftMediaListResponse,
    DraftSchematicResponse,
    FormManifestResponse,
    SchematicFieldSuggestion,
    StoredDraftResponse,
    SubmissionAttentionIssueResponse,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { submissionOriginLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import SaveStatus from "@/ui/feedback/SaveStatus.svelte";
  import Spinner from "@/ui/feedback/Spinner.svelte";
  import type { SaveState } from "@/ui/feedback/save-state";
  import type { ComboboxOption } from "@/ui/forms/field";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import FieldTable from "@/ui/forms/FieldTable.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { swapRegion } from "@/ui/lib/page-swap";
  import ConfirmDialog from "@/ui/patterns/ConfirmDialog.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import StickyBar from "@/ui/patterns/StickyBar.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import DraftAttachments, { type AttachmentSelection } from "./DraftAttachments.svelte";
  import SchematicSharingField from "./SchematicSharingField.svelte";
  import DraftEditChanges from "./DraftEditChanges.svelte";
  import { KEEP, editFileSelection, type SharingPlan } from "./schematic-sharing";
  import DraftField from "./DraftField.svelte";
  import {
    DraftForm,
    FILES_ANCHOR,
    WEB_CAPABILITIES,
    fieldAnchor,
    readStrings,
    sectionAnchor,
    MOVEMENTS,
    timingTable,
    type DraftField as Field,
    type TimingRow,
    type FieldValue,
    type OptionSets,
  } from "./draft-form";
  import DraftChecklist from "./DraftChecklist.svelte";
  import { compatibilityConflicts, validateDraft } from "./draft-validation";
  import type { EditTarget } from "./edit-target";
  import type { Opening } from "./expansion";
  import { finalizedPath } from "./finalization";
  import { DraftSync, draftTransport, type DraftSnapshot, type SyncStatus } from "./draft-sync";

  /**
   * The draft editor: the schematic and media, then the form's sections in the manifest's
   * order, with autosave, and beside them the build page and records the saved answers make.
   * On a narrow screen the preview takes the form's place behind an Edit/Preview toggle. A bar
   * that stays in view shows the save state, the count of required answers and the submit
   * button; what still blocks submitting is listed after the form. An edit draft (`edit` set)
   * shows its file and answer changes instead of records.
   *
   * `records` and `preview` are server-rendered `data-swap` regions, fetched again from
   * `recordsUrl` and the draft's preview route after each save while they are in view. The
   * records region also carries the title generated from the saved answers.
   *
   * An `unsaved` edit draft exists only in this page until the first change, upload or submit
   * saves it; the address then becomes the draft's.
   *
   * Submitting saves pending edits first and checks the server's count of missing answers,
   * then starts finalization and follows its result: to the submission or the build, or back
   * to this page, which then shows the finalization progress.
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

  /** Width in pixels from which the preview sits beside the form; Tailwind's `@5xl`. */
  const WIDE_EDITOR = 1024;

  const form = new DraftForm(manifest, draft, options);
  const api = new BrowserApi(baseUrl);
  // Saving replaces the address but not the page, so the editor tracks the draft from here.
  const opened = untrack(() => ({ id: draft.id, unsaved }));
  let draftId = $state(opened.id);
  let saved = $state(!opened.unsaved);
  const sync = new DraftSync(draft, {
    transport: draftTransport(
      api,
      opened.unsaved
        ? {
            origin: "web",
            category: draft.category,
            source_build_id: draft.source_build_id,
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
  let touched = $state(false);
  onMount(() => sync.connect(window));

  /** Parse and bound errors that keep a typed value out of the draft. */
  const local = new SvelteMap<string, string>();
  let attempted = $state(false);
  let attemptIssues = $state<SubmissionAttentionIssueResponse[]>([]);
  let failure = $state<string | null>(null);
  let stale = $state(false);
  let submitting = $state(false);
  let summaryKey = $state(0);

  const owner = draft.viewer.role !== "editor";
  const readonly = $derived(!draft.viewer.can_edit || submitting);
  const values = $derived(snapshot.values);
  const visible = (field: Field) => form.visible(field, values);
  // Companions render inside their owner's control.
  const shownFields = $derived(
    form.sections.flatMap((section) =>
      section.fields.filter((field) => visible(field) && !form.companion(field)),
    ),
  );
  /** Detail fields opened with their "Add" button, which stay open once answered or not. */
  const revealed = new SvelteSet<string>();
  // Durations go in a table. A detail field most submitters skip is an "Add" button until it
  // has an answer or a problem, or the reader opens it.
  const sections = $derived(
    form.sections
      .map((section) => {
        const { rows, rest } = timingTable(
          section.fields.filter((field) => shownFields.includes(field)),
        );
        const open = (field: Field) => !field.detail || revealed.has(field.id) || noticed(field);
        return {
          ...section,
          timings: rows,
          fields: rest.filter(open),
          more: rest.filter((field) => !open(field)),
        };
      })
      .filter(
        (section) => section.timings.length + section.fields.length + section.more.length > 0,
      ),
  );
  // Sharing the schematic is decided beside it, and patterns share the tags' card.
  const publishing = $derived(
    files ? sections.find((section) => section.id === "publishing") : undefined,
  );
  const cards = $derived.by(() => {
    const patterns = sections.find((section) => section.id === "patterns");
    const tags = sections.find((section) => section.id === "tags");
    return sections.flatMap((section) => {
      if (section === publishing || (section === patterns && tags)) return [];
      if (section !== tags || !patterns) return [section];
      return [
        {
          ...tags,
          title: m.draftTagsTitle(),
          fields: [...patterns.fields, ...tags.fields],
          more: [...patterns.more, ...tags.more],
        },
      ];
    });
  });
  const movementLabels = {
    opening: m.draftTimingOpening,
    closing: m.draftTimingClosing,
    extension: m.draftTimingExtension,
    retraction: m.draftTimingRetraction,
  } satisfies Record<TimingRow["cells"][number]["movement"], () => string>;
  const kindLabels = {
    total: m.draftTimingTotal,
    visible: m.draftTimingVisible,
    reset: m.draftTimingReset,
  } satisfies Record<TimingRow["kind"], () => string>;
  /** Show a detail field its "Add" button stood for, and move focus into it. */
  async function reveal(field: Field): Promise<void> {
    revealed.add(field.id);
    await tick();
    document
      .getElementById(fieldAnchor(field.id))
      ?.querySelector<HTMLElement>("input, select, textarea, button")
      ?.focus();
  }
  const unresolved = draft.unresolved_fields ?? [];
  const { selectedEditions, compatibilityIssues, reportConflicts, corrections } = $derived(
    compatibilityConflicts(form, values, shownFields, edit?.testedReleases),
  );
  const { blockers, fieldError } = $derived(
    validateDraft({
      form,
      snapshot,
      local,
      attempted,
      attemptIssues,
      unresolved,
      compatibilityIssues,
    }),
  );

  function removeConflictingTags() {
    for (const { field, value } of corrections) editField(field, value, "now");
  }

  const measured = $derived(
    (["opening_width", "opening_height", "opening_depth"] as const).map((id) => {
      const size = values[id];
      return typeof size === "number" && Number.isInteger(size) && size > 0 ? size : null;
    }) as Opening,
  );
  // Without cookies: the review is anonymous, and a cookie would make it need a CSRF token.
  const expansion = {
    get measured() {
      return measured;
    },
    review: async (doc: DoorParameterization, opening: Opening) =>
      unwrap(
        await buildsReviewDoorExpansion({
          client: api.client,
          credentials: "omit",
          body: { expansion: doc, opening },
        }),
      ),
  };
  // The catalogue is public, so searching it needs no cookie, as with the expansion review.
  const buildChoice = (build: PublicBuildSummary): ComboboxOption => ({
    value: String(build.id),
    label: m.draftBuildChoice({
      name: build.given_name ?? build.catalogue_name.inline,
      id: build.id,
    }),
  });
  const builds = {
    search: async (query: string, signal: AbortSignal) =>
      unwrap(
        await buildsList({
          client: api.client,
          credentials: "omit",
          signal,
          query: { q: query, page_size: 10 },
        }),
      ).items.flatMap((build) => (build.id === draft.source_build_id ? [] : [buildChoice(build)])),
    describe: async (id: number) =>
      buildChoice(
        unwrap(
          await buildsGet({ client: api.client, credentials: "omit", path: { build_id: id } }),
        ),
      ),
  };
  /**
   * Fields in a section, with runs of number fields grouped so a size reads as one row, and
   * timings paired so opening and closing sit side by side.
   */
  function rows(fields: Field[]): Field[][] {
    const grouped: Field[][] = [];
    for (const field of fields) {
      const last = grouped.at(-1);
      const kind = last?.[0]?.control;
      if (
        last &&
        kind === field.control &&
        (kind === "number" || (kind === "duration" && last.length < 2))
      )
        last.push(field);
      else grouped.push([field]);
    }
    return grouped;
  }

  function editField(field: Field, value: FieldValue | null, when: "idle" | "now"): void {
    touched = true;
    attemptIssues = attemptIssues.filter((issue) => issue.field_id !== field.id);
    sync.edit(
      value == null
        ? { field_id: field.id, kind: "unset" }
        : { field_id: field.id, kind: "set", value },
      when,
    );
  }

  function approximate(field: Field) {
    const flag = form.companionOf(field.approximate_field);
    return (
      flag && {
        checked: form.value(flag, values) === true,
        onchange: (checked: boolean) => editField(flag, checked || null, "now"),
      }
    );
  }

  function proposals(field: Field) {
    const names = form.companionOf(field.proposals_field);
    return (
      names && {
        names: readStrings(form.value(names, values)),
        onchange: (next: string[]) => editField(names, next.length > 0 ? next : null, "now"),
      }
    );
  }

  /** Whether a detail field holds an answer or a problem, so its disclosure starts open. */
  const noticed = (field: Field) =>
    form.display(field, form.value(field, values)) !== null ||
    fieldError(field) !== undefined ||
    edit?.requested?.fields[field.id] !== undefined;

  function setLocalError(field: Field, message: string | null): void {
    if (message === null) local.delete(field.id);
    else {
      local.set(field.id, message);
      // A release under construction is separate from the last applied declaration.
      if (field.control !== "compatibility") sync.revert(field.id);
    }
  }

  function describe(suggestion: SchematicFieldSuggestion, review = false) {
    const field = form.field(suggestion.field_id);
    if (!field || !visible(field)) return null;
    const current = form.value(field, values);
    if (
      !review &&
      (isEqual(current, suggestion.value) ||
        (field.control === "multi_choice" && readStrings(current).length > 0))
    )
      return null;
    const value = form.display(field, suggestion.value);
    return value === null ? null : { label: field.label, value };
  }

  function applySuggestions(suggestions: SchematicFieldSuggestion[]): void {
    for (const suggestion of suggestions) {
      const field = form.field(suggestion.field_id);
      if (field) editField(field, suggestion.value, "now");
    }
  }

  const saveStates = {
    saved: "saved",
    pending: "dirty",
    saving: "saving",
    offline: "offline",
    error: "error",
    conflict: "conflict",
  } as const satisfies Record<SyncStatus, SaveState>;
  const saveState = $derived<SaveState>(
    !touched && snapshot.status === "saved" ? "idle" : saveStates[snapshot.status],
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
    edit !== undefined
      ? {
          direct: m.draftPublishChanges,
          field_dependent: m.draftSaveChanges,
          propose: m.draftProposeChanges,
          unavailable: m.draftProposeChanges,
        }[edit.mode]()
      : m.draftSubmit(),
  );

  let view = $state<"edit" | "preview">("edit");
  /** The editor's width; wide enough, the preview sits beside the form instead of behind a toggle. */
  let width = $state(0);
  const wide = $derived(width >= WIDE_EDITOR);
  const previewShown = $derived(saved && (wide || view === "preview"));
  let previewState = $state<"empty" | "loading" | "ready" | "failed">("empty");
  let previewRevision = -1;
  let previewRequest: AbortController | undefined;
  // The build page follows each saved revision while it is in view, like the records.
  $effect(() => {
    if (!previewShown || snapshot.status !== "saved" || sync.revision === previewRevision) return;
    previewRevision = sync.revision;
    previewRequest?.abort();
    const request = new AbortController();
    previewRequest = request;
    if (previewState !== "ready") previewState = "loading";
    void swapRegion(draftPreviewRoute({ id: draftId }).href(), "preview", request.signal).then(
      (region) => {
        if (request.signal.aborted) return;
        if (region !== null) previewState = "ready";
        else if (previewState !== "ready") previewState = "failed";
      },
    );
  });

  let comment = $state("");
  let removedMedia = $state<string[]>([]);
  const plans = $state<Record<number, SharingPlan>>({});
  let sharing = $state<SubmissionSchematicVisibility>("reviewer_only");
  let license = $state<SubmissionSchematicLicense | null>(null);
  let attested = $state(false);
  let attachments = $state<{ selection(): AttachmentSelection }>();
  const additions = $derived(attachments?.selection());
  const newSchematics = $derived((additions?.schematics.length ?? 0) > 0);
  const visibilityField = $derived(
    edit?.sharing?.find((field) => field.id === "schematic_visibility"),
  );
  const licenseField = $derived(edit?.sharing?.find((field) => field.id === "schematic_license"));
  const rightsField = $derived(edit?.sharing?.find((field) => field.id === "rights_attestation"));
  const publishedMedia = $derived(
    (edit?.media ?? []).flatMap((item, index) =>
      item.upload_id == null
        ? []
        : [
            {
              id: item.upload_id,
              url: item.url,
              name:
                item.alt ??
                (item.kind === "video"
                  ? m.draftVideoName({ n: index + 1 })
                  : m.draftImageName({ n: index + 1 })),
            },
          ],
    ),
  );
  const planned = $derived(
    (edit?.schematics ?? []).flatMap((item) => {
      const plan = plans[item.id] ?? KEEP;
      return plan.action === "keep" ? [] : [{ item, plan }];
    }),
  );

  async function submit(): Promise<void> {
    if (submitting) return;
    submitting = true;
    let leaving = false;
    try {
      attempted = true;
      failure = null;
      await sync.flush();
      // A change to files alone is sent with the submission, so the draft may not exist yet.
      await sync.save();
      if (snapshot.status !== "saved") {
        failure = m.draftSubmitUnsaved();
        return;
      }
      if (blockers.length > 0) {
        view = "edit";
        summaryKey += 1;
        return;
      }

      const body: DraftSubmitRequest = { base_revision: sync.revision };
      if (edit) {
        if (additions?.unsettled === true) {
          failure = m.draftFilesPending();
          return;
        }
        const selection = editFileSelection({
          removedMedia,
          planned,
          publish: newSchematics && sharing === "public_download",
          license,
          attested,
          licenseLabel: licenseField?.label,
          rightsLabel: rightsField?.label,
        });
        if (typeof selection === "string") {
          failure = selection;
          return;
        }
        body.files = selection;
        body.comment = present(comment) ?? null;
      }
      const { data } = await api.mutate(
        (headers) =>
          submissionFinalizationStart({
            body,
            client: api.client,
            headers,
            path: { draft_id: draftId },
          }),
        { idempotencyKey: crypto.randomUUID() },
      );
      const path = finalizedPath(data);
      if (path !== null) {
        location.assign(path);
        leaving = true;
        return;
      }
      if ("status" in data && (data.status === "needs_attention" || data.status === "dead")) {
        view = "edit";
        attemptIssues = data.issues;
        summaryKey += 1;
      } else {
        // Still running: this page shows the progress.
        location.reload();
        leaving = true;
        return;
      }
    } catch (caught) {
      const error = ApiError.from(caught);
      if (edit && error.conflict && error.problem?.resource !== "submission_draft") stale = true;
      else failure = errorMessage(error);
    } finally {
      if (!leaving) submitting = false;
    }
  }

  async function rebase(): Promise<void> {
    try {
      await api.mutate(
        (headers) =>
          submissionDraftRebase({
            client: api.client,
            headers,
            path: { draft_id: draftId },
            body: { base_revision: sync.revision },
          }),
        { idempotencyKey: crypto.randomUUID() },
      );
      location.reload();
    } catch (caught) {
      failure = errorMessage(ApiError.from(caught));
    }
  }

  let discardError = $state<string>();
  async function discard(): Promise<void> {
    try {
      await api.mutate(
        (headers) =>
          submissionDraftDelete({ client: api.client, headers, path: { draft_id: draftId } }),
        { idempotencyKey: crypto.randomUUID() },
      );
    } catch (caught) {
      discardError = errorMessage(ApiError.from(caught));
      throw caught;
    }
    location.assign(myBuildsRoute.href({ query: { done: "deleted" } }));
  }

  // The record preview, and with it the generated title, follows each saved revision.
  const present = (text: string | undefined) => (text?.trim() === "" ? undefined : text?.trim());
  let generated = $state(untrack(() => present(generatedTitle)));
  let recordsRevision = untrack(() => draft.revision);
  let recordsRequest: AbortController | undefined;
  $effect(() => {
    const url = recordsUrl;
    if (url === undefined || snapshot.status !== "saved" || sync.revision === recordsRevision)
      return;
    recordsRevision = sync.revision;
    recordsRequest?.abort();
    const request = new AbortController();
    recordsRequest = request;
    void swapRegion(url, "records", request.signal).then((region) => {
      if (region !== null) generated = present(region.dataset.title);
    });
  });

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
    return above === title ? undefined : above;
  });
  const expiresAt = $derived(draft.expires_at);
  const expiresSoon = $derived(
    expiresAt !== null && Date.parse(expiresAt) - Date.now() < 24 * 60 * 60 * 1000,
  );
</script>

<!-- The page measures itself, so the preview's place follows the space the editor has. -->
<div class="@container" bind:clientWidth={width}>
  <Layout pattern="stack" gap="xl">
    <PageHeader {title} {eyebrow}>
      {#snippet meta()}
        <Layout pattern="cluster">
          {#if draft.origin !== "web"}<Badge>{submissionOriginLabel(draft.origin)}</Badge>{/if}
          {#if draft.viewer.role === "editor"}<Badge tone="info">{m.draftSharedWithYou()}</Badge
            >{/if}
        </Layout>
      {/snippet}
      {#snippet actions()}
        {#if edit}<Button href={edit.href} variant="quiet">{m.draftViewBuild()}</Button>{/if}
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
            error={discardError}
            trigger={{ label: m.draftDelete(), variant: "quiet" }}
            onConfirm={discard}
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
    <StickyBar>
      {#snippet start()}
        <div class="@5xl:hidden">
          <SegmentedControl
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
        {#if draft.viewer.can_edit}
          <SaveStatus
            state={saveState}
            labels={{
              idle: saved ? m.draftSaveIdle() : m.draftSaveUnchanged(),
              dirty: m.draftSaveDirty(),
              saving: m.draftSaveSaving(),
              saved: m.draftSaveSaved(),
              offline: m.draftSaveOffline(),
              error: m.draftSaveError(),
              conflict: m.draftSaveConflict(),
              retry: m.draftSaveRetry(),
            }}
            onRetry={() => void sync.flush()}
          />
        {/if}
        {#if required.required > 0}
          <Text size="sm" tone="muted">
            {m.draftRequiredProgress({ filled: required.filled, required: required.required })}
          </Text>
        {/if}
        {#if owner && draft.viewer.can_edit}
          <Button variant="primary" size="sm" pending={submitting} onclick={() => void submit()}>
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
          {#if !edit}{@render records?.()}{/if}
          {#if !saved}
            <Text tone="muted">{m.draftPreviewUnsaved()}</Text>
          {:else if previewState === "loading"}
            <Layout pattern="cluster" gap="xs">
              <Spinner />
              <Text tone="muted">{m.draftPreviewLoading()}</Text>
            </Layout>
          {:else if previewState === "failed"}
            <Notice tone="danger" role="alert">{m.draftPreviewFailed()}</Notice>
          {/if}
          <Card as="div" padding="lg">{@render preview?.()}</Card>
        </Layout>
      {/snippet}
      <Layout pattern="stack" gap="xl">
        {#if files}
          <Section id={FILES_ANCHOR} title={m.draftFilesTitle()} surface>
            {#each publishedMedia as item (item.id)}
              <Layout pattern="cluster" gap="sm">
                <CheckField
                  disabled={readonly || !owner}
                  label={m.draftFileRemove({ name: item.name })}
                  checked={removedMedia.includes(item.id)}
                  onchange={() => {
                    removedMedia = !removedMedia.includes(item.id)
                      ? [...removedMedia, item.id]
                      : removedMedia.filter((id) => id !== item.id);
                  }}
                />
                <Link href={item.url}>{item.name}</Link>
              </Layout>
            {/each}
            {#each edit?.schematics ?? [] as item (item.id)}
              <SchematicSharingField
                schematic={item}
                licenses={licenseField?.options ?? []}
                rightsLabel={rightsField?.label ?? m.draftSchematic()}
                disabled={readonly || !owner}
                bind:plan={() => plans[item.id] ?? KEEP, (plan) => (plans[item.id] = plan)}
              />
            {/each}
            {#if owner && newSchematics && visibilityField && licenseField && rightsField}
              <SelectField
                disabled={readonly}
                label={visibilityField.label}
                hint={visibilityField.help_text ?? undefined}
                options={visibilityField.options}
                bind:value={sharing}
              />
              {#if sharing === "public_download"}
                <SelectField
                  disabled={readonly}
                  label={licenseField.label}
                  options={licenseField.options}
                  placeholder={licenseField.label}
                  bind:value={license}
                />
                <CheckField disabled={readonly} label={rightsField.label} bind:checked={attested} />
              {/if}
            {/if}
            <DraftAttachments
              bind:this={attachments}
              {baseUrl}
              {draftId}
              save={() => sync.save()}
              editable={!readonly}
              schematics={files.schematics}
              media={files.media}
              {describe}
              onapply={applySuggestions}
            />
            {#if publishing}
              {@render fieldRows(publishing.fields)}
              {@render addButtons(publishing.more)}
            {/if}
          </Section>
        {/if}
        {#each cards as section (section.id)}
          <Section id={sectionAnchor(section.id)} title={section.title} surface>
            <Layout pattern="stack">
              {@render timingRows(section.timings)}
              {@render fieldRows(section.fields)}
              {@render addButtons(section.more)}
            </Layout>
          </Section>
        {/each}

        {#if edit}
          <DraftEditChanges
            name={edit.name}
            answers={form.changes(draft.source_answers ?? {}, values)}
            removed={publishedMedia.filter((item) => removedMedia.includes(item.id))}
            {additions}
            {planned}
            {licenseField}
            bind:comment
            canComment={owner && draft.viewer.can_edit}
            {readonly}
          />
        {/if}
        <DraftChecklist
          viewer={draft.viewer}
          mode={edit?.mode}
          {required}
          {blockers}
          {attempted}
          {summaryKey}
          {failure}
          {stale}
          {rebase}
        />
      </Layout>
    </SplitLayout>
  </Layout>
</div>

{#snippet fieldRows(fields: Field[])}
  {#each rows(fields) as row (row[0]?.id)}
    <Layout pattern={row.length > 1 ? "cluster" : "stack"} align="start" gap="md">
      {#each row as field (field.id)}{@render fieldCell(field)}{/each}
    </Layout>
  {/each}
{/snippet}

{#snippet timingRows(timings: TimingRow[])}
  {#if timings.length > 0}
    {@const movements = MOVEMENTS.filter((movement) =>
      timings.some((row) => row.cells.some((cell) => cell.movement === movement)),
    )}
    <FieldTable
      label={m.draftTimingsLabel()}
      columns={movements.map((movement) => ({ id: movement, label: movementLabels[movement]() }))}
      rows={timings.map((row) => ({
        id: row.kind,
        label: kindLabels[row.kind](),
        cells: row.cells.map((cell) => cell.movement),
      }))}
    >
      {#snippet cell(kind, movement)}
        {@const found = timings
          .find((row) => row.kind === kind)
          ?.cells.find((item) => item.movement === movement)}
        {#if found}{@render fieldCell(found.field, true)}{/if}
      {/snippet}
    </FieldTable>
  {/if}
{/snippet}

<!-- Fields most submitters skip, each one button until the reader wants it. -->
{#snippet addButtons(fields: Field[])}
  {#if fields.length > 0}
    <Layout pattern="cluster" gap="sm">
      {#each fields as field (field.id)}
        <Button
          size="sm"
          variant="quiet"
          icon={Plus}
          disabled={readonly}
          onclick={() => void reveal(field)}>{field.label}</Button
        >
      {/each}
    </Layout>
  {/if}
{/snippet}

{#snippet fieldCell(field: Field, tabled = false)}
  {@const conflict = snapshot.conflicts.get(field.id)}
  <div id={fieldAnchor(field.id)} tabindex="-1" onfocusout={() => void sync.flush()}>
    <Layout pattern="stack" gap="xs">
      <DraftField
        {form}
        {field}
        {tabled}
        value={form.value(field, values)}
        {selectedEditions}
        error={fieldError(field)}
        disabled={readonly}
        onedit={(value, when) => editField(field, value, when)}
        onerror={(message) => setLocalError(field, message)}
        approximate={approximate(field)}
        proposals={proposals(field)}
        {expansion}
        {builds}
      />
      {#if edit?.requested?.fields[field.id]}
        <Notice tone="warning">{edit.requested.fields[field.id]}</Notice>
      {/if}
      {#if field.control === "compatibility" && compatibilityIssues.length > 0}
        <Notice tone="warning">
          <Layout pattern="stack" gap="xs">
            {#each compatibilityIssues as issue (issue)}<Text>{issue}</Text>{/each}
            {#if reportConflicts.length > 0 && edit}
              <Link href={`${edit.href.replace(/#.*$/, "")}#versions`} variant="standalone"
                >{m.draftCompatibilityReviewReports()}</Link
              >
            {/if}
            {#if corrections.length > 0}
              <div>
                <Button size="sm" disabled={readonly} onclick={removeConflictingTags}
                  >{m.draftCompatibilityRemoveTags()}</Button
                >
              </div>
            {/if}
          </Layout>
        </Notice>
      {/if}
      {#if conflict}
        <Notice tone="warning" title={m.draftConflictTitle()}>
          <Text>
            {m.draftConflictTheirs({
              value: form.display(field, conflict.theirs) ?? m.draftEmpty(),
            })}
          </Text>
          {#snippet actions()}
            <Button size="sm" onclick={() => sync.resolve(field.id, "mine")}>
              {m.draftConflictMine()}
            </Button>
            <Button size="sm" variant="quiet" onclick={() => sync.resolve(field.id, "theirs")}>
              {m.draftConflictUseTheirs()}
            </Button>
          {/snippet}
        </Notice>
      {/if}
    </Layout>
  </div>
{/snippet}
