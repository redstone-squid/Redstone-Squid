import type {
  AccountRef,
  DecisionDetail,
  PermissionNodeDetail,
  RoleDetail,
  ServerDetail,
  PermissionsSubjectResponse,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { accessSubjectRoute, subjectKey } from "@/navigation/access";
import { hoverCard } from "@/ui/overlays/hover-card";

/** Names for the roles, servers and permissions an access page mentions by ID. */
export class AccessDirectory {
  private readonly rolesById: Map<number, RoleDetail>;
  private readonly nodesByName: Map<string, PermissionNodeDetail>;

  constructor(
    readonly roles: RoleDetail[],
    readonly servers: ServerDetail[],
    readonly nodes: PermissionNodeDetail[],
  ) {
    this.rolesById = new Map(roles.map((role) => [role.id, role]));
    this.nodesByName = new Map(nodes.map((node) => [node.name, node]));
  }

  role(id: number | null): RoleDetail | undefined {
    return id === null ? undefined : this.rolesById.get(id);
  }

  node(name: string): PermissionNodeDetail | undefined {
    return this.nodesByName.get(name);
  }

  serverName(id: string): string {
    return this.servers.find((server) => server.guild_id === id)?.name ?? m.accessServer({ id });
  }

  discordRoleName(id: string): string {
    for (const server of this.servers) {
      const role = server.roles.find((item) => item.id === id);
      if (role !== undefined) return `@${role.name}`;
    }
    return m.accessDiscordRole({ id });
  }

  /**
   * Roles the viewer could include in `role`: those they can give out, except itself, one it
   * includes already, one that includes it, or one from another server.
   */
  includable(role: RoleDetail): RoleDetail[] {
    // Follow inclusion edges backwards once, even when roles share many ancestors.
    const parents = new Map<number, number[]>();
    for (const parent of this.roles) {
      for (const child of parent.included_role_ids) {
        const ids = parents.get(child);
        if (ids === undefined) parents.set(child, [parent.id]);
        else ids.push(parent.id);
      }
    }
    const excluded = new Set([role.id]);
    for (const id of excluded) {
      for (const parent of parents.get(id) ?? []) excluded.add(parent);
    }
    for (const child of role.included_role_ids) excluded.add(child);
    return this.roles.filter(
      (other) =>
        other.can_assign &&
        !excluded.has(other.id) &&
        (other.guild_id === null || other.guild_id === role.guild_id),
    );
  }

  /** What decided, such as "From Trusted through @Builders". */
  source({ reason, allowed, trace }: DecisionDetail, subject?: PermissionsSubjectResponse): string {
    if (reason === "owner") return m.accessSourceOwner();
    const rule = trace.find((step) => step.decisive);
    if (rule === undefined) return allowed ? m.accessSourceDefault() : m.accessSourceNone();
    if (rule.origin === "guild_admin_bridge") return m.accessSourceManageServer();
    const held = subject !== undefined && "guild_id" in subject ? null : rule.discord_role_id;
    const discord = held === null ? null : this.discordRoleName(held);
    if (rule.role_id === null)
      return discord === null ? m.accessSourceDirect() : m.accessThrough({ role: discord });
    const role = this.role(rule.role_id)?.name ?? m.accessRoleUnknown();
    return discord === null
      ? m.accessSourceRole({ role })
      : m.accessSourceRoleThrough({ role, discord });
  }

  /** Every permission, group such as `build.**`, and tag a rule can name. */
  patterns(): { value: string; label: string }[] {
    const groups = new Set<string>();
    const tags = new Set<string>();
    for (const node of this.nodes) {
      const parts = node.name.split(".");
      for (let length = 1; length < parts.length; length++)
        groups.add(`${parts.slice(0, length).join(".")}.**`);
      for (const tag of node.tags) tags.add(`@${tag}`);
    }
    return [
      ...this.nodes.map((node) => ({ value: node.name, label: node.description })),
      ...[...groups, ...tags].map((value) => ({ value, label: "" })),
    ];
  }
}

export function expired(rule: { expires_at: string | null }, now: number): boolean {
  return rule.expires_at !== null && Date.parse(rule.expires_at) <= now;
}

export function subjectName(subject: PermissionsSubjectResponse): string {
  if ("guild_id" in subject)
    return subject.name === null
      ? m.accessDiscordRole({ id: subject.discord_role_id })
      : `@${subject.name}`;
  return subject.name ?? m.accessPersonUnknown();
}

export function subjectHref(subject: PermissionsSubjectResponse): string | undefined {
  const key = subjectKey(subject);
  return key === null ? undefined : accessSubjectRoute({ key }).href();
}

/** Where a mention of someone leads: their access page, with a person's creator hover card. */
export function subjectLink(subject: PermissionsSubjectResponse | AccountRef): {
  href?: string;
  hoverCard?: string;
} {
  if ("guild_id" in subject) return { href: subjectHref(subject) };
  return subject.account_id === null
    ? {}
    : { href: subjectHref(subject), hoverCard: hoverCard("creator", subject.account_id) };
}
