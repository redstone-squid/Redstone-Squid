import type {
  DecisionDetail,
  PermissionNodeDetail,
  RoleDetail,
  ServerDetail,
  PermissionsSubjectResponse,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { accessSubjectRoute, subjectKey } from "@/navigation/access";

/** Names for the roles, servers and permissions an access page mentions by ID. */
export class AccessDirectory {
  constructor(
    readonly roles: RoleDetail[],
    readonly servers: ServerDetail[],
    readonly nodes: PermissionNodeDetail[],
  ) {}

  role(id: number | null): RoleDetail | undefined {
    return this.roles.find((role) => role.id === id);
  }

  node(name: string): PermissionNodeDetail | undefined {
    return this.nodes.find((node) => node.name === name);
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
