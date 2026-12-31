import type { APIContext } from "astro";
import type { Client } from "@/generated/client";
import { ApiError } from "@/api-client/api-error";
import {
  buildsGet,
  buildsRequestedChangesGet,
  buildSchematicSharingList,
  submissionDraftOpenEdit,
  submissionDraftRebase,
  submissionDraftRecordPreview,
  submissionFormCurrent,
  submissionFormOptionsGet,
  submissionFormRevisionGet,
  submissionMediaList,
  submissionSchematicList,
  submissionsGet,
} from "@/generated/sdk.gen";
import type {
  BuildDetail,
  DraftMediaLimitsResponse,
  StoredDraftResponse,
  TimelineEntry,
} from "@/generated/types.gen";
import { buildName } from "@/features/catalogue/builds/presentation";
import { editionLabel, releaseRangeText } from "@/features/catalogue/releases";
import { WEB_CAPABILITIES, type OptionSets } from "@/features/submissions/draft-form";
import type { EditTarget, RequestedChanges } from "@/features/submissions/edit-target";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages.gen";
import { decisionReasonGuidanceLabel, decisionReasonLabel } from "@/locales/vocabulary.gen";
import { buildRoute, submissionRoute } from "@/navigation/builds";
import { load } from "@/server/api";
import { writeHeaders } from "@/server/session";

const SHARING_FIELDS = new Set(["schematic_visibility", "schematic_license", "rights_attestation"]);

/** The changes staff asked for, worded here so the editor bundle carries no reason vocabulary. */
function requestedChanges(entry: TimelineEntry): RequestedChanges {
  const fields: Record<string, string[]> = {};
  const reasons = entry.reasons.map((reason) => {
    const title = decisionReasonLabel(reason.code) ?? reason.code;
    for (const field of reason.fields ?? []) (fields[field] ??= []).push(title);
    const guidance = decisionReasonGuidanceLabel(reason.code) ?? "";
    return m.conversationReason({ reason: title, guidance });
  });
  return {
    reasons,
    message: entry.body,
    fields: Object.fromEntries(
      Object.entries(fields).map(([id, titles]) => [
        id,
        m.draftFieldRequested({ reasons: formatList(titles) }),
      ]),
    ),
  };
}

/** Only the build's maintainers and staff who discuss it read its requested changes. */
async function loadRequestedChanges(
  client: Client,
  headers: { Cookie: string },
  buildId: number,
): Promise<TimelineEntry | null> {
  try {
    return await load(buildsRequestedChangesGet({ client, headers, path: { build_id: buildId } }));
  } catch (caught) {
    if (caught instanceof ApiError && caught.status === 404) return null;
    throw caught;
  }
}

/** The build an edit draft changes. One still in review is only on its submission. */
async function loadSource(
  client: Client,
  headers: { Cookie: string },
  { source_build_id: buildId, source_submission_id: submissionId }: StoredDraftResponse,
) {
  if (buildId == null) return null;
  if (submissionId != null) {
    const path = { submission_id: submissionId };
    const { build } = await load(submissionsGet({ client, headers, path }));
    if (build?.status === "pending")
      return { build, pending: true, href: submissionRoute({ id: submissionId }).href() };
  }
  const build = await load(buildsGet({ client, headers, path: { build_id: buildId } }));
  return { build, pending: false, href: buildRoute({ id: buildId }).href() };
}

/**
 * Load the visitor's edit of a pending build, to change it on its review page: the one they have
 * saved, brought up to date with the build, or else an unsaved one.
 */
export async function loadReviewEditor(
  context: Pick<APIContext, "cookies" | "locals">,
  headers: { Cookie: string },
  build: BuildDetail,
  href: string,
) {
  const client = context.locals.api;
  const opened = await load(
    submissionDraftOpenEdit({
      client,
      headers,
      path: { build_id: build.id },
      query: { client_capabilities: WEB_CAPABILITIES },
    }),
  );
  const { saved, media_limits: limits } = opened;
  let { draft } = opened;
  const writes = writeHeaders(context);
  if (saved && writes !== undefined && draft.source_revision !== build.revision)
    draft = await load(
      submissionDraftRebase({
        client,
        headers: writes,
        path: { draft_id: draft.id },
        body: { base_revision: draft.revision },
      }),
    );
  const loaded = await loadDraftEditor(client, headers, draft, saved ? undefined : limits, {
    build,
    pending: true,
    href,
  });
  // Always set: the draft edits a build.
  if (loaded.edit === undefined) throw new Error("The draft edits no build.");
  return { ...loaded, edit: loaded.edit, draft, unsaved: !saved };
}

/**
 * Load what the draft editor shows besides the draft: its pinned form and option sets, its
 * files, and the record preview, or for an edit draft the build it edits. The draft pages share
 * this. An unsaved draft has no files yet, only the `limits` on what it may upload. `source` is
 * the build being edited, when the page has it already.
 */
export async function loadDraftEditor(
  client: Client,
  headers: { Cookie: string },
  draft: StoredDraftResponse,
  limits?: DraftMediaLimitsResponse,
  source?: { build: BuildDetail; pending: boolean; href: string },
) {
  const path = { draft_id: draft.id };
  const manifest = await load(
    submissionFormRevisionGet({
      client,
      path: { schema_id: draft.schema_id, revision: draft.schema_revision },
    }),
  );
  const category = manifest.categories.find((item) => item.code === draft.category);
  const categoryLabel = category?.label ?? draft.category;
  const sources = [
    ...new Set(
      [...manifest.common_sections, ...(category?.sections ?? [])].flatMap((section) =>
        section.fields.flatMap((field) =>
          field.option_source == null ? [] : [field.option_source],
        ),
      ),
    ),
  ];
  const sourceId = draft.source_build_id;
  const editing = sourceId != null;
  const [options, target, files, records, schematics, submitManifest, requested] =
    await Promise.all([
      Promise.all(
        sources.map(async (source) => {
          const set = await load(
            submissionFormOptionsGet({
              client,
              path: { source },
              query: { category: draft.category },
            }),
          );
          return [source, set.options] as const;
        }),
      ).then((entries): OptionSets => Object.fromEntries(entries)),
      source ?? loadSource(client, headers, draft),
      limits
        ? { schematics: [], media: { limits, media: [] } }
        : Promise.all([
            load(submissionSchematicList({ client, headers, path })),
            load(submissionMediaList({ client, headers, path })),
          ]).then(([schematics, media]) => ({ schematics, media })),
      editing ? null : load(submissionDraftRecordPreview({ client, headers, path })),
      editing
        ? load(buildSchematicSharingList({ client, headers, path: { build_id: sourceId } }))
        : [],
      editing ? load(submissionFormCurrent({ client })) : null,
      editing ? loadRequestedChanges(client, headers, sourceId) : null,
    ]);
  const build = target?.build ?? null;
  const own = manifest.categories.find((item) => item.code === build?.category.toLowerCase());
  const moved = own !== undefined && own.code !== draft.category;
  const edit: EditTarget | undefined = target
    ? {
        name: buildName(target.build),
        href: target.href,
        pending: target.pending,
        fixedCategory: target.pending && target.build.viewer?.can_change_category !== true,
        mode:
          moved && !target.build.viewer?.can_change_category
            ? "propose"
            : (target.build.viewer?.edit_mode ?? "propose"),
        ...(moved ? { category: { before: own.label, after: categoryLabel } } : {}),
        media: target.build.media.filter((item) => item.upload_id != null),
        schematics,
        testedReleases: (target.build.compatibility_evidence ?? []).flatMap((run) =>
          run.result === "works" && run.only_on == null
            ? run.evidence
                .filter((part) => part.origin === "attested" && !part.server_only)
                .map((part) => ({
                  edition: part.releases.first.edition,
                  label: m.buildEditionReleases({
                    edition: editionLabel(part.releases.first.edition),
                    releases: releaseRangeText(part.releases, true),
                  }),
                }))
            : [],
        ),
        sharing:
          submitManifest?.common_sections
            .flatMap((section) => section.fields)
            .filter((field) => SHARING_FIELDS.has(field.id)) ?? [],
        ...(requested ? { requested: requestedChanges(requested) } : {}),
      }
    : undefined;
  const name = typeof draft.answers.display_name === "string" ? draft.answers.display_name : "";
  const generated = records?.catalogue_name?.inline ?? "";
  const title =
    edit !== undefined
      ? m.draftEditingTitle({ build: edit.name })
      : ([name, generated].find((text) => text !== "") ??
        m.draftUntitled({ category: categoryLabel }));
  return { title, manifest, options, categoryLabel, build, edit, files, records };
}
