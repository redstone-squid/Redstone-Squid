<script lang="ts">
  import type { RoleDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { accessChangeRoute, accessPermissionRoute, accessRoleRoute } from "@/navigation/access";
  import Button from "@/ui/actions/Button.svelte";
  import Code from "@/ui/content/Code.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import type { AccessDirectory } from "./directory";

  /** What a role is made of: the roles it includes, then the permissions it adds and leaves out. */
  type Props = { role: RoleDetail; directory: AccessDirectory; from: string };
  let { role, directory, from }: Props = $props();
  const patterns = $derived([
    ...role.includes.map((pattern) => ({ pattern, excluded: false })),
    ...role.excludes.map((pattern) => ({ pattern, excluded: true })),
  ]);
</script>

{#snippet remove(
  name: string,
  change: { kind: "pattern-remove"; pattern: string } | { kind: "include-remove"; other: number },
)}
  {#if role.can_manage}
    <Button
      size="xs"
      variant="quiet"
      href={accessChangeRoute.href({ query: { ...change, role: role.id, from } })}
      data-form-dialog
      aria-label={m.accessRemoveNamed({ name })}>{m.accessRemove()}</Button
    >
  {/if}
{/snippet}

{#if patterns.length + role.included_role_ids.length === 0}
  <Text tone="muted">{m.accessNone()}</Text>
{:else}
  <List surface divided label={m.accessPermissions()}>
    {#each role.included_role_ids as id (id)}
      {@const name = directory.role(id)?.name ?? m.accessRoleUnknown()}
      <ListItem
        density="compact"
        title={m.accessIncludesRole({ role: name })}
        href={accessRoleRoute({ id }).href()}
      >
        {#snippet trailing()}
          {@render remove(name, { kind: "include-remove", other: id })}
        {/snippet}
      </ListItem>
    {/each}
    {#each patterns as { pattern, excluded } (`${pattern}:${excluded}`)}
      {@const node = directory.node(pattern)}
      <ListItem
        density="compact"
        href={node && accessPermissionRoute({ name: pattern }).href()}
        description={node?.description}
      >
        {#snippet title()}
          <Code>{pattern}</Code>
          {#if excluded}<Badge tone="danger">{m.accessExclude()}</Badge>{/if}
        {/snippet}
        {#snippet trailing()}
          {@render remove(pattern, { kind: "pattern-remove", pattern })}
        {/snippet}
      </ListItem>
    {/each}
  </List>
{/if}
