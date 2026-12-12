<script lang="ts">
  import type { CreditRole } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { creditRoleLabel } from "@/locales/vocabulary.gen";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";

  /**
   * Published builds the visitor made or submitted. Each row names the visitor's credit roles,
   * or says they submitted it when no credit names them.
   */
  type Props = {
    builds: { id: number; name: string; href: string; roles: string[] }[];
    label: string;
  };
  let { builds, label }: Props = $props();

  const ROLES = ["creator", "designer", "layout", "contributor"] as const satisfies CreditRole[];
  function roleText(roles: string[]): string {
    const labels = roles.flatMap((role) =>
      ROLES.some((known) => known === role) ? [creditRoleLabel(role as CreditRole)] : [],
    );
    return labels.length > 0 ? labels.join(" · ") : m.accountBuildsSubmitted();
  }
</script>

<List {label}>
  {#each builds as build (build.id)}
    <ListItem title={build.name} href={build.href} density="compact">
      {#snippet meta()}{roleText(build.roles)}{/snippet}
    </ListItem>
  {/each}
</List>
