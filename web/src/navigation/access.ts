import { integer, oneOf, parseUuid, text } from "./query";
import { defineDynamicRoute, defineRoute } from "./route";

/** The ways an access page can change permissions, each a form or a review on `/admin/access/change`. */
export const CHANGE_KINDS = [
  "assign",
  "unassign",
  "grant",
  "revoke",
  "clear",
  "pattern-add",
  "pattern-remove",
  "include-add",
  "include-remove",
  "rank",
  "delete-role",
] as const;
export type ChangeKind = (typeof CHANGE_KINDS)[number];

/** `done` names the change that was just saved, so the page can confirm it. */
const done = oneOf([...CHANGE_KINDS, "create-role"]);

export const accessRoute = defineRoute("/admin/access", { q: text, done });
export const accessHistoryRoute = defineRoute("/admin/access/history", {
  subject: text,
  role: integer,
  page: integer,
});
/** A person's or Discord role's access, by `subjectKey`. `node` and `where` ask about one permission. */
export const accessSubjectRoute = defineDynamicRoute("/admin/access/subjects/:key", {
  node: text,
  where: text,
  done,
});
export const accessRoleRoute = defineDynamicRoute("/admin/access/roles/:id", { done });
export const newAccessRoleRoute = defineRoute("/admin/access/roles/new");
export const accessPermissionRoute = defineDynamicRoute("/admin/access/permissions/:name", {
  done,
});

/** The `scope` of a rule that is not limited to a server. */
export const EVERYWHERE = "everywhere";

/** Fields a link can fill in. `return` is the page to return to. */
export const accessChangeRoute = defineRoute("/admin/access/change", {
  kind: oneOf(CHANGE_KINDS),
  subject: text,
  role: integer,
  other: integer,
  pattern: text,
  effect: oneOf(["allow", "deny"]),
  scope: text,
  return: text,
});

type SubjectIdentity =
  { account_id: string | null } | { guild_id: string; discord_role_id: string };
type SubjectRequest =
  | { kind: "account"; account_id: string }
  | { kind: "discord_role"; guild_id: string; discord_role_id: string };

/** Name a subject in a URL or form field. Null for an account that was merged away. */
export function subjectKey(subject: SubjectIdentity): string | null {
  if ("guild_id" in subject) return `role-${subject.guild_id}-${subject.discord_role_id}`;
  return subject.account_id === null ? null : `person-${subject.account_id}`;
}

export function parseSubjectKey(key: string): SubjectRequest | null {
  const [, guild_id, discord_role_id] = /^role-(\d{1,20})-(\d{1,20})$/.exec(key) ?? [];
  if (guild_id !== undefined && discord_role_id !== undefined)
    return { kind: "discord_role", guild_id, discord_role_id };
  if (!key.startsWith("person-")) return null;
  const account_id = parseUuid(key.slice("person-".length));
  return account_id === undefined ? null : { kind: "account", account_id };
}
