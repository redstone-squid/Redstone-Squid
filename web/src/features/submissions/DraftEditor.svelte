<script lang="ts">
  import { draftPreviewRoute, draftRoute, myBuildsRoute } from "@/navigation/builds";
  import Eye from "@lucide/svelte/icons/eye";
  import Pencil from "@lucide/svelte/icons/pencil";
  import { isEqual } from "es-toolkit";
  import { onMount, untrack, type Snippet } from "svelte";
  import { SvelteMap } from "svelte/reactivity";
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
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import SaveStatus from "@/ui/feedback/SaveStatus.svelte";
  import Spinner from "@/ui/feedback/Spinner.svelte";
  import type { SaveState } from "@/ui/feedback/save-state";
  import type { ComboboxOption } from "@/ui/forms/field";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { swapRegion } from "@/ui/lib/page-swap";
  import ConfirmDialog from "@/ui/patterns/ConfirmDialog.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import StickyBar from "@/ui/patterns/StickyBar.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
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
    type DraftField as Field,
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
   * order, with autosave. A bar that stays in view switches between editing and a preview of
   * the build page, and shows the save state, the count of required answers and the submit
   * button. A panel beside the form (after it on narrow screens) links to what still blocks
   * submitting and shows the record preview; an edit draft (`edit` set) shows its file and
   * answer changes instead.
   *
   * `records` is the server-rendered record preview, a `data-swap="records"` region fetched
   * again from `recordsUrl` after each save, along with the title generated from the saved
   * answers. `preview` is the `data-swap="preview"` region of the build page, fetched again
   * each time the preview opens.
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
  // Companions render inside their owner's control, and details go under "More details".
  const sections = $derived(
    form.sections
      .map((section) => {
        const fields = section.fields.filter((field) => visible(field) && !form.companion(field));
        return {
          ...section,
          fields: fields.filter((field) => !field.detail),
          details: fields.filter((field) => field.detail),
        };
      })
      .filter((section) => section.fields.length + section.details.length > 0),
  );
  const unresolved = draft.unresolved_fields ?? [];
  const { selectedEditions, compatibilityIssues, reportConflicts, corrections } = $derived(
    compatibilityConflicts(form, values, sections, edit?.testedReleases),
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
  let previewState = $state<"ready" | "loading" | "failed">("ready");
  let previewRequest: AbortController | undefined;
  /** Show the build page as the saved draft makes it. An unsaved edit shows the build as it is. */
  async function showPreview(): Promise<void> {
    if (!saved) return;
    previewRequest?.abort();
    const request = new AbortController();
    previewRequest = request;
    previewState = "loading";
    await sync.flush();
    const region = await swapRegion(
      draftPreviewRoute({ id: draftId }).href(),
      "preview",
      request.signal,
    );
    if (!request.signal.aborted) previewState = region === null ? "failed" : "ready";
  }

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
  // A chosen name is shown next to the generated title, which then takes the eyebrow.
  const eyebrow = $derived(
    !edit && name !== undefined && generated !== undefined ? generated : categoryLabel,
  );
  const expiresAt = $derived(draft.expires_at);
  const expiresSoon = $derived(
    expiresAt !== null && Date.parse(expiresAt) - Date.now() < 24 * 60 * 60 * 1000,
  );
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader {title} {eyebrow}>
    {#snippet meta()}
      <Layout pattern="cluster">
        {#if draft.origin !== "web"}<Badge>{submissionOriginLabel(draft.origin)}</Badge>{/if}
        {#if draft.viewer.role === "editor"}<Badge tone="info">{m.draftSharedWithYou()}</Badge>{/if}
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
          if (next === "preview") void showPreview();
        }}
      />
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

  <div hidden={view !== "preview"}>
    <Layout pattern="stack" gap="md">
      {#if previewState === "loading"}
        <Layout pattern="cluster" gap="xs">
          <Spinner />
          <Text tone="muted">{m.draftPreviewLoading()}</Text>
        </Layout>
      {:else if previewState === "failed"}
        <Notice tone="danger" role="alert">{m.draftPreviewFailed()}</Notice>
      {/if}
      {@render preview?.()}
    </Layout>
  </div>

  <div hidden={view !== "edit"}>
    <SplitLayout sidebarLabel={m.draftSubmitTitle()} side="end" collapse="stack-below">
      {#snippet sidebar()}
        <Layout pattern="stack" gap="xl">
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
          <!-- Records sit beside the form so each answer's effect is visible while editing. -->
          {#if !edit}{@render records?.()}{/if}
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
          </Section>
        {/if}
        {#each sections as section (section.id)}
          <Section id={sectionAnchor(section.id)} title={section.title} surface>
            <Layout pattern="stack">
              {@render fieldRows(section.fields)}
              {#if section.details.length > 0}
                <Disclosure summary={m.draftMoreDetails()} open={section.details.some(noticed)}>
                  <Layout pattern="stack">{@render fieldRows(section.details)}</Layout>
                </Disclosure>
              {/if}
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
      </Layout>
    </SplitLayout>
  </div>
</Layout>

{#snippet fieldRows(fields: Field[])}
  {#each rows(fields) as row (row[0]?.id)}
    <Layout pattern={row.length > 1 ? "cluster" : "stack"} align="start" gap="md">
      {#each row as field (field.id)}
        {@const conflict = snapshot.conflicts.get(field.id)}
        <div id={fieldAnchor(field.id)} tabindex="-1" onfocusout={() => void sync.flush()}>
          <Layout pattern="stack" gap="xs">
            <DraftField
              {form}
              {field}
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
                  <Button
                    size="sm"
                    variant="quiet"
                    onclick={() => sync.resolve(field.id, "theirs")}
                  >
                    {m.draftConflictUseTheirs()}
                  </Button>
                {/snippet}
              </Notice>
            {/if}
          </Layout>
        </div>
      {/each}
    </Layout>
  {/each}
{/snippet}
