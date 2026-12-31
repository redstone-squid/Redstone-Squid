import type {
  BuildDetail,
  DraftCategoryRequest,
  DraftChangeRequest,
  DraftCreateRequest,
  DraftEditResult,
  DraftListResponse,
  DraftSummaryResponse,
  EditDraftResponse,
  FormOptionSetResponse,
  RecordPreview,
  StoredDraftResponse,
} from "@/generated/types.gen";
import { doorManifest, doorOptions } from "@/workbench/submission-fixtures";

/**
 * Submission drafts for the fixture API, kept per browser session so tests stay apart. Changes
 * apply against the current revision, and progress counts the form's visible required fields
 * the way the server does.
 */
const drafts = new Map<string, Map<string, StoredDraftResponse>>();
const manifest = doorManifest("en");
const options: Record<string, FormOptionSetResponse["options"]> = doorOptions("en");
const door = manifest.categories.find((category) => category.code === "door");
const sections = [...manifest.common_sections, ...(door?.sections ?? [])];
const fields = (door?.section_order ?? [])
  .flatMap((id) => sections.filter((section) => section.id === id))
  .flatMap((section) => section.fields.map((field) => ({ ...field, section: section.id })));

function progress(answers: StoredDraftResponse["answers"]): StoredDraftResponse["progress"] {
  const visible = fields.filter(
    (field) =>
      field.id !== "schematic_visibility" && // Fixture drafts never have a schematic.
      (field.visible_when === null ||
        (answers[field.visible_when.field_id] ?? null) === field.visible_when.value),
  );
  const required = visible.filter((field) => field.required);
  const answered = (id: string) =>
    (answers[id] ?? fields.find((f) => f.id === id)?.default) != null;
  const sections = [...new Set(required.map((field) => field.section))].map((section_id) => {
    const inSection = required.filter((field) => field.section === section_id);
    return {
      section_id,
      required: inSection.length,
      filled: inSection.filter((field) => answered(field.id)).length,
    };
  });
  return {
    sections,
    missing: required.filter((field) => !answered(field.id)).map((field) => field.id),
  };
}

function summary(draft: StoredDraftResponse): DraftSummaryResponse {
  return {
    id: draft.id,
    role: draft.viewer.role,
    inferred: false,
    schema_id: draft.schema_id,
    schema_revision: draft.schema_revision,
    category: draft.category,
    revision: draft.revision,
    status: draft.status,
    origin: draft.origin,
    display_name:
      typeof draft.answers.display_name === "string" ? draft.answers.display_name : null,
    source_build_id: draft.source_build_id ?? null,
    issue_count: 0,
    progress: draft.progress ?? null,
    created_at: draft.created_at,
    updated_at: draft.updated_at,
    expires_at: draft.expires_at,
  };
}

const mediaLimits = {
  max_image_bytes: 50_000_000,
  max_video_bytes: 50_000_000,
  max_schematic_bytes: 16 * 1024 * 1024,
  max_source_bytes: 50_000_000,
  max_images: 8,
  max_videos: 2,
  max_output_bytes: 1,
} satisfies EditDraftResponse["media_limits"];

function newDraft(
  body: DraftCreateRequest,
  source: StoredDraftResponse["answers"] | null,
): StoredDraftResponse {
  const now = new Date().toISOString();
  const answers = source ?? {};
  return {
    viewer: { role: "owner", can_edit: true, can_discard: true },
    id: body.draft_id ?? crypto.randomUUID(),
    schema_id: source ? `${manifest.schema_id}.edit` : manifest.schema_id,
    schema_revision: manifest.revision,
    category: body.category,
    revision: 1,
    status: "editing",
    answers,
    origin: body.origin,
    created_at: now,
    updated_at: now,
    expires_at: new Date(Date.now() + 30 * 86_400_000).toISOString(),
    progress: progress(answers),
    ...(source === null
      ? {}
      : { source_build_id: body.source_build_id, source_revision: 1, source_answers: source }),
  };
}

const json = (body: unknown, status = 200) =>
  Response.json(body, { status, headers: { "Cache-Control": "no-store" } });

/**
 * Answer a draft or submission-form request, or return undefined for other paths.
 * `session` names the signed-in browser, or is null for visitors.
 */
export async function routeDrafts(
  request: Request,
  url: URL,
  session: string | null,
  publicAnswers: (buildId: number) => StoredDraftResponse["answers"] | null,
  build: BuildDetail,
): Promise<Response | undefined> {
  const path = url.pathname;
  if (path.includes("/form/schemas/") && path.includes(".edit/")) {
    const keys = new Set(Object.keys(publicAnswers(1) ?? {}));
    const editSections = (sections: typeof manifest.common_sections) =>
      sections.map((section) => ({
        ...section,
        fields: section.fields.filter((field) => keys.has(field.id)),
      }));
    return json({
      ...manifest,
      schema_id: `${manifest.schema_id}.edit`,
      common_sections: editSections(manifest.common_sections),
      categories: manifest.categories.map((category) => ({
        ...category,
        sections: editSections(category.sections),
      })),
    });
  }
  if (path === "/v1/submissions/form/current" || path.startsWith("/v1/submissions/form/schemas/"))
    return json(manifest);
  const source = /^\/v1\/submissions\/form\/options\/([^/]+)$/.exec(path)?.[1];
  if (source !== undefined)
    return json({
      source,
      category: url.searchParams.get("category") ?? "door",
      revision: 1,
      options: options[source] ?? [],
    } satisfies FormOptionSetResponse);
  if (!path.startsWith("/v1/submissions/drafts")) return undefined;
  if (session === null) return json({ status: 401, code: "UNAUTHORIZED", title: "Sign in" }, 401);
  const owned = drafts.get(session) ?? new Map<string, StoredDraftResponse>();
  drafts.set(session, owned);

  if (path === "/v1/submissions/drafts" && request.method === "GET")
    return json({
      total: owned.size,
      limit: 10,
      can_create: owned.size < 10,
      drafts: owned.values().map(summary).toArray(),
    } satisfies DraftListResponse);
  if (path === "/v1/submissions/drafts" && request.method === "POST") {
    const body = (await request.json()) as DraftCreateRequest;
    if (body.source_build_id != null && (body.iteration_note ?? "") === "") {
      const resumed = owned
        .values()
        .find(
          (draft) => draft.source_build_id === body.source_build_id && draft.status === "editing",
        );
      if (resumed) return json(resumed, 201);
    }
    const source = body.source_build_id == null ? null : publicAnswers(body.source_build_id);
    const draft = newDraft(body, source);
    owned.set(draft.id, draft);
    return json(draft, 201);
  }

  const edited = /^\/v1\/submissions\/drafts\/edits\/(\d+)$/.exec(path)?.[1];
  if (edited !== undefined) {
    const id = Number(edited);
    const saved = owned
      .values()
      .find((draft) => draft.source_build_id === id && draft.status === "editing");
    return json({
      draft:
        saved ??
        newDraft({ category: "door", origin: "web", source_build_id: id }, publicAnswers(id)),
      saved: saved !== undefined,
      media_limits: mediaLimits,
    } satisfies EditDraftResponse);
  }

  const [, id, rest] = /^\/v1\/submissions\/drafts\/([^/]+)(\/.*)?$/.exec(path) ?? [];
  const draft = id === undefined ? undefined : owned.get(id);
  if (draft === undefined) return json({ status: 404, code: "NOT_FOUND", title: "Gone" }, 404);
  if (rest === undefined && request.method === "DELETE") {
    owned.delete(draft.id);
    return new Response(null, { status: 204 });
  }
  if (rest === undefined) return json(draft);
  if (rest === "/changes") {
    const body = (await request.json()) as DraftChangeRequest;
    if (body.base_revision !== draft.revision)
      return json({ status: 412, code: "REVISION_CONFLICT", title: "Changed" }, 412);
    const answers = { ...draft.answers };
    for (const op of body.operations) {
      if (op.kind === "set") answers[op.field_id] = op.value ?? null;
      else answers[op.field_id] = null;
    }
    const next = {
      ...draft,
      answers,
      revision: draft.revision + 1,
      updated_at: new Date().toISOString(),
      progress: progress(answers),
    };
    owned.set(draft.id, next);
    return json({ draft: next, replayed: false });
  }
  if (rest === "/attempts" && draft.source_build_id != null) {
    owned.delete(draft.id);
    return json({
      build_id: draft.source_build_id,
      revision: 2,
      review_vote_id: null,
    } satisfies DraftEditResult);
  }
  if (rest === "/duplicate") {
    const answers = { ...draft.answers };
    delete answers.completion_date;
    delete answers.completion_evidence;
    const copy = { ...draft, id: crypto.randomUUID(), revision: 1, answers };
    owned.set(copy.id, copy);
    return json(copy, 201);
  }
  if (rest === "/category") {
    const { category } = (await request.json()) as DraftCategoryRequest;
    const form = manifest.categories.find((item) => item.code === category);
    const known = new Set(
      [...manifest.common_sections, ...(form?.sections ?? [])].flatMap((section) =>
        section.fields.map((field) => field.id),
      ),
    );
    const source = draft.source_answers;
    // An edit draft has every field of its form, so the ones the new category adds start empty.
    const carry = (from: typeof draft.answers) => ({
      ...(source == null ? {} : Object.fromEntries([...known].map((field) => [field, null]))),
      ...Object.fromEntries(Object.entries(from).filter(([field]) => known.has(field))),
    });
    const next = {
      ...draft,
      category,
      answers: carry(draft.answers),
      ...(source == null ? {} : { source_answers: carry(source) }),
      revision: draft.revision + 1,
    };
    owned.set(draft.id, next);
    return json(next);
  }
  if (rest === "/schematics") return json([]);
  if (rest === "/media")
    return json({
      media: [],
      limits: mediaLimits,
    });
  if (rest === "/build-preview") {
    const name = draft.answers.display_name;
    return json({ ...build, given_name: typeof name === "string" ? name : null });
  }
  if (rest === "/record-preview") {
    // Like the server, a door is named after its opening once both sides are known.
    const { opening_width: width, opening_height: height } = draft.answers;
    const title =
      typeof width === "number" && typeof height === "number" ? `${width}x${height} Door` : "Door";
    return json({
      revision: draft.revision,
      evaluated_at: draft.updated_at,
      missing_fields: [],
      records: [],
      catalogue_name: { formal: { first_line: title, second_line: null }, inline: title },
    } satisfies RecordPreview);
  }
  return undefined;
}
