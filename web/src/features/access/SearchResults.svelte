<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { accessPermissionRoute, accessRoleRoute, accessSubjectRoute } from "@/navigation/access";
  import Code from "@/ui/content/Code.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import type { AccessDirectory } from "./directory";

  /** What a search on the access page found, people first. */
  type Props = {
    query: string;
    subjects: { key: string; name: string; description: string | null }[];
    directory: AccessDirectory;
  };
  let { query, subjects, directory }: Props = $props();
  const wanted = $derived(query.toLocaleLowerCase());
  const matches = (...texts: string[]) =>
    texts.some((text) => text.toLocaleLowerCase().includes(wanted));
  const roles = $derived(directory.roles.filter((role) => matches(role.name, role.slug)));
  const nodes = $derived(
    directory.nodes.filter((node) => matches(node.name, node.description)).slice(0, 20),
  );
</script>

{#if subjects.length + roles.length + nodes.length === 0}
  <EmptyState title={m.accessSearchEmpty()} />
{:else}
  <Layout pattern="stack" gap="md">
    {#if subjects.length > 0}
      <Section level={3} title={m.accessPeople()}>
        <List surface divided label={m.accessPeople()}>
          {#each subjects as { key, name, description } (key)}
            <ListItem
              density="compact"
              title={name}
              href={accessSubjectRoute({ key }).href()}
              description={description ?? undefined}
            />
          {/each}
        </List>
      </Section>
    {/if}
    {#if roles.length > 0}
      <Section level={3} title={m.accessRoles()}>
        <List surface divided label={m.accessRoles()}>
          {#each roles as role (role.id)}
            <ListItem
              density="compact"
              title={role.name}
              href={accessRoleRoute({ id: role.id }).href()}
            />
          {/each}
        </List>
      </Section>
    {/if}
    {#if nodes.length > 0}
      <Section level={3} title={m.accessPermissions()}>
        <List surface divided label={m.accessPermissions()}>
          {#each nodes as node (node.name)}
            <ListItem
              density="compact"
              href={accessPermissionRoute({ name: node.name }).href()}
              description={node.description}
            >
              {#snippet title()}<Code>{node.name}</Code>{/snippet}
            </ListItem>
          {/each}
        </List>
      </Section>
    {/if}
  </Layout>
{/if}
