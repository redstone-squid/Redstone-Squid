<script lang="ts">
  import { draftRoute, myBuildsRoute } from "@/navigation/builds";
  import Trash from "@lucide/svelte/icons/trash-2";
  import ExternalLink from "@lucide/svelte/icons/external-link";
  import Copy from "@lucide/svelte/icons/copy";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import Info from "@lucide/svelte/icons/info";
  import Popover from "@/ui/overlays/Popover.svelte";
  import DraftSharing from "./DraftSharing.svelte";
  import Eye from "@lucide/svelte/icons/eye";
  import Pencil from "@lucide/svelte/icons/pencil";
  import ChevronUp from "@lucide/svelte/icons/chevron-up";
  import Dimensions from "./Dimensions.svelte";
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
    submissionDraftDuplicate,
    submissionDraftRebase,
    submissionFinalizationStart,
  } from "@/generated/sdk.gen";
  import type {
    CommunityTag,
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
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { submissionOriginLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import SaveStatus from "@/ui/feedback/SaveStatus.svelte";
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
  import Section from "@/ui/patterns/Section.svelte";
  import DraftAttachments from "./DraftAttachments.svelte";
  import SchematicSharingField from "./SchematicSharingField.svelte";
  import DraftEditChanges from "./DraftEditChanges.svelte";
  import { KEEP, editFileSelection, type SharingPlan } from "./schematic-sharing";
  import DraftCategory from "./DraftCategory.svelte";
  import DraftField from "./DraftField.svelte";
  import DraftPreview from "./DraftPreview.svelte";
  import TagsField from "./TagsField.svelte";
  import { formCards } from "./draft-layout";
  import {
    DraftForm,
    FILES_ANCHOR,
    WEB_CAPABILITIES,
    fieldAnchor,
    readStrings,
    cardAnchor,
    MOVEMENTS,
    type DraftField as Field,
    type TimingRow,
    type FieldValue,
    type ShowcaseTag,
    type OptionSets,
  } from "./draft-form";
  import DraftChecklist from "./DraftChecklist.svelte";
  import { compatibilityConflicts, validateDraft } from "./draft-validation";
  import type { EditTarget } from "./edit-target";
  import type { Opening } from "./expansion";
  import { asksAbout } from "./scaling";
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
   * `records` and `preview` are server-rendered `data-swap` regions. `DraftPreview` refreshes
   * the preview; the records are fetched again from `recordsUrl` after each save and also carry
   * the title generated from the saved answers.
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

  const SCHEMATIC_RIGHTS = new Set([
    "schematic_visibility",
    "schematic_license",
    "rights_attestation",
  ]);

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
  let duplicating = $state(false);
  let duplicateFailure = $state<string | null>(null);
  let summaryKey = $state(0);

  const owner = draft.viewer.role !== "editor";
  const readonly = $derived(!draft.viewer.can_edit || submitting);
  const values = $derived(snapshot.values);
  let attachments = $state<DraftAttachments>();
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
  /** The detail fields that are open; the others show as their toggle button alone. */
  const openDetails = new SvelteSet<string>();
  const links = $derived(files ? shownFields.filter((field) => field.id === "links") : []);
  const publishing = $derived(
    files ? shownFields.filter((field) => SCHEMATIC_RIGHTS.has(field.id)) : [],
  );
  // A detail field most submitters skip opens and closes with a button; one with a problem
  // stays open.
  const cards = $derived(
    formCards(
      form,
      categoryLabel,
      shownFields.filter((field) => !publishing.includes(field) && !links.includes(field)),
    ),
  );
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
  function issue(field: Field) {
    return (
      fieldError(field) !== undefined || local.has(field.id) || snapshot.conflicts.has(field.id)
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
  const unresolved = draft.unresolved_fields ?? [];
  const { selectedEditions, compatibilityIssues, reportConflicts, corrections } = $derived(
    compatibilityConflicts(form, values, visibleFields, edit?.testedReleases),
  );
  const { blockers, held, fieldError } = $derived(
    validateDraft({
      form,
      fields: shownFields,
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
  const restrictions = form.field("restrictions");
  const tags = $derived(readStrings(values.restrictions));
  /** The restrictions the expandable or tileable choice sets, which the picker leaves out. */
  const scalingTags = $derived(
    form.field("door_expansion") ? tags.filter((tag) => asksAbout(tag, tags)) : [],
  );
  function editRestrictions(field: Field, next: string[]) {
    editField(field, next.length > 0 ? next : null, "now");
  }
  const expansion = {
    get measured() {
      return measured;
    },
    get tags() {
      return tags;
    },
    options: restrictions ? form.options(restrictions) : [],
    onscaling: (next: string[]) => {
      if (restrictions)
        editRestrictions(restrictions, [
          ...tags.filter((tag) => !scalingTags.includes(tag)),
          ...next,
        ]);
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
  /** Copy the draft with its latest answers and open the copy. */
  async function duplicate(): Promise<void> {
    duplicating = true;
    duplicateFailure = null;
    try {
      await sync.flush();
      if (snapshot.status !== "saved") {
        duplicateFailure = m.draftCategoryUnsaved();
        duplicating = false;
        return;
      }
      const { data } = await api.mutate(
        (headers) =>
          submissionDraftDuplicate({
            client: api.client,
            headers,
            path: { draft_id: draftId },
            body: { client_capabilities: WEB_CAPABILITIES },
          }),
        { idempotencyKey: crypto.randomUUID() },
      );
      location.assign(draftRoute({ id: data.id }).href());
    } catch (caught) {
      duplicateFailure = errorMessage(ApiError.from(caught));
      duplicating = false;
    }
  }

  function editField(field: Field, value: FieldValue | null, when: "idle" | "now"): void {
    touched = true;
    attemptIssues = attemptIssues.filter((issue) => issue.field_id !== field.id);
    if (
      value == null &&
      field.approximate_field != null &&
      values[field.approximate_field] === true
    ) {
      sync.edit({ field_id: field.approximate_field, kind: "unset" }, "idle");
    }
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

  /** One of the tag picker's answers: its choices, its value and how to save it. */
  function tagAnswer(field: Field) {
    const value = form.value(field, values);
    return {
      options: form.available(field, value, selectedEditions),
      value,
      onedit: (next: string[] | ShowcaseTag[] | CommunityTag[], when: "idle" | "now") =>
        editField(field, next.length > 0 ? next : null, when),
    };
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

  // Answers the draft came with and fields staff asked about start open.
  untrack(() => {
    for (const field of shownFields)
      if (
        (field.detail || field.control === "duration") &&
        (form.display(field, form.value(field, values)) !== null ||
          edit?.requested?.fields[field.id] !== undefined)
      )
        openDetails.add(field.id);
  });
  // A field opened by its problem stays open while the reader fixes it.
  $effect(() => {
    for (const field of shownFields) if (issue(field)) openDetails.add(field.id);
  });

  function setLocalError(field: Field, message: string | null): void {
    if (message === null) local.delete(field.id);
    else {
      local.set(field.id, message);
      // A door's sizes are several inputs; those that are valid still save.
      if (field.control !== "door_expansion") sync.revert(field.id);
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

  /** Answers filled in from the schematic during this visit, until they change or are undone. */
  const measurements = new SvelteMap<string, FieldValue>();
  const isMeasured = (field: Field) =>
    measurements.has(field.id) && isEqual(measurements.get(field.id), form.value(field, values));
  const measuredFields = $derived(shownFields.filter(isMeasured));

  /** Fill in the empty answers the schematic measures. */
  function fillMeasured(suggestions: SchematicFieldSuggestion[]): void {
    if (!draft.viewer.can_edit) return;
    for (const { field_id, value } of suggestions) {
      const field = form.field(field_id);
      const current = values[field_id];
      if (!field || !visible(field) || form.display(field, current) !== null) continue;
      measurements.set(field_id, value);
      editField(field, value, "now");
    }
  }

  function undoMeasured(): void {
    for (const field of visibleFields) if (isMeasured(field)) editField(field, null, "now");
    measurements.clear();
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
  /** Changes to the draft's files, which the preview shows but its revision doesn't count. */
  let fileChanges = $state(0);

  /** What an edit asks for besides answers, which the server gets only with the submission. */
  type Extras = {
    comment: string;
    removedMedia: string[];
    plans: Record<number, SharingPlan>;
    sharing: SubmissionSchematicVisibility;
    license: SubmissionSchematicLicense | null;
    attested: boolean;
  };
  const extras = $state<Extras>({
    comment: "",
    removedMedia: [],
    plans: {},
    sharing: "reviewer_only",
    license: null,
    attested: false,
  });
  // Changing the category and bringing the edit up to date reload the page, so the tab keeps
  // the extras. Storage can throw when the visitor blocks site data; then they are lost.
  const extrasKey = $derived(`squid:draft-extras:${draftId}`);
  onMount(() => {
    if (!edit) return;
    try {
      Object.assign(extras, JSON.parse(sessionStorage.getItem(extrasKey) ?? "{}"));
    } catch {
      return;
    }
    const published = new Set(edit.media?.map((item) => item.upload_id));
    extras.removedMedia = extras.removedMedia.filter((id) => published.has(id));
  });
  $effect(() => {
    if (!edit) return;
    keepExtras(JSON.stringify(extras));
  });
  function keepExtras(text: string | null): void {
    try {
      if (text === null) sessionStorage.removeItem(extrasKey);
      else sessionStorage.setItem(extrasKey, text);
    } catch {
      // See above.
    }
  }
  /** Uploads change what the preview shows and which answers are required. */
  function filesChanged(): void {
    fileChanges += 1;
    attemptIssues = attemptIssues.filter((issue) => form.target(issue) !== FILES_ANCHOR);
    // A failed reload is made up for by the next save.
    void sync.refresh().catch(() => undefined);
  }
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
              preview: {
                kind: item.kind === "video" ? ("video" as const) : ("image" as const),
                src: baseUrl !== "" ? new URL(item.url, baseUrl).href : item.url,
              },
              thumb:
                item.thumbnail_url != null || item.kind === "image"
                  ? {
                      src:
                        baseUrl !== ""
                          ? new URL(item.thumbnail_url ?? item.url, baseUrl).href
                          : (item.thumbnail_url ?? item.url),
                    }
                  : undefined,
              status: extras.removedMedia.includes(item.upload_id)
                ? ("removed" as const)
                : ("ready" as const),
              removable: owner,
              name:
                item.alt ??
                (item.kind === "video"
                  ? m.draftVideoName({ n: index + 1 })
                  : m.draftImageName({ n: index + 1 })),
            },
          ],
    ),
  );
  const megabytes = (bytes: number) => Math.floor(bytes / (1024 * 1024));
  function togglePublished(id: string) {
    extras.removedMedia = extras.removedMedia.includes(id)
      ? extras.removedMedia.filter((item) => item !== id)
      : [...extras.removedMedia, id];
    if (!saved)
      void sync.save().catch((error: unknown) => {
        failure = errorMessage(ApiError.from(error));
      });
  }
  const planned = $derived(
    (edit?.schematics ?? []).flatMap((item) => {
      const plan = extras.plans[item.id] ?? KEEP;
      return plan.action === "keep" ? [] : [{ item, plan }];
    }),
  );

  /** Remove the files that can still be undone, which submitting or reloading would bring back. */
  async function finishRemovals(): Promise<void> {
    // Without a removed file the draft may need other answers.
    if ((await attachments?.finishRemovals()) === true) await sync.refresh();
  }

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
      await finishRemovals();
      if (held) {
        summaryKey += 1;
        return;
      }
      // The server waits for a new build's files to process, but only knows the ones it has.
      if ((edit ? additions?.unsettled : additions?.unsent) === true) {
        failure = m.draftFilesPending();
        return;
      }

      const body: DraftSubmitRequest = { base_revision: sync.revision };
      if (edit) {
        const selection = editFileSelection({
          removedMedia: extras.removedMedia,
          planned,
          publish: newSchematics && extras.sharing === "public_download",
          license: extras.license,
          attested: extras.attested,
          licenseLabel: licenseField?.label,
          rightsLabel: rightsField?.label,
        });
        if (typeof selection === "string") {
          failure = selection;
          return;
        }
        body.files = selection;
        body.comment = present(extras.comment) ?? null;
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
        keepExtras(null);
        location.assign(path);
        leaving = true;
        return;
      }
      if ("status" in data && (data.status === "needs_attention" || data.status === "dead")) {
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
      if (!leaving) {
        submitting = false;
        // What stopped the submission is explained beside the form, which the preview can hide.
        view = "edit";
      }
    }
  }

  async function rebase(): Promise<void> {
    try {
      await sync.flush();
      if (snapshot.status !== "saved") {
        failure = m.draftCategoryUnsaved();
        return;
      }
      await finishRemovals();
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
    sync.clear();
    keepExtras(null);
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
          {#if draft.predecessor_id == null && draft.viewer.can_edit}
            <DraftCategory
              {api}
              {draft}
              {manifest}
              {options}
              {form}
              {values}
              {sync}
              disabled={readonly}
              onchanging={finishRemovals}
            />
          {/if}
          {#if draft.origin !== "web"}<Badge>{submissionOriginLabel(draft.origin)}</Badge>{/if}
          {#if draft.viewer.role === "editor"}<Badge tone="info">{m.draftSharedWithYou()}</Badge
            >{/if}
        </Layout>
      {/snippet}
      {#snippet actions()}
        {#if edit}
          <Button
            href={edit.href}
            icon={ExternalLink}
            variant="quiet"
            label={m.draftViewBuild()}
            iconOnly
          />
        {:else if saved && draft.viewer.role === "owner" && draft.viewer.can_edit}
          <DraftSharing {api} {draftId} />
          <Button
            variant="quiet"
            icon={Copy}
            iconOnly
            label={m.draftDuplicate()}
            title={m.draftDuplicateHelp()}
            pending={duplicating}
            onclick={() => void duplicate()}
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
            error={discardError}
            trigger={{ label: m.draftDelete(), icon: Trash, iconOnly: true, variant: "quiet" }}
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
    {#if duplicateFailure !== null}
      <Notice tone="danger" role="alert">{duplicateFailure}</Notice>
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
          <DraftPreview
            {draftId}
            {saved}
            shown={wide || view === "preview"}
            revision={snapshot.status === "saved" ? sync.revision : null}
            removed={extras.removedMedia}
            files={fileChanges}>{@render preview?.()}</DraftPreview
          >
        </Layout>
      {/snippet}
      <Layout pattern="stack" gap="xl">
        {#if files}
          {@const limits = files.media.limits}
          <Section id={FILES_ANCHOR} title={m.draftFilesTitle()} surface>
            {#snippet actions()}
              <Popover
                align="end"
                trigger={{
                  icon: Info,
                  iconOnly: true,
                  variant: "quiet",
                  size: "sm",
                  label: m.draftFormats(),
                }}
              >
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
              </Popover>
            {/snippet}
            {#each edit?.schematics ?? [] as item (item.id)}
              <SchematicSharingField
                schematic={item}
                licenses={licenseField?.options ?? []}
                rightsLabel={rightsField?.label ?? m.draftSchematic()}
                disabled={readonly || !owner}
                bind:plan={
                  () => extras.plans[item.id] ?? KEEP, (plan) => (extras.plans[item.id] = plan)
                }
              />
            {/each}
            {#if owner && newSchematics && visibilityField && licenseField && rightsField}
              <SelectField
                disabled={readonly}
                label={visibilityField.label}
                hint={visibilityField.help_text ?? undefined}
                options={visibilityField.options}
                bind:value={extras.sharing}
              />
              {#if extras.sharing === "public_download"}
                <SelectField
                  disabled={readonly}
                  label={licenseField.label}
                  options={licenseField.options}
                  placeholder={licenseField.label}
                  bind:value={extras.license}
                />
                <CheckField
                  disabled={readonly}
                  label={rightsField.label}
                  bind:checked={extras.attested}
                />
              {/if}
            {/if}
            <DraftAttachments
              bind:this={attachments}
              published={publishedMedia}
              onpublished={togglePublished}
              {baseUrl}
              {draftId}
              save={() => sync.save()}
              editable={!readonly}
              schematics={files.schematics}
              media={files.media}
              {describe}
              onapply={applySuggestions}
              onmeasured={fillMeasured}
              onfiles={filesChanged}
            />
            {#if measuredFields.length > 0}
              <Notice role="status" title={m.draftMeasuredTitle()}>
                <Text>{formatList(measuredFields.map((field) => field.label))}</Text>
                {#if measuredFields.some((field) => field.id === "restrictions")}
                  <Text>{m.draftRestrictionInventory()}</Text>
                {/if}
                {#snippet actions()}
                  <Button size="sm" disabled={readonly} onclick={undoMeasured}
                    >{m.draftMeasuredUndo()}</Button
                  >
                {/snippet}
              </Notice>
            {/if}
            {@render fieldRows(publishing)}
            {@render fieldRows(links)}
          </Section>
        {/if}
        {#each cards as card (card.id)}
          <Section id={cardAnchor(card.id)} title={card.title} surface>
            <Layout pattern="stack">
              {@render fieldRows(card.first)}
              {#if card.size.length}
                <Dimensions
                  fields={card.size}
                  category={draft.category}
                  {values}
                  cell={fieldCell}
                />
              {/if}
              {@render fieldRows(card.after)}
              {@render timingRows(card.timings, card.more)}
            </Layout>
          </Section>
        {/each}

        {#if edit}
          <DraftEditChanges
            name={edit.name}
            category={edit.category}
            answers={form.changes(draft.source_answers ?? {}, values)}
            removed={publishedMedia.filter((item) => extras.removedMedia.includes(item.id))}
            {additions}
            {planned}
            {licenseField}
            bind:comment={extras.comment}
            canComment={owner && draft.viewer.can_edit}
            {readonly}
          />
        {/if}
        <DraftChecklist
          viewer={draft.viewer}
          mode={edit?.mode}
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
  {#each fields as field (field.id)}
    {@render fieldCell(field)}
  {/each}
{/snippet}

{#snippet timingRows(rows: TimingRow[], more: Field[])}
  {@const extras = [
    ...rows
      .filter((row) => row.kind !== "total")
      .flatMap((row) => row.cells.map((cell) => cell.field)),
    ...more,
  ]}
  {@const open = extras.some((field) => openDetails.has(field.id) || issue(field))}
  {@const timings = rows.filter((row) => row.kind === "total" || open)}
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
        help: {
          label: m.draftHelpAbout({ label: kindLabels[row.kind]() }),
          text:
            draft.category === "extender"
              ? row.kind === "reset"
                ? m.draftExtenderResetHelp()
                : m.draftExtenderTimeHelp()
              : row.kind === "reset"
                ? m.draftTimingResetHelp()
                : row.kind === "visible"
                  ? m.draftTimingVisibleHelp()
                  : m.draftTimingTotalHelp(),
        },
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
  {#if extras.length}
    {#if open}{@render fieldRows(more)}{/if}
    <div>
      <Button
        size="sm"
        variant="quiet"
        icon={open ? ChevronUp : ChevronDown}
        aria-expanded={open}
        disabled={extras.some(issue)}
        onclick={() => {
          for (const field of extras) {
            if (open) openDetails.delete(field.id);
            else openDetails.add(field.id);
          }
        }}
        >{rows.length > 0
          ? open
            ? m.draftFewerTimings()
            : m.draftMoreTimings()
          : open
            ? m.draftFewerDetails()
            : m.draftMoreDetails()}</Button
      >
    </div>
  {/if}
{/snippet}

{#snippet fieldCell(field: Field, tabled = false, axis?: string, calculated?: string)}
  <div id={fieldAnchor(field.id)} tabindex="-1" onfocusout={() => void sync.flush()}>
    <Layout pattern="stack" gap="xs">
      {#if field.id === "community_tags"}
        {@const created = form.field("new_community_tags")}
        {@const measures = form.field("measurements")}
        <TagsField
          error={[field, ...form.companions(field)]
            .map((item) => local.get(item.id) ?? fieldError(item))
            .find((message) => message !== undefined)}
          disabled={readonly}
          community={tagAnswer(field)}
          measurements={measures && {
            ...tagAnswer(measures),
            onerror: (message) => setLocalError(measures, message),
          }}
          created={created && {
            ...tagAnswer(created),
            onerror: (message) => setLocalError(created, message),
          }}
        />
      {:else}
        {@const server =
          field.control === "compatibility" ? form.field("tested_server") : undefined}
        <DraftField
          server={server !== undefined
            ? {
                options: form.options(server),
                value: typeof values.tested_server === "string" ? values.tested_server : "",
                error: fieldError(server),
                onedit: (choice) => editField(server, choice, "now"),
              }
            : undefined}
          {baseUrl}
          {form}
          {field}
          {tabled}
          {axis}
          {calculated}
          measured={isMeasured(field)}
          value={field === restrictions
            ? tags.filter((tag) => !scalingTags.includes(tag))
            : form.value(field, values)}
          {selectedEditions}
          submitting={edit === undefined}
          error={fieldError(field)}
          disabled={readonly}
          onedit={(value, when) => {
            if (field === restrictions)
              editRestrictions(field, [...scalingTags, ...readStrings(value)]);
            else editField(field, value, when);
          }}
          onerror={(message) => setLocalError(field, message)}
          approximate={approximate(field)}
          proposals={proposals(field)}
          {expansion}
          {builds}
        />
      {/if}
      {#each [field, ...form.companions(field)] as item (item.id)}
        {#if edit?.requested?.fields[item.id]}
          <Notice tone="warning">{edit.requested.fields[item.id]}</Notice>
        {/if}
      {/each}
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
