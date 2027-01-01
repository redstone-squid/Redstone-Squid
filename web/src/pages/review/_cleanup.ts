import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { WEB_CAPABILITIES } from "@/api-client/draft-capabilities";
import { errorMessage } from "@/api-client/mutation";
import { corrections } from "@/features/catalogue/review/corrections";
import {
  fileField,
  isDismissal,
  NEW_BUILD,
  DISMISSALS,
  postFiles,
  reasonField,
} from "@/features/catalogue/review/files";
import type { Client } from "@/generated/client";
import {
  buildsGet,
  buildsUpdate,
  catalogueIssue,
  catalogueReviewCandidate,
  catalogueReviewIndex,
  catalogueReviewSave,
  catalogueReviewSplit,
  catalogueReviewUndo,
  reviewQueueItems,
  submissionDraftCreate,
} from "@/generated/sdk.gen";
import type {
  BuildDetail,
  CatalogueIssue,
  QueueBuild,
  ReviewItem,
  ReviewPatch,
} from "@/generated/types.gen";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages-workspace.gen";
import { draftRoute } from "@/navigation/builds";
import { parseUuid } from "@/navigation/query";
import { filesRoute, questionsRoute, reviewCounts } from "@/navigation/review";
import { load } from "@/server/api";
import { PostedForm } from "@/server/posted-form";
import { reviewListHidden } from "@/server/review-list";
import { requireSession, requireWriteSession } from "@/server/session";

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;
/** Rows of the list beside the item, around the open one. */
const LISTED = 50;

const NOTICES = {
  saved: m.issueSaved,
  undone: m.workspaceUndone,
  added: m.filesAdded,
  merged: m.issueMerged,
};
const isNotice = (value: string): value is keyof typeof NOTICES => Object.hasOwn(NOTICES, value);

/**
 * Save every change together and return the receipt that undoes them. The save has its own
 * idempotency key, as it can follow another write from the same form.
 */
async function save(
  client: Client,
  writes: Record<string, string>,
  changes: ReviewPatch[],
): Promise<string> {
  const headers = { ...writes, "Idempotency-Key": crypto.randomUUID() };
  const { receipt } = await load(catalogueReviewSave({ client, headers, body: { changes } }));
  return receipt;
}

/** What the two pages share: access, the open item's place and list, and undoing a save. */
function cleanupPage(context: Context, route: typeof filesRoute) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const { counts } = context.locals.session ?? {};
  if (!Object.hasOwn(reviewCounts(counts?.review_queues), "files")) throw new ApiError(403);
  const { page = 1, list, done = "", receipt, draft } = route.read(context.url);
  if (page < 1) throw new ApiError(400);
  const hidden = reviewListHidden(context, list);
  const navigation = route.at(context.url);
  const posting = context.request.method === "POST";
  const at = (target: number, query: { done?: string; receipt?: string; draft?: string } = {}) =>
    navigation.update({
      page: target === 1 ? null : target,
      list: null,
      done: query.done ?? null,
      receipt: query.receipt ?? null,
      draft: query.draft ?? null,
    });
  return {
    client,
    headers,
    page,
    at,
    posting,
    receipt,
    view: (total: number, selected = page) => {
      const start = Math.floor((selected - 1) / LISTED) * LISTED;
      return {
        counts: reviewCounts(counts?.review_queues),
        hidden,
        receipt,
        draftHref: parseUuid(draft) === undefined ? null : draftRoute({ id: draft ?? "" }).href(),
        notice: !posting && isNotice(done) ? NOTICES[done]() : null,
        position: total === 0 ? null : { current: selected, total },
        previousHref: selected > 1 ? at(selected - 1) : null,
        nextHref: selected < total ? at(selected + 1) : null,
        toggle: { hidden, href: navigation.update({ list: hidden ? "shown" : "hidden" }) },
        list: { start, end: Math.min(start + LISTED, total) },
      };
    },
    /** A page past the end, as after deciding the last item, or null. */
    beyond: (total: number) =>
      page > 1 && page > total ? context.redirect(at(Math.max(total, 1)), 303) : null,
    /** Undo the last save or start a separate build, or return null for the page's own actions. */
    async shared(form: PostedForm, writes: Record<string, string>): Promise<Response | null> {
      const action = form.text("action");
      if (action === "undo") {
        await load(
          catalogueReviewUndo({
            client,
            headers: writes,
            path: { receipt: form.required("receipt") },
          }),
        );
        return context.redirect(at(page, { done: "undone" }), 303);
      }
      if (action !== "split") return null;
      const draft = await load(
        submissionDraftCreate({
          client,
          headers: writes,
          body: {
            origin: "web",
            category: form.required("category"),
            source_build_id: form.id("build_id"),
            split_revision: form.id("revision"),
            client_capabilities: WEB_CAPABILITIES,
          },
        }),
      );
      return context.redirect(draftRoute({ id: draft.id }).href(), 303);
    },
  };
}

type Failure = { message: string; status: number; values: Record<string, string[]> };
/** Keep what a refused form had entered, so the page can show it again. */
function refused(caught: unknown, form: PostedForm): Failure {
  const error = ApiError.from(caught);
  if (error.status === 401) throw error;
  return {
    message:
      (error.status === 409 && !error.problem) || error.conflict
        ? m.workspaceStale()
        : errorMessage(error),
    status: error.status,
    values: Object.fromEntries(form.data.keys().map((name) => [name, form.texts(name)])),
  };
}

/** What the files posted for each build decide: publish it there, or say why not. */
function sortedFiles(issues: CatalogueIssue[], form: PostedForm): ReviewPatch[] {
  const assigned = new Map(
    postFiles(issues).map(({ identity, candidates }) => {
      const selected = form.texts(fileField(identity)).map(Number);
      if (selected.some((id) => id !== NEW_BUILD && !candidates.includes(id)))
        throw new ApiError(409);
      return [identity, selected] as const;
    }),
  );
  return issues.flatMap(({ id, revision, attachments }) => {
    const assign: string[] = [];
    const exclude: Record<string, string> = {};
    for (const { identity } of attachments) {
      const builds = assigned.get(identity) ?? [];
      const reason = form.text(reasonField(identity));
      if (builds.includes(id)) assign.push(identity);
      else if (builds.length > 0)
        exclude[identity] = builds.every((build) => build === NEW_BUILD)
          ? m.filesMoved()
          : m.workspaceWrong();
      else if (isDismissal(reason)) exclude[identity] = DISMISSALS[reason]();
    }
    return assign.length + Object.keys(exclude).length > 0
      ? [{ build_id: id, revision, assign, exclude }]
      : [];
  });
}

/** Loading for `/review/files`: one post's unsorted files and the builds they might show. */
export async function loadFiles(context: Context) {
  const cleanup = cleanupPage(context, filesRoute);
  const { client, headers, page, at } = cleanup;
  const index = await load(catalogueReviewIndex({ client, headers }));
  const groups = index.groups.filter(({ topic }) => topic === "attachments");
  const form = cleanup.posting ? await PostedForm.read(context.request) : null;
  // Earlier posts can leave the queue while the reviewer is choosing files.
  const posted = form?.texts("build") ?? [];
  const ids = posted.map((value) => Number(value.split(":")[0]));
  const position =
    ids.length === 0
      ? page
      : groups.findIndex(
          (candidate) =>
            candidate.builds.length === ids.length &&
            candidate.builds.every((id, i) => id === ids[i]),
        ) + 1;
  const current = position === 0 ? Math.min(page, Math.max(groups.length, 1)) : position;
  const beyond = cleanup.beyond(groups.length);
  if (!form && beyond) return beyond;
  const group = groups[current - 1];
  const [issues, builds] = await Promise.all([
    Promise.all(
      (group?.builds ?? []).map((id) =>
        load(catalogueIssue({ client, headers, path: { build_id: id } })),
      ),
    ),
    Promise.all(
      (group?.builds ?? []).map((id) =>
        load(buildsGet({ client, headers, path: { build_id: id } })),
      ),
    ),
  ]);
  const files = postFiles(issues);

  let failure: Failure | null = null;
  if (form) {
    const writes = requireWriteSession(context);
    try {
      const answered = await cleanup.shared(form, writes);
      if (answered) return answered;
      if (form.text("action") === "add") {
        const [source = 0, source_revision = 0] = form.required("source").split(":").map(Number);
        const target = await load(
          buildsGet({ client, headers, path: { build_id: form.id("target") } }),
        );
        const { receipt } = await load(
          catalogueReviewCandidate({
            client,
            headers: writes,
            body: {
              source,
              source_revision,
              attachment: form.required("attachment"),
              target: target.id,
              target_revision: target.revision,
            },
          }),
        );
        return context.redirect(at(current, { done: "added", receipt }), 303);
      }
      // The boxes were ticked against these revisions, and the queue may have moved since.
      const shown = issues.map(({ id, revision }) => `${id}:${revision}`);
      if (position === 0 || shown.length === 0 || posted.join() !== shown.join())
        throw new ApiError(409);
      const changes = sortedFiles(issues, form);
      const split = issues.find(({ id }) => String(id) === form.text("split"));
      // The draft comes first: it can only take files while they are unsorted.
      const draft =
        split === undefined
          ? undefined
          : await load(
              catalogueReviewSplit({
                client,
                headers: writes,
                body: {
                  source: split.id,
                  source_revision: split.revision,
                  draft_id: form.required("draft"),
                  client_capabilities: WEB_CAPABILITIES,
                  files: files.flatMap(({ identity, build }) =>
                    form.texts(fileField(identity)).includes(String(NEW_BUILD))
                      ? [{ build_id: build, attachment: identity }]
                      : [],
                  ),
                },
              }),
            );
      if (changes.length === 0 && draft !== undefined)
        return context.redirect(at(current, { draft: draft.draft_id }), 303);
      if (changes.length === 0) throw new ApiError(400);
      const receipt = await save(client, writes, changes);
      // A post leaves the queue once every file is sorted, which brings the next one here.
      const decided = changes.reduce(
        (total, { assign = [], exclude = {} }) =>
          total + assign.length + Object.keys(exclude).length,
        0,
      );
      const all = issues.reduce((total, { attachments }) => total + attachments.length, 0);
      const next = decided === all ? current : (current % groups.length) + 1;
      return context.redirect(at(next, { done: "saved", receipt, draft: draft?.draft_id }), 303);
    } catch (caught) {
      failure = refused(caught, form);
    }
  }
  const view = cleanup.view(groups.length, current);
  const byId = new Map(index.builds.map((build) => [build.id, build]));
  return {
    ...view,
    failure,
    sources: new Map(issues.flatMap(({ sources }) => sources).map((item) => [item.link, item]))
      .values()
      .toArray(),
    files,
    builds,
    draft: crypto.randomUUID(),
    rows: groups.slice(view.list.start, view.list.end).map(({ builds: ids, count }, offset) => {
      const first = byId.get(ids[0] ?? 0);
      return {
        id: String(view.list.start + offset + 1),
        title: formatList(first?.creators ?? []),
        detail: m.filesListed({ files: count, builds: ids.length }),
        date: first?.date,
        href: at(view.list.start + offset + 1),
        current: view.list.start + offset + 1 === current,
      };
    }),
  };
}

const isAsked = ({ notes, questions, conflict }: QueueBuild) =>
  notes.length > 0 || questions.length > 0 || conflict;

type Question = {
  build: BuildDetail;
  /** What the import or the description cleanup couldn't settle, and the evidence for it. Null for a door without its sizes. */
  issue: CatalogueIssue | null;
  needs: NonNullable<ReviewItem["needs"]>;
};

/**
 * Loading for `/review/questions`: a build whose post and facts disagree, or after those a door
 * that doesn't say what sizes it supports.
 */
export async function loadQuestions(context: Context) {
  const cleanup = cleanupPage(context, questionsRoute);
  const { client, headers, page, at } = cleanup;
  const index = await load(catalogueReviewIndex({ client, headers }));
  const asked = index.builds.filter(isAsked);
  const start = Math.floor((page - 1) / LISTED) * LISTED;
  const doors = (offset: number, page_size: number) =>
    load(
      reviewQueueItems({
        client,
        headers,
        path: { queue_key: "sizes" },
        query: { offset, page_size },
      }),
    );
  // The doors come after the questions, so a list can hold the end of one and start of the other.
  const listed = await doors(Math.max(0, start - asked.length), LISTED);
  const total = asked.length + listed.total;
  const beyond = cleanup.beyond(total);
  if (beyond) return beyond;

  const open = asked[page - 1];
  const door =
    open === undefined
      ? listed.items[page - 1 - asked.length - Math.max(0, start - asked.length)]
      : undefined;
  const id = open?.id ?? door?.build?.id;
  const [build, issue] = await Promise.all([
    id === undefined ? null : load(buildsGet({ client, headers, path: { build_id: id } })),
    open === undefined
      ? null
      : load(catalogueIssue({ client, headers, path: { build_id: open.id } })),
  ]);
  const question: Question | null = build && { build, issue, needs: door?.needs ?? [] };

  let failure: Failure | null = null;
  if (cleanup.posting) {
    const writes = requireWriteSession(context);
    const form = await PostedForm.read(context.request);
    try {
      const answered = await cleanup.shared(form, writes);
      if (answered) return answered;
      if (!build || !issue) throw new ApiError(409);
      if (form.id("build_id") !== build.id || form.id("revision") !== build.revision)
        throw new ApiError(409);
      let { revision } = build;
      if (form.text("action") === "answer") {
        const typed = corrections(build, form.data);
        if (!typed.valid) {
          failure = {
            ...refused(new ApiError(422), form),
            message: m.submissionMeasurementInvalid(),
          };
        } else if (typed.changes !== null) {
          ({ revision } = await load(
            buildsUpdate({
              client,
              headers: { ...writes, "If-Match": `"build-${build.id}-r${revision}"` },
              path: { build_id: build.id },
              body: typed.changes,
            }),
          ));
        }
      }
      if (failure === null) {
        const resolve = issue.notes.map((_, note) => note);
        const questions =
          issue.questions.length === 0
            ? null
            : form.text("action") === "answer"
              ? "actioned"
              : "dismissed";
        // This takes the build out of the queue unless its volumes still disagree.
        const receipt =
          resolve.length > 0 || questions !== null
            ? await save(client, writes, [{ build_id: build.id, revision, resolve, questions }])
            : null;
        const corrected = revision !== build.revision;
        const saved = corrected || receipt !== null;
        const after = await load(catalogueReviewIndex({ client, headers }));
        const stays = after.builds.some((item) => item.id === build.id && isAsked(item));
        return context.redirect(
          at(stays ? (page % total) + 1 : page, {
            done: saved ? "saved" : undefined,
            // Undoing would bring back the question but not the measurements.
            receipt: corrected ? undefined : (receipt ?? undefined),
          }),
          303,
        );
      }
    } catch (caught) {
      failure = refused(caught, form);
    }
  }
  const view = cleanup.view(total);
  const rows = [
    ...asked.slice(view.list.start, view.list.end).map(({ id: build_id, notes, questions }) => ({
      id: build_id,
      title: `#${build_id}`,
      detail: notes[0] ?? questions[0]?.question ?? m.issueConflict(),
    })),
    ...listed.items.flatMap(({ build: listedDoor }) =>
      listedDoor
        ? [
            {
              id: listedDoor.id,
              title: `#${listedDoor.id}`,
              detail: m.questionsSizes(),
            },
          ]
        : [],
    ),
  ].slice(0, LISTED);
  return {
    ...view,
    failure,
    question,
    canMerge: context.locals.session?.permissions.includes("build.submission.reject") === true,
    rows: rows.map((row, offset) => ({
      ...row,
      id: String(view.list.start + offset + 1),
      date: undefined,
      href: at(view.list.start + offset + 1),
      current: view.list.start + offset + 1 === page,
    })),
  };
}
