<script lang="ts" module>
  /** The published build an edit draft changes, and how its changes are reviewed. */
  export type EditTarget = {
    name: string;
    href: string;
    mode: BuildEditMode;
    media?: BuildMedia[];
    schematics?: SchematicSharingSummary[];
    sharing?: FormFieldResponse[];
    testedReleases?: { edition: "Java" | "Bedrock"; label: string }[];
  };
</script>

<script lang="ts">
  import { draftRecoveryRoute, myBuildsRoute } from "@/navigation/builds";
  import { isEqual, uniqBy } from "es-toolkit";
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
    BuildEditMode,
    BuildMedia,
    SchematicSharingChange,
    SchematicSharingSummary,
    FormFieldResponse,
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
  import Text from "@/ui/content/Text.svelte";
  import Diff from "@/ui/data/Diff.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Progress from "@/ui/feedback/Progress.svelte";
  import SaveStatus from "@/ui/feedback/SaveStatus.svelte";
  import type { SaveState } from "@/ui/feedback/save-state";
  import type { ComboboxOption } from "@/ui/forms/field";
  import ErrorSummary from "@/ui/forms/ErrorSummary.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { swapRegion } from "@/ui/lib/page-swap";
  import ConfirmDialog from "@/ui/patterns/ConfirmDialog.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import DraftAttachments, { type AttachmentSelection } from "./DraftAttachments.svelte";
  import SchematicSharingField from "./SchematicSharingField.svelte";
  import { KEEP, type SharingPlan } from "./schematic-sharing";
  import DraftField from "./DraftField.svelte";
  import {
    DraftForm,
    FILES_ANCHOR,
    SUBMIT_ANCHOR,
    fieldAnchor,
    readStrings,
    readTags,
    sectionAnchor,
    type DraftField as Field,
    type FieldValue,
    type OptionSets,
  } from "./draft-form";
  import { readCompatibility } from "./compatibility";
  import type { Opening } from "./expansion";
  import { finalizedPath } from "./finalization";
  import { DraftSync, draftTransport, type DraftSnapshot, type SyncStatus } from "./draft-sync";

  /**
   * The draft editor: the schematic and media, then the form's sections in the manifest's
   * order, with autosave. A panel beside the form (after it on narrow screens) counts required
   * answers, links to what still blocks submitting, holds the submit button, and shows the
   * record preview. An edit draft
   * (`edit` set) shows its file and answer changes instead of the record preview. `records` is the
   * server-rendered record preview, a `data-swap="records"` region that is fetched again from
   * `recordsUrl` after each save, along with the title generated from the saved answers.
   *
   * Submitting saves pending edits first and checks the server's count of missing answers,
   * then starts finalization and follows its result: to the submission or the build, or back
   * to this page, which then shows the finalization progress.
   */
  type Props = {
    baseUrl: string;
    draft: StoredDraftResponse;
    manifest: FormManifestResponse;
    options: OptionSets;
    categoryLabel: string;
    edit?: EditTarget;
    files?: { schematics: DraftSchematicResponse[]; media: DraftMediaListResponse };
    records?: Snippet;
    recordsUrl?: string;
    /** The catalogue title the saved answers generate, as the page loaded it. */
    generatedTitle?: string;
  };
  let {
    baseUrl,
    draft,
    manifest,
    options,
    categoryLabel,
    edit,
    files,
    records,
    recordsUrl,
    generatedTitle,
  }: Props = $props();

  const form = new DraftForm(manifest, draft, options);
  const api = new BrowserApi(baseUrl);
  const sync = new DraftSync(draft, {
    transport: draftTransport(api),
    onChange: (next) => (snapshot = next),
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
  const issues = $derived(
    uniqBy([...snapshot.issues, ...attemptIssues], (issue) => `${issue.field_id}:${issue.reason}`),
  );
  const missing = $derived(
    (snapshot.progress?.missing ?? []).flatMap((id) => {
      const field = form.field(id);
      return field && visible(field) ? [field] : [];
    }),
  );
  const unresolved = draft.unresolved_fields ?? [];
  const compatibility = form.field("compatibility");
  const selectedEditions = $derived(
    compatibility
      ? readCompatibility(form.value(compatibility, values)).map((entry) => entry.edition)
      : [],
  );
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
  const reportConflicts = $derived(
    (edit?.testedReleases ?? []).filter(
      (report) => selectedEditions.length > 0 && !selectedEditions.includes(report.edition),
    ),
  );
  const tagConflicts = $derived(
    sections.flatMap((section) =>
      [...section.fields, ...section.details].flatMap((field) => {
        const value = form.value(field, values);
        const selected =
          field.control === "showcase_tags"
            ? readTags(value).map((tag) => tag.key)
            : readStrings(value);
        return form
          .options(field)
          .filter(
            (option) =>
              option.edition != null &&
              selectedEditions.length > 0 &&
              !selectedEditions.includes(option.edition) &&
              selected.includes(option.value),
          )
          .map((option) => ({ field, option }));
      }),
    ),
  );
  const compatibilityIssues = $derived([
    ...(reportConflicts.length > 0
      ? [
          m.draftCompatibilityReportConflict({
            releases: formatList(reportConflicts.map((report) => report.label)),
          }),
        ]
      : []),
    ...(tagConflicts.length > 0
      ? [
          m.draftCompatibilityTagConflict({
            tags: formatList(tagConflicts.map(({ option }) => option.label)),
          }),
        ]
      : []),
  ]);

  function removeConflictingTags() {
    for (const field of new Set(tagConflicts.map((conflict) => conflict.field))) {
      const keys = new Set(
        tagConflicts
          .filter((conflict) => conflict.field === field)
          .map(({ option }) => option.value),
      );
      const value = form.value(field, values);
      const next =
        field.control === "showcase_tags"
          ? readTags(value).filter((tag) => !keys.has(tag.key))
          : readStrings(value).filter((key) => !keys.has(key));
      editField(field, next.length > 0 ? next : null, "now");
    }
  }

  function fieldError(field: Field): string | undefined {
    const issue = issues.find((item) => item.field_id === field.id);
    if (issue) return form.issue(issue.reason, field);
    if (attempted && missing.includes(field)) return m.draftIssueRequired();
    const value = form.value(field, values);
    if (unresolved.includes(field.id) && (value == null || value === ""))
      return m.draftUnresolved();
    return undefined;
  }

  // One line per problem, in form order: values that won't save, missing answers, then the
  // server's issues. The same problem reported twice is listed once.
  const blockers = $derived(
    uniqBy(
      [
        ...[...local].map(([id, message]) => ({
          fieldId: form.anchor(id),
          field: form.field(id),
          message,
          missing: false,
        })),
        ...compatibilityIssues.map((message) => ({
          fieldId: form.anchor("compatibility"),
          field: compatibility,
          message,
          missing: false,
        })),
        ...missing.map((field) => ({
          fieldId: form.anchor(field.id),
          field,
          message: m.draftIssueRequired(),
          missing: true,
        })),
        ...issues.map((issue) => {
          const field = form.field(issue.field_id);
          return {
            fieldId: form.target(issue),
            field,
            message: form.issue(issue.reason, field),
            missing: false,
          };
        }),
      ],
      (blocker) => `${blocker.fieldId}:${blocker.message}`,
    ).map(({ fieldId, field, message, missing }) => ({
      fieldId,
      message: field ? m.draftIssueSummary({ field: field.label, message }) : message,
      // Before a submit attempt the panel lists a missing answer by its field alone.
      checklist: field && missing ? field.label : undefined,
    })),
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
    form.display(field, form.value(field, values)) !== null || fieldError(field) !== undefined;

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
  const licenseLabel = (license: string | null) =>
    license == null
      ? m.draftSchematicReviewers()
      : m.draftSchematicPublic({
          license:
            licenseField?.options.find((option) => option.value === license)?.label ?? license,
        });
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
  const unlicensed = $derived(
    planned.find(
      ({ plan }) => plan.action === "publish" && (plan.license == null || !plan.attested),
    ),
  );
  const publicDownload = $derived(newSchematics && sharing === "public_download");

  async function submit(): Promise<void> {
    attempted = true;
    failure = null;
    await sync.flush();
    if (snapshot.status !== "saved") {
      failure = m.draftSubmitUnsaved();
      return;
    }
    if (blockers.length > 0) {
      summaryKey += 1;
      return;
    }
    if (edit && additions?.unsettled === true) {
      failure = m.draftFilesPending();
      return;
    }
    if (unlicensed) {
      failure = m.draftIssueSummary({
        field: m.draftSchematicNumber({ id: unlicensed.item.id }),
        message:
          unlicensed.plan.license == null
            ? m.draftSchematicLicenseMissing()
            : m.draftIssueRequired(),
      });
      return;
    }
    if (edit && publicDownload && (license == null || !attested)) {
      failure = m.draftIssueSummary({
        field: (license != null ? rightsField : licenseField)?.label ?? m.draftSchematic(),
        message: m.draftIssueRequired(),
      });
      return;
    }
    submitting = true;
    try {
      const { data } = await api.mutate(
        (headers) =>
          submissionFinalizationStart({
            ...(edit
              ? {
                  body: {
                    base_revision: sync.revision,
                    comment: present(comment) ?? null,
                    files: {
                      remove_media: removedMedia,
                      remove_schematics: planned.flatMap(({ item, plan }) =>
                        plan.action === "remove" ? [item.id] : [],
                      ),
                      sharing: planned.flatMap<SchematicSharingChange>(({ item, plan }) =>
                        plan.action === "withdraw"
                          ? [
                              {
                                schematic_id: item.id,
                                policy: {
                                  visibility: "reviewer_only" as const,
                                  license: null,
                                  rights_attested: false,
                                },
                              },
                            ]
                          : plan.action === "publish"
                            ? [
                                {
                                  schematic_id: item.id,
                                  policy: {
                                    visibility: "public_download" as const,
                                    license: plan.license,
                                    rights_attested: plan.attested,
                                  },
                                },
                              ]
                            : [],
                      ),
                      schematic_policy: {
                        visibility: publicDownload ? "public_download" : "reviewer_only",
                        license: publicDownload ? license : null,
                        rights_attested: publicDownload && attested,
                      },
                    },
                  },
                }
              : { body: { base_revision: sync.revision } }),
            client: api.client,
            headers,
            path: { draft_id: draft.id },
          }),
        { idempotencyKey: crypto.randomUUID() },
      );
      const path = finalizedPath(data);
      if (path !== null) {
        location.assign(path);
        return;
      }
      if ("status" in data && (data.status === "needs_attention" || data.status === "dead")) {
        attemptIssues = data.issues;
        summaryKey += 1;
      } else {
        // Still running: this page shows the progress.
        location.reload();
        return;
      }
    } catch (caught) {
      const error = ApiError.from(caught);
      if (edit && error.conflict && error.problem?.resource !== "submission_draft") stale = true;
      else failure = errorMessage(error);
    }
    submitting = false;
  }

  async function rebase(): Promise<void> {
    try {
      await api.mutate(
        (headers) =>
          submissionDraftRebase({
            client: api.client,
            headers,
            path: { draft_id: draft.id },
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
          submissionDraftDelete({ client: api.client, headers, path: { draft_id: draft.id } }),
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
  let previewRevision = untrack(() => draft.revision);
  let previewRequest: AbortController | undefined;
  $effect(() => {
    const url = recordsUrl;
    if (url === undefined || snapshot.status !== "saved" || sync.revision === previewRevision)
      return;
    previewRevision = sync.revision;
    previewRequest?.abort();
    const request = new AbortController();
    previewRequest = request;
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
  const changes = $derived.by(() => {
    if (!edit) return [];
    const rows = form.changes(draft.source_answers ?? {}, values);
    for (const [label, removed, added] of [
      [
        m.draftMedia(),
        publishedMedia.filter((item) => removedMedia.includes(item.id)),
        additions?.media ?? [],
      ],
      [
        m.draftSchematic(),
        planned.flatMap(({ item, plan }) =>
          plan.action === "remove" ? [{ name: m.draftSchematicNumber({ id: item.id }) }] : [],
        ),
        additions?.schematics ?? [],
      ],
    ] as const) {
      if (removed.length > 0 || added.length > 0)
        rows.push({
          label,
          before: removed.length > 0 ? formatList(removed.map((item) => item.name)) : null,
          after: added.length > 0 ? formatList([...added]) : null,
          kind: removed.length === 0 ? "added" : added.length === 0 ? "removed" : "changed",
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
  const primaryLabel = edit
    ? {
        direct: m.draftPublishChanges,
        field_dependent: m.draftSaveChanges,
        propose: m.draftProposeChanges,
        unavailable: m.draftProposeChanges,
      }[edit.mode]()
    : m.draftSubmit();
  const reviewNote = edit
    ? {
        direct: m.draftEditDirect,
        field_dependent: m.draftEditFieldDependent,
        propose: m.draftEditPropose,
        unavailable: m.draftEditPropose,
      }[edit.mode]()
    : undefined;
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader {title} {eyebrow}>
    {#snippet meta()}
      <Layout pattern="cluster">
        {#if draft.origin !== "web"}<Badge>{submissionOriginLabel(draft.origin)}</Badge>{/if}
        {#if draft.viewer.role === "editor"}<Badge tone="info">{m.draftSharedWithYou()}</Badge>{/if}
        {#if draft.viewer.can_edit}
          <SaveStatus
            state={saveState}
            labels={{
              idle: m.draftSaveIdle(),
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
      </Layout>
    {/snippet}
    {#snippet actions()}
      {#if edit}<Button href={edit.href} variant="quiet">{m.draftViewBuild()}</Button>{/if}
      {#if draft.viewer.can_discard}
        <ConfirmDialog
          title={m.draftDeleteNamed({ name: edit?.name ?? title })}
          consequences={edit ? [m.draftPublishedSafe()] : []}
          fallbackHref={draftRecoveryRoute({ id: draft.id }).href({ query: { action: "delete" } })}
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

  <SplitLayout sidebarLabel={m.draftSubmitTitle()} side="end" sticky collapse="stack-below">
    {#snippet sidebar()}
      <Layout pattern="stack" gap="xl">
        <Section id={SUBMIT_ANCHOR} title={m.draftSubmitTitle()} surface>
          <Layout pattern="stack">
            {#if snapshot.progress && required.required > 0}
              <Progress
                kind="meter"
                label={m.draftRequiredProgress({
                  filled: required.filled,
                  required: required.required,
                })}
                value={required.filled}
                max={required.required}
                tone={required.filled === required.required ? "success" : "accent"}
              />
            {/if}
            {#if attempted}
              {#key summaryKey}
                <ErrorSummary title={m.draftBlockersTitle()} errors={blockers} />
              {/key}
            {/if}
            {#if !attempted || blockers.length === 0}
              {#if blockers.length > 0}
                <Layout pattern="stack" gap="xs">
                  <Text weight="semibold">{m.draftChecklistTitle()}</Text>
                  <Layout as="ul" pattern="stack" gap="2xs" aria-label={m.draftChecklistTitle()}>
                    {#each blockers as blocker (`${blocker.fieldId}:${blocker.message}`)}
                      <li>
                        <Link href={`#${blocker.fieldId}`}
                          >{blocker.checklist ?? blocker.message}</Link
                        >
                      </li>
                    {/each}
                  </Layout>
                </Layout>
              {:else}
                <Text tone="muted">{m.draftChecklistDone()}</Text>
              {/if}
            {/if}
            {#if stale}
              <Notice tone="warning" role="alert" title={m.draftStaleTitle()}>
                {m.draftStaleBody()}
                {#snippet actions()}
                  <Button size="sm" onclick={() => void rebase()}>{m.draftStaleRebase()}</Button>
                {/snippet}
              </Notice>
            {/if}
            {#if failure}<Notice tone="danger" role="alert">{failure}</Notice>{/if}
            {#if owner && draft.viewer.can_edit}
              <FormActions note={reviewNote ?? m.draftSubmitNote()}>
                {#snippet primary()}
                  <Button variant="primary" pending={submitting} onclick={() => void submit()}>
                    {primaryLabel}
                  </Button>
                {/snippet}
              </FormActions>
            {:else if draft.viewer.can_edit}
              <Text tone="muted">{m.draftOwnerSubmits()}</Text>
            {/if}
          </Layout>
        </Section>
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
            draftId={draft.id}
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
        <Section title={m.draftChangesTitle()} surface>
          {#if changes.length > 0}
            <Diff
              rows={changes}
              caption={m.draftChangesCaption({ build: edit.name })}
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
          {:else}
            <Text tone="muted">{m.draftNoChanges()}</Text>
          {/if}
          {#if owner && draft.viewer.can_edit}
            <TextareaField
              label={m.draftEditComment()}
              bind:value={comment}
              maxlength={1000}
              disabled={readonly}
            />
          {/if}
        </Section>
      {/if}
    </Layout>
  </SplitLayout>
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
            {#if field.control === "compatibility" && compatibilityIssues.length > 0}
              <Notice tone="warning">
                <Layout pattern="stack" gap="xs">
                  {#each compatibilityIssues as issue (issue)}<Text>{issue}</Text>{/each}
                  {#if reportConflicts.length > 0 && edit}
                    <Link href={`${edit.href.replace(/#.*$/, "")}#versions`} variant="standalone"
                      >{m.draftCompatibilityReviewReports()}</Link
                    >
                  {/if}
                  {#if tagConflicts.length > 0}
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
