<script lang="ts">
  import { uniqBy } from "es-toolkit";
  import type { AssignmentDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { accessRoleRoute, subjectKey } from "@/navigation/access";
  import Link from "@/ui/content/Link.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import { expired, subjectLink, subjectName, type AccessDirectory } from "./directory";

  /** Every role, most powerful first, with who has it. Expired assignments are left out. */
  type Props = { directory: AccessDirectory; assignments: AssignmentDetail[]; now: number };
  let { directory, assignments, now }: Props = $props();
  const active = $derived(
    Map.groupBy(
      assignments.filter((item) => !expired(item, now)),
      (item) => item.role_id,
    ),
  );
  const holders = (role: number) =>
    uniqBy(active.get(role) ?? [], (item) => subjectKey(item.subject) ?? item.id);
</script>

<List label={m.accessRoles()}>
  {#each directory.roles as role (role.id)}
    <ListItem title={role.name} href={accessRoleRoute({ id: role.id }).href()}>
      {#snippet meta()}
        {#each holders(role.id) as { id, subject } (id)}
          {@const link = subjectLink(subject)}
          <Link
            href={link.href ?? accessRoleRoute({ id: role.id }).href()}
            hoverCard={link.hoverCard}>{subjectName(subject)}</Link
          >
        {:else}{m.accessNone()}{/each}
      {/snippet}
    </ListItem>
  {/each}
</List>
