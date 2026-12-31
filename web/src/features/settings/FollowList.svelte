<script lang="ts">
  import Filter from "@lucide/svelte/icons/filter";
  import Search from "@lucide/svelte/icons/search";
  import Trophy from "@lucide/svelte/icons/trophy";
  import UserRound from "@lucide/svelte/icons/user-round";
  import type { LucideIcon } from "@lucide/svelte";
  import { onMount, tick } from "svelte";
  import type { NotificationSubscriptionDetail, SubscriptionKind } from "@/generated/types.gen";
  import { versionScopeLabel } from "@/locales/vocabulary.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListGroup from "@/ui/data/ListGroup.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { postInPlace } from "@/api-client/post-in-place";

  /**
   * What the visitor follows, grouped as creators, records, record filters and saved searches. Each row's
   * Unfollow is a form; hydrated, it applies in place and the row offers Undo, which follows
   * the same subject again.
   */
  type Props = { items: (NotificationSubscriptionDetail & { href: string | null })[] };
  let { items }: Props = $props();

  const kinds = {
    creator: { heading: m.settingsFollowCreators, icon: UserRound },
    record: { heading: m.settingsFollowRecords, icon: Trophy },
    record_filter: { heading: m.settingsFollowFilters, icon: Filter },
    build_search: { heading: m.settingsFollowSearches, icon: Search },
  } satisfies Record<SubscriptionKind, { heading: () => string; icon: LucideIcon }>;
  const groups = $derived(
    (Object.keys(kinds) as SubscriptionKind[])
      .map((kind) => ({ kind, items: items.filter((item) => item.kind === kind) }))
      .filter((group) => group.items.length > 0),
  );

  type RowState = { removed: boolean; pending: boolean; error?: string };
  const rows = $state<Record<number, RowState>>({});
  let hydrated = $state(false);
  onMount(() => (hydrated = true));

  async function toggle(event: SubmitEvent, id: number, removed: boolean): Promise<void> {
    if (!hydrated) return;
    event.preventDefault();
    const form = event.currentTarget as HTMLFormElement;
    const row = form.closest("li");
    const posted = postInPlace(form);
    // Unfollow and Undo replace each other, so the new one takes over the pressed one's focus.
    const show = async (state: RowState) => {
      const swapped = rows[id]?.removed !== state.removed;
      rows[id] = state;
      await tick();
      if (swapped) row?.querySelector<HTMLElement>("button[type=submit]")?.focus();
    };
    try {
      await show({ removed: !removed, pending: true });
      await posted;
      await show({ removed: !removed, pending: false });
    } catch (caught) {
      await show({ removed, pending: false, error: (caught as Error).message });
    }
  }

  const title = (item: NotificationSubscriptionDetail) => {
    const name =
      item.subject_label ?? item.filter_summary ?? item.search_query ?? m.settingsFollowUnnamed();
    const scope = item.record_scope;
    if (scope === null || /^\d+$/.test(scope)) return name;
    const label = scope === "all_time" || scope === "up_to_date" ? versionScopeLabel(scope) : scope;
    return `${name} · ${label}`;
  };
  // The follow's own fields, so Undo can create it again.
  const followFields = (item: NotificationSubscriptionDetail): [string, string][] =>
    [
      ["kind", item.kind],
      ["creator_id", item.creator_id],
      ["record_id", item.record_id === null ? null : String(item.record_id)],
      ["record_scope", item.record_scope],
      ["filter", item.filter === null ? null : JSON.stringify(item.filter)],
      ["search_query", item.search_query ?? null],
    ].filter((entry): entry is [string, string] => entry[1] !== null);
</script>

<List>
  {#each groups as group (group.kind)}
    {@const kind = kinds[group.kind]}
    <ListGroup label={kind.heading()}>
      {#each group.items as item (item.id)}
        {@const row = rows[item.id] ?? { removed: false, pending: false }}
        <ListItem
          title={title(item)}
          href={row.removed ? undefined : (item.href ?? undefined)}
          description={item.kind === "record_filter" || item.filter_summary === title(item)
            ? undefined
            : (item.filter_summary ?? undefined)}
        >
          {#snippet leading()}<kind.icon
              class="size-5 text-fg-muted"
              aria-hidden="true"
            />{/snippet}
          {#if row.error}<Text size="sm" tone="danger" as="span">{row.error}</Text>{/if}
          {#snippet trailing()}
            {#if row.removed}
              <Text as="span" size="sm" tone="muted">{m.settingsFollowRemoved()}</Text>
              <form method="post" onsubmit={(event) => toggle(event, item.id, true)}>
                <input type="hidden" name="intent" value="follow" />
                <Layout pattern="cluster">
                  {#each followFields(item) as [name, value] (name)}
                    <input type="hidden" {name} {value} />
                  {/each}
                  <InlineButton class="text-sm" type="submit" pending={row.pending}>
                    {m.settingsFollowUndo()}
                  </InlineButton>
                </Layout>
              </form>
            {:else}
              <form method="post" onsubmit={(event) => toggle(event, item.id, false)}>
                <input type="hidden" name="intent" value="unfollow" />
                <input type="hidden" name="id" value={item.id} />
                <Button
                  type="submit"
                  size="xs"
                  pending={row.pending}
                  aria-label={m.settingsFollowRemoveNamed({ name: title(item) })}
                >
                  {m.settingsFollowRemove()}
                </Button>
              </form>
            {/if}
          {/snippet}
        </ListItem>
      {/each}
    </ListGroup>
  {/each}
</List>
