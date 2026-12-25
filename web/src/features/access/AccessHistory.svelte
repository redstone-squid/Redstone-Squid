<script lang="ts">
  import { formatMessageParts } from "@/locales/format";
  import type { AuditAction, AuditEntryDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { accessPermissionRoute, accessRoleRoute } from "@/navigation/access";
  import Timeline from "@/ui/data/Timeline.svelte";
  import ByPerson from "./ByPerson.svelte";
  import { subjectLink, subjectName, type AccessDirectory } from "./directory";

  /** Permission changes, newest first, each a sentence linking who and what it names. */
  type Props = { entries: AuditEntryDetail[]; directory: AccessDirectory; label: string };
  let { entries, directory, label }: Props = $props();

  type Facts = { subject: string; role: string; other: string; pattern: string };
  const sentences: Record<AuditAction, (facts: Facts) => string> = {
    grant: m.accessLogAllow,
    revoke: m.accessLogRevoke,
    role_create: m.accessLogCreate,
    role_delete: m.accessLogDelete,
    role_withdraw: m.accessLogDelete,
    role_rank: m.accessLogRank,
    role_include: m.accessLogInclude,
    role_exclude: m.accessLogExclude,
    role_pattern_remove: m.accessLogPatternRemove,
    role_compose: m.accessLogCompose,
    role_decompose: m.accessLogDecompose,
    role_assign: m.accessLogAssign,
    role_unassign: m.accessLogUnassign,
  };
  const roleLink = (role: { id: number } | undefined) =>
    role && { href: accessRoleRoute({ id: role.id }).href() };
  const actors = $derived(new Map(entries.map(({ id, actor }) => [id, actor])));
  const items = $derived(
    entries.map((entry) => {
      const role = directory.role(entry.role_id);
      const other = directory.roles.find((item) => item.slug === entry.other_role_slug);
      const sentence =
        entry.action === "grant" && entry.effect !== null && entry.effect !== "allow"
          ? m.accessLogDeny
          : sentences[entry.action];
      const links = {
        subject: entry.subject && subjectLink(entry.subject),
        role: roleLink(role),
        other: roleLink(other),
        pattern:
          entry.pattern !== null && directory.node(entry.pattern) !== undefined
            ? { href: accessPermissionRoute({ name: entry.pattern }).href() }
            : undefined,
      };
      return {
        id: entry.id,
        datetime: entry.at,
        dateLabel: m.accessLogDate({ date: entry.at }),
        title: [
          formatMessageParts(
            {
              subject: entry.subject === null ? "" : subjectName(entry.subject),
              role: role?.name ?? entry.role_slug ?? m.accessRoleUnknown(),
              other: other?.name ?? entry.other_role_slug ?? m.accessRoleUnknown(),
              pattern: entry.pattern ?? "",
            },
            sentence,
          ).map(({ name, value }) => ({ label: value, ...(name === null ? {} : links[name]) })),
        ],
        description:
          entry.expires_at === null
            ? (entry.reason ?? undefined)
            : [m.accessUntil({ date: entry.expires_at }), entry.reason]
                .filter((text) => text !== null)
                .join(" · "),
      };
    }),
  );
</script>

<Timeline {items} {label}>
  {#snippet details({ id })}
    {@const actor = actors.get(Number(id))}
    {#if actor}<ByPerson person={actor} message={m.accessLogBy} />{/if}
  {/snippet}
</Timeline>
