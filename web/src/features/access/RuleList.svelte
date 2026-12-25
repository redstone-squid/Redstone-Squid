<script lang="ts">
  import type { AssignmentDetail, GrantDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import {
    accessChangeRoute,
    EVERYWHERE,
    accessPermissionRoute,
    accessRoleRoute,
    subjectKey,
  } from "@/navigation/access";
  import Button from "@/ui/actions/Button.svelte";
  import Code from "@/ui/content/Code.svelte";
  import MetaList from "@/ui/content/MetaList.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import ByPerson from "./ByPerson.svelte";
  import { subjectHref, subjectName, type AccessDirectory } from "./directory";

  /**
   * Stored roles and permissions, one per row with who gave it and until when. Rows are titled
   * by what is held, or by who holds it with `by="subject"`. `inherited` adds roles a person has
   * through their Discord roles, which are changed on the Discord role instead.
   */
  type Props = {
    label: string;
    directory: AccessDirectory;
    assignments?: AssignmentDetail[];
    grants?: GrantDetail[];
    inherited?: { role: number; discordRole: string; server: string; href: string }[];
    by?: "held" | "subject";
    /** Whether the viewer can change permissions given directly. */
    canGrant: boolean;
    /** The page to return to after a change. */
    from: string;
    now: string;
  };
  let {
    label,
    directory,
    assignments = [],
    grants = [],
    inherited = [],
    by = "held",
    canGrant,
    from,
    now,
  }: Props = $props();
  const effects = {
    allow: { label: m.accessAllow, tone: "success" },
    deny: { label: m.accessDeny, tone: "danger" },
    forbid: { label: m.accessForbid, tone: "danger" },
  } as const;
  const expired = (rule: { expires_at: string | null }) =>
    rule.expires_at !== null && rule.expires_at <= now;

  function facts(rule: AssignmentDetail | GrantDetail): string[] {
    const discordRole = "guild_id" in rule.subject;
    return [
      rule.expires_at === null || expired(rule) ? null : m.accessUntil({ date: rule.expires_at }),
      // A Discord role only exists in its own server.
      rule.scope_guild_id === null || discordRole
        ? null
        : m.accessOnlyIn({ server: directory.serverName(rule.scope_guild_id) }),
    ].filter((fact) => fact !== null);
  }
</script>

{#snippet actions(name: string, edit: string | null, remove: string)}
  {#if edit !== null}
    <Button
      size="xs"
      variant="quiet"
      href={edit}
      data-form-dialog
      aria-label={m.accessEditNamed({ name })}>{m.accessEdit()}</Button
    >
  {/if}
  <Button
    size="xs"
    variant="quiet"
    href={remove}
    data-form-dialog
    aria-label={m.accessRemoveNamed({ name })}>{m.accessRemove()}</Button
  >
{/snippet}

{#snippet terms(rule: AssignmentDetail | GrantDetail)}
  {@const items = facts(rule)}
  {#if items.length > 0}<MetaList size="xs" {items} />{/if}
  {#if rule.granted_by !== null}<ByPerson person={rule.granted_by} message={m.accessBy} />{/if}
{/snippet}

<List surface divided {label}>
  {#each assignments as assignment (assignment.id)}
    {@const role = directory.role(assignment.role_id)}
    {@const roleName = role?.name ?? m.accessRoleUnknown()}
    {@const subject = subjectKey(assignment.subject)}
    {@const name = by === "subject" ? subjectName(assignment.subject) : roleName}
    {@const query = {
      subject: subject ?? "",
      role: assignment.role_id,
      scope: assignment.scope_guild_id ?? EVERYWHERE,
      from,
    }}
    <ListItem
      title={name}
      href={by === "subject"
        ? subjectHref(assignment.subject)
        : accessRoleRoute({ id: assignment.role_id }).href()}
      description={assignment.reason ?? undefined}
    >
      {#snippet meta()}
        {#if expired(assignment)}<Badge>{m.accessExpired()}</Badge>{/if}
        {@render terms(assignment)}
      {/snippet}
      {#snippet trailing()}
        {#if role?.can_assign && subject !== null}
          {@render actions(
            name,
            accessChangeRoute.href({ query: { kind: "assign", ...query } }),
            accessChangeRoute.href({ query: { kind: "unassign", ...query } }),
          )}
        {/if}
      {/snippet}
    </ListItem>
  {/each}
  {#each inherited as item (`${item.role}:${item.discordRole}`)}
    <ListItem
      title={directory.role(item.role)?.name ?? m.accessRoleUnknown()}
      href={accessRoleRoute({ id: item.role }).href()}
    >
      {#snippet meta()}
        <a href={item.href}>{m.accessThrough({ role: item.discordRole })}</a>
        <span>{m.accessOnlyIn({ server: item.server })}</span>
      {/snippet}
    </ListItem>
  {/each}
  {#each grants as grant (grant.id)}
    {@const subject = subjectKey(grant.subject)}
    {@const effect = effects[grant.effect]}
    {@const name = by === "subject" ? subjectName(grant.subject) : grant.pattern}
    {@const query = {
      subject: subject ?? "",
      pattern: grant.pattern,
      scope: grant.scope_guild_id ?? EVERYWHERE,
      from,
    }}
    <ListItem
      href={by === "subject"
        ? subjectHref(grant.subject)
        : directory.node(grant.pattern) === undefined
          ? undefined
          : accessPermissionRoute({ name: grant.pattern }).href()}
      description={grant.reason ?? undefined}
    >
      {#snippet title()}
        {#if by === "subject"}{name}{:else}<Code>{grant.pattern}</Code>{/if}
      {/snippet}
      {#snippet meta()}
        <Badge tone={effect.tone}>{effect.label()}</Badge>
        {#if by === "subject"}<Code>{grant.pattern}</Code>{/if}
        {#if expired(grant)}<Badge>{m.accessExpired()}</Badge>{/if}
        {@render terms(grant)}
      {/snippet}
      {#snippet trailing()}
        {#if canGrant && subject !== null && grant.effect !== "forbid"}
          {@render actions(
            by === "subject" ? `${name}: ${grant.pattern}` : name,
            accessChangeRoute.href({ query: { kind: "grant", effect: grant.effect, ...query } }),
            accessChangeRoute.href({ query: { kind: "revoke", ...query } }),
          )}
        {/if}
      {/snippet}
    </ListItem>
  {/each}
</List>
