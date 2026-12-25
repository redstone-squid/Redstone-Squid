<script lang="ts">
  import type { AuditAction, AuditEntryDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { accessRoleRoute } from "@/navigation/access";
  import Timeline from "@/ui/data/Timeline.svelte";
  import { subjectHref, subjectName, type AccessDirectory } from "./directory";

  /** Permission changes, newest first, each a sentence linked to who or what it changed. */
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
  const items = $derived(
    entries.map((entry) => {
      const role = directory.role(entry.role_id);
      const sentence =
        entry.action === "grant" && entry.effect !== null && entry.effect !== "allow"
          ? m.accessLogDeny
          : sentences[entry.action];
      const actor = entry.actor?.name;
      return {
        id: entry.id,
        datetime: entry.at,
        dateLabel:
          actor == null
            ? m.accessLogDate({ date: entry.at })
            : m.accessLogDateBy({ date: entry.at, name: actor }),
        title: [
          {
            label: sentence({
              subject: entry.subject === null ? "" : subjectName(entry.subject),
              role: role?.name ?? entry.role_slug ?? m.accessRoleUnknown(),
              other:
                directory.roles.find((item) => item.slug === entry.other_role_slug)?.name ??
                entry.other_role_slug ??
                m.accessRoleUnknown(),
              pattern: entry.pattern ?? "",
            }),
            href:
              entry.subject === null
                ? role && accessRoleRoute({ id: role.id }).href()
                : subjectHref(entry.subject),
          },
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

<Timeline {items} {label} />
