import type { AstroGlobal } from "astro";
import { omit } from "es-toolkit";
import { ApiError } from "@/api-client/api-error";
import { loadEveryPage } from "@/api-client/pagination";
import { errorMessage } from "@/api-client/mutation";
import {
  permissionsAssignmentsList,
  permissionsChangesApply,
  permissionsChangesPreview,
  permissionsGrantsList,
  permissionsNodes,
  permissionsRolesList,
  permissionsServers,
  permissionsSubject,
  suggestionsGet,
} from "@/generated/sdk.gen";
import type {
  AssignmentDetail,
  ChangePreviewDetail,
  ChangesRequest,
  GrantDetail,
  ServerDetail,
  PermissionsSubjectResponse,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import {
  accessChangeRoute,
  accessRoute,
  CHANGE_KINDS,
  EVERYWHERE,
  parseSubjectKey,
  type ChangeKind,
} from "@/navigation/access";
import { load } from "./api";
import { PostedForm } from "./posted-form";
import { requireSession, requireWriteSession, returnPath } from "./session";

type Context = Pick<
  AstroGlobal,
  "cookies" | "locals" | "request" | "url" | "redirect" | "response"
>;
type Change = ChangesRequest["changes"][number];
type SubjectRequest = NonNullable<ReturnType<typeof parseSubjectKey>>;
const PAGE = 50;

/** What every access page names things with, and what the viewer may do. */
export async function loadAccess(context: Context) {
  requireSession(context);
  const client = context.locals.api;
  const [roles, servers, domains] = await Promise.all([
    loadEveryPage((cursor) => permissionsRolesList({ client, query: { cursor, page_size: PAGE } })),
    load(permissionsServers({ client })),
    load(permissionsNodes({ client })),
  ]);
  const permissions = context.locals.session?.permissions ?? [];
  return {
    roles,
    servers,
    nodes: domains.flatMap((domain) => domain.nodes),
    // Outside a server, only the global forms of these permissions allow a change.
    canGrant: permissions.includes("perm.grant.global"),
    canCreateRole: permissions.includes("role.definition.manage"),
    canReadHistory: permissions.includes("perm.audit.view"),
  };
}

/** Stored roles and permissions, of one subject or everyone. */
export async function loadRules(context: Context, subject?: SubjectRequest) {
  const client = context.locals.api;
  const query = {
    page_size: PAGE,
    ...(subject?.kind === "account" && { account_id: [subject.account_id] }),
    ...(subject?.kind === "discord_role" && {
      discord_role_id: [subject.discord_role_id],
      guild_id: [subject.guild_id],
    }),
  };
  const [assignments, grants] = await Promise.all([
    loadEveryPage((cursor) => permissionsAssignmentsList({ client, query: { ...query, cursor } })),
    loadEveryPage((cursor) => permissionsGrantsList({ client, query: { ...query, cursor } })),
  ]);
  return { assignments, grants };
}

export function loadSubject(
  context: Context,
  subject: SubjectRequest,
): Promise<PermissionsSubjectResponse> {
  return load(permissionsSubject({ client: context.locals.api, query: omit(subject, ["kind"]) }));
}

/** Filter the history to one subject. Its `guild_id` would match scopes, not the role's server. */
export function auditSubject(subject: SubjectRequest) {
  return subject.kind === "account"
    ? { account_id: subject.account_id }
    : { discord_role_id: subject.discord_role_id };
}

export type FoundSubject = { key: string; name: string; description: string | null };

/** The Discord roles of `servers` that match, as the subjects of access changes. */
export const discordRoles = (
  servers: ServerDetail[],
  matches: (role: ServerDetail["roles"][number]) => boolean = () => true,
) =>
  servers.flatMap((server) =>
    server.roles.filter(matches).map((role) => ({
      key: `role-${server.guild_id}-${role.id}`,
      name: `@${role.name}`,
      description: m.accessDiscordRoleIn({
        server: server.name ?? m.accessServer({ id: server.guild_id }),
      }),
    })),
  );

/** People and Discord roles matching a name, handle or Discord ID. */
export async function findSubjects(
  context: Context,
  servers: ServerDetail[],
  query: string,
  { exactRoles = false } = {},
): Promise<FoundSubject[]> {
  const wanted = query.replace(/^@/, "").toLocaleLowerCase();
  if (wanted === "") return [];
  const roles = discordRoles(servers, ({ id, name }) => {
    const text = name.toLocaleLowerCase();
    return id === wanted || (exactRoles ? text === wanted : text.includes(wanted));
  });
  try {
    const people = await load(
      suggestionsGet({
        client: context.locals.api,
        path: { source: "accounts" },
        query: { q: wanted, limit: 10 },
      }),
    );
    return [
      ...people.items.map((person) => ({
        key: `person-${person.value}`,
        name: person.label,
        description: person.description,
      })),
      ...roles,
    ];
  } catch (caught) {
    // Naming people needs a permission of its own; Discord roles do not.
    if (ApiError.from(caught).status === 403) return roles;
    throw caught;
  }
}

const FIELDS = [
  "kind",
  "subject",
  "who",
  "role",
  "other",
  "pattern",
  "effect",
  "scope",
  "expires",
  "reason",
  "mode",
  "rank",
  "return",
] as const;
type ChangeFields = Record<(typeof FIELDS)[number], string>;

/** Changes with something to fill in. The rest go straight to their review. */
const FORMS: ReadonlySet<ChangeKind> = new Set([
  "assign",
  "grant",
  "pattern-add",
  "include-add",
  "rank",
]);

/**
 * One change to someone's access or to a role, on its way from the form through the review to
 * being saved. The review names the revision it was worked out for, and saving is refused
 * when permissions changed since; the page then shows a fresh review.
 */
export async function loadAccessChange(context: Context) {
  const headers = requireWriteSession(context);
  const client = context.locals.api;
  const post = context.request.method === "POST" ? await PostedForm.read(context.request) : null;
  const fields = Object.fromEntries(
    FIELDS.map((name) => [
      name,
      post === null ? (context.url.searchParams.get(name) ?? "") : post.text(name),
    ]),
  ) as ChangeFields;
  const kind = CHANGE_KINDS.find((item) => item === fields.kind);
  if (kind === undefined) throw new ApiError(404);
  const access = await loadAccess(context);
  const from = fields.return === "" ? accessRoute.href() : returnPath(fields.return);

  const role = access.roles.find((item) => String(item.id) === fields.role);
  const other = access.roles.find((item) => String(item.id) === fields.other);
  for (const [value, found] of [
    [fields.role, role],
    [fields.other, other],
  ] as const)
    if (value !== "" && found === undefined) throw new ApiError(404);
  const picking = fields.subject === "" && (kind === "assign" || kind === "grant");
  let candidates: FoundSubject[] = [];
  let failure: string | null = null;
  const wantsReview = post === null ? !FORMS.has(kind) : post.text("step") !== "edit";
  if (picking && wantsReview) {
    candidates = await findSubjects(context, access.servers, fields.who, { exactRoles: true });
    const [only] = candidates;
    if (only === undefined) failure = m.accessNobodyFound();
    else if (candidates.length === 1) fields.subject = only.key;
  }
  const request = fields.subject === "" ? null : parseSubjectKey(fields.subject);
  if (fields.subject !== "" && request === null) throw new ApiError(404);
  const [subject, rules] =
    request === null
      ? [null, null]
      : await Promise.all([loadSubject(context, request), loadRules(context, request)]);

  // A Discord role only exists in its own server, so its rules never need a wider scope.
  const scope =
    fields.scope !== ""
      ? fields.scope === EVERYWHERE
        ? null
        : fields.scope
      : request?.kind === "discord_role" && FORMS.has(kind)
        ? request.guild_id
        : null;
  const current = currentRule(kind, fields, scope, rules);
  // Editing starts from what is stored.
  if (post === null && current !== null) {
    fields.expires = current.expires_at?.slice(0, 10) ?? "";
    fields.reason = current.reason ?? "";
  }

  let preview: ChangePreviewDetail | null = null;
  let stale = false;
  if (wantsReview && failure === null && (request !== null || !picking)) {
    const home = access.servers.find((server) => server.home)?.guild_id;
    const review = async (changes: Change[]) =>
      load(
        permissionsChangesPreview({
          client,
          headers,
          body: { changes, guild_id: request?.kind === "account" ? home : undefined },
        }),
      );
    try {
      const changes = buildChanges(kind, fields, request, scope, rules);
      if (post?.text("step") === "save") {
        try {
          await load(
            permissionsChangesApply({
              client,
              headers,
              body: { changes, revision: post.id("revision") },
            }),
          );
          const back = new URL(from, context.url);
          back.searchParams.set("done", kind);
          return context.redirect(`${back.pathname}${back.search}${back.hash}`, 303);
        } catch (caught) {
          if (ApiError.from(caught).status !== 409) throw caught;
          stale = true;
        }
      }
      preview = await review(changes);
    } catch (caught) {
      const error = ApiError.from(caught);
      if (error.status === 401 || post === null) throw error;
      failure = errorMessage(error);
      context.response.status = error.status;
    }
  }
  if (failure !== null && context.response.status === 200) context.response.status = 422;
  return {
    access,
    kind,
    fields,
    from,
    role: role ?? null,
    other: other ?? null,
    subject,
    scope,
    current,
    candidates: request === null ? candidates : [],
    preview,
    stale,
    failure,
    action: accessChangeRoute.href(),
  };
}

type Rules = Awaited<ReturnType<typeof loadRules>> | null;

/** The rule that a role or permission given with these fields would replace. */
function currentRule(
  kind: ChangeKind,
  fields: ChangeFields,
  scope: string | null,
  rules: Rules,
): AssignmentDetail | GrantDetail | null {
  if (rules === null) return null;
  if (kind === "assign")
    return (
      rules.assignments.find(
        (item) => String(item.role_id) === fields.role && item.scope_guild_id === scope,
      ) ?? null
    );
  if (kind === "grant")
    return (
      rules.grants.find(
        (item) => item.pattern === fields.pattern && item.scope_guild_id === scope,
      ) ?? null
    );
  return null;
}

function buildChanges(
  kind: ChangeKind,
  fields: ChangeFields,
  subject: SubjectRequest | null,
  scope: string | null,
  rules: Rules,
): Change[] {
  const form = new PostedForm(new FormData());
  for (const [name, value] of Object.entries(fields)) form.data.set(name, value);
  const terms = {
    scope_guild_id: scope,
    // The last day counts in full.
    expires_at: fields.expires === "" ? null : `${fields.expires}T23:59:59Z`,
    reason: form.optional("reason"),
  };
  const who = () => {
    if (subject === null) throw new ApiError(400);
    return subject;
  };
  switch (kind) {
    case "assign": {
      return [{ kind, subject: who(), role_id: form.id("role"), ...terms }];
    }
    case "unassign": {
      return [{ kind, subject: who(), role_id: form.id("role"), scope_guild_id: scope }];
    }
    case "grant": {
      const effect = fields.effect === "deny" ? "deny" : "allow";
      return [{ kind, subject: who(), pattern: form.required("pattern"), effect, ...terms }];
    }
    case "revoke": {
      return [{ kind, subject: who(), pattern: form.required("pattern"), scope_guild_id: scope }];
    }
    case "clear": {
      const target = who();
      return [
        ...(rules?.assignments ?? []).map(({ role_id, scope_guild_id }) => ({
          kind: "unassign" as const,
          subject: target,
          role_id,
          scope_guild_id,
        })),
        // Denials keep someone out, so they stay.
        ...(rules?.grants ?? [])
          .filter((grant) => grant.effect === "allow")
          .map((grant) => ({
            kind: "revoke" as const,
            subject: target,
            pattern: grant.pattern,
            scope_guild_id: grant.scope_guild_id,
          })),
      ];
    }
    case "pattern-add":
    case "pattern-remove": {
      return [
        {
          kind: "role_pattern",
          role_id: form.id("role"),
          pattern: form.required("pattern"),
          mode:
            kind === "pattern-remove" ? null : fields.mode === "exclude" ? "exclude" : "include",
        },
      ];
    }
    case "include-add":
    case "include-remove": {
      return [
        {
          kind: "role_include",
          role_id: form.id("role"),
          other_role_id: form.id("other"),
          included: kind === "include-add",
        },
      ];
    }
    case "rank": {
      return [{ kind: "role_rank", role_id: form.id("role"), rank: form.integer("rank") }];
    }
    case "delete-role": {
      return [{ kind: "role_delete", role_id: form.id("role") }];
    }
  }
}
