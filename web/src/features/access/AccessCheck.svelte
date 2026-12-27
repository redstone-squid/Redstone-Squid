<script lang="ts">
  import type {
    AssignmentDetail,
    DecisionDetail,
    GrantDetail,
    PermissionsSubjectResponse,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import {
    EVERYWHERE,
    accessChangeRoute,
    accessPermissionRoute,
    subjectKey,
  } from "@/navigation/access";
  import Button from "@/ui/actions/Button.svelte";
  import Code from "@/ui/content/Code.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { AccessDirectory } from "./directory";
  import PatternField from "./PatternField.svelte";
  import PermissionList from "./PermissionList.svelte";

  /**
   * Whether one subject has a permission and why, with the changes that would turn the answer
   * around. Below it, everything the subject is allowed in the same place.
   */
  type Props = {
    subject: PermissionsSubjectResponse;
    directory: AccessDirectory;
    decisions: DecisionDetail[];
    /** The permission asked about, or "" before the first question. */
    node: string;
    /** Where to check; empty for a Discord role, which only counts in its own server. */
    places: { value: string; label: string }[];
    where: string;
    action: string;
    assignments: AssignmentDetail[];
    grants: GrantDetail[];
    canGrant: boolean;
    from: string;
  };
  let {
    subject,
    directory,
    decisions,
    node,
    places,
    where,
    action,
    assignments,
    grants,
    canGrant,
    from,
  }: Props = $props();
  const key = $derived(subjectKey(subject) ?? "");
  const decision = $derived(decisions.find((item) => item.node === node));
  const allowed = $derived(decisions.filter((item) => item.allowed));

  /** Links that would reverse the answer: undo the rule behind it, or add one that outranks it. */
  const fixes = $derived.by(() => {
    if (decision === undefined || decision.reason === "owner") return [];
    const rule = decision.trace.find((step) => step.decisive);
    // An inherited rule can look identical to a grant on the account being inspected.
    const discordRole = "guild_id" in subject ? subject.discord_role_id : null;
    const direct = grants.find(
      (grant) =>
        rule?.origin.endsWith("_grant") === true &&
        rule.discord_role_id === discordRole &&
        grant.scope_guild_id === rule.scope_guild_id &&
        grant.pattern === rule.pattern &&
        grant.effect === rule.effect,
    );
    const role = assignments.find(
      (item) =>
        rule?.origin === "role" &&
        rule.discord_role_id === discordRole &&
        item.scope_guild_id === rule.scope_guild_id &&
        item.role_id === rule.role_id,
    );
    const links: { label: string; href: string }[] = [];
    if (direct !== undefined && direct.effect !== "forbid" && canGrant)
      links.push({
        label: decision.allowed ? m.accessRemove() : m.accessRemoveDenial(),
        href: accessChangeRoute.href({
          query: {
            kind: "revoke",
            subject: key,
            pattern: direct.pattern,
            scope: direct.scope_guild_id ?? EVERYWHERE,
            return: from,
          },
        }),
      });
    else if (role !== undefined && directory.role(role.role_id)?.can_assign)
      links.push({
        label: m.accessRemoveNamed({ name: directory.role(role.role_id)?.name ?? "" }),
        href: accessChangeRoute.href({
          query: {
            kind: "unassign",
            subject: key,
            role: role.role_id,
            scope: role.scope_guild_id ?? EVERYWHERE,
            return: from,
          },
        }),
      });
    if (rule?.effect === "deny" || decision.reason === "forbidden") return links;
    if (
      !decision.allowed &&
      directory.roles.some((item) => item.can_assign && item.permissions.includes(node))
    )
      links.push({
        label: m.accessAddRole(),
        href: accessChangeRoute.href({
          query: { kind: "assign", subject: key, pattern: node, return: from },
        }),
      });
    if (canGrant)
      links.push({
        label: decision.allowed ? m.accessDeny() : m.accessAllow(),
        href: accessChangeRoute.href({
          query: {
            kind: "grant",
            subject: key,
            pattern: node,
            effect: decision.allowed ? "deny" : "allow",
            return: from,
          },
        }),
      });
    return links;
  });
</script>

<Layout pattern="stack" gap="md" data-in-place>
  <form method="get" {action}>
    <Layout pattern="cluster" gap="sm" wrap align="end">
      <PatternField
        name="node"
        label={m.accessPermission()}
        value={node}
        options={directory.nodes.map((item) => ({ value: item.name, label: item.description }))}
        required
      />
      {#if places.length > 0}
        <SelectField
          name="where"
          label={m.accessWhere()}
          value={where}
          options={places}
          width="md"
        />
      {/if}
      <Button type="submit">{m.accessCheckSubmit()}</Button>
    </Layout>
  </form>
  {#if node !== ""}
    <Layout pattern="stack" gap="xs" aria-live="polite">
      {#if decision === undefined}
        <Text>{m.accessCheckHidden()}</Text>
      {:else}
        <Layout pattern="cluster" gap="xs" wrap align="center">
          <Badge size="md" tone={decision.allowed ? "success" : "danger"}
            >{decision.allowed ? m.accessAllowed() : m.accessDenied()}</Badge
          >
          <Code>{node}</Code>
          <Text as="span" tone="muted">{directory.source(decision, subject)}</Text>
        </Layout>
        <Layout pattern="cluster" gap="xs" wrap>
          {#each fixes as fix (fix.label)}
            <Button size="sm" href={fix.href} data-form-dialog>{fix.label}</Button>
          {/each}
          <Button size="sm" variant="quiet" href={accessPermissionRoute({ name: node }).href()}
            >{m.accessWhoHas()}</Button
          >
        </Layout>
      {/if}
    </Layout>
  {/if}
  {#if allowed.length > 0}
    <Disclosure summary={m.accessAllAllowed({ count: allowed.length })}>
      <PermissionList
        label={m.accessPermissions()}
        items={allowed.map((item) => ({
          node: item.node,
          note: directory.source(item, subject),
        }))}
        {directory}
      />
    </Disclosure>
  {/if}
</Layout>
