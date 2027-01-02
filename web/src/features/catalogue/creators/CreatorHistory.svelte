<script lang="ts">
  import { creatorHref, linkPreview } from "@/features/catalogue/links";
  import type { CreatorSuggestionDetail } from "@/generated/types.gen";
  import { formatMessageParts } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import SuggestionContent from "./SuggestionContent.svelte";

  /** What changed on a page, newest first, with who suggested each change. */
  let { entries }: { entries: CreatorSuggestionDetail[] } = $props();
</script>

<List label={m.personHistory()}>
  {#each entries as entry (entry.id)}
    {@const author = entry.suggested_by}
    <ListItem title={m.reviewDecidedOn({ date: entry.resolved_at ?? entry.created_at })}>
      {#snippet meta()}
        {#if author?.name != null}
          {@const person = { name: author.name, creator_id: author.account_id }}
          <span
            >{#each formatMessageParts({ name: person.name }, m.personBy) as { name, value }, i (i)}{#if name === null}{value}{:else}<Link
                  href={creatorHref(person)}
                  hoverCard={linkPreview.creator(person)}>{value}</Link
                >{/if}{/each}</span
          >
        {/if}
        {#if entry.undone_at !== null}<Badge>{m.personUndone()}</Badge>{/if}
      {/snippet}
      <SuggestionContent suggestion={entry} />
    </ListItem>
  {/each}
</List>
