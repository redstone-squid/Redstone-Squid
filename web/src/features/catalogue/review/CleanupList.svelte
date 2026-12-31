<script lang="ts">
  import * as m from "@/locales/messages-workspace.gen";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";

  type Row = {
    id: string;
    title: string;
    detail: string;
    date?: string;
    href: string;
    current: boolean;
  };
  /** The posts or questions around the open one, each opening beside the list. */
  let { rows, label }: { rows: Row[]; label: string } = $props();
</script>

<div data-in-place>
  <List {label}>
    {#each rows as { id, title, detail, date, href, current } (id)}
      <ListItem
        density="compact"
        {title}
        {href}
        {current}
        description={date === undefined ? detail : m.filesListedOn({ detail, date })}
      />
    {/each}
  </List>
</div>
