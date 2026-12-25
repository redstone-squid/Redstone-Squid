<script lang="ts">
  import type { AssignmentDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { accessRoleRoute } from "@/navigation/access";
  import Link from "@/ui/content/Link.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import { subjectHref, subjectLink, subjectName, type AccessDirectory } from "./directory";

  /** Every role, most powerful first, with who has it. Expired assignments are left out. */
  type Props = { directory: AccessDirectory; assignments: AssignmentDetail[]; now: string };
  let { directory, assignments, now }: Props = $props();
  const holders = (role: number) => [
    ...new Map(
      assignments
        .filter((item) => item.role_id === role && (item.expires_at ?? now) >= now)
        .map((item) => [subjectHref(item.subject), item.subject]),
    ),
  ];
</script>

<List surface divided label={m.accessRoles()}>
  {#each directory.roles as role (role.id)}
    <ListItem title={role.name} href={accessRoleRoute({ id: role.id }).href()}>
      {#snippet meta()}
        {#each holders(role.id) as [href, subject] (href)}
          <Link
            href={href ?? accessRoleRoute({ id: role.id }).href()}
            hoverCard={subjectLink(subject).hoverCard}>{subjectName(subject)}</Link
          >
        {:else}{m.accessNone()}{/each}
      {/snippet}
    </ListItem>
  {/each}
</List>
