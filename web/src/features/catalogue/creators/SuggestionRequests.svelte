<script lang="ts">
  import SuggestionContent from "./SuggestionContent.svelte";
  import { creatorHref } from "@/features/catalogue/links";
  import type { CreatorSuggestionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { statusLabel, statusTone } from "@/locales/review";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";

  /** The visitor's suggestions about people, and how staff answered. */
  let { suggestions }: { suggestions: CreatorSuggestionDetail[] } = $props();
</script>

<List label={m.personRequests()}>
  {#each suggestions as suggestion (suggestion.id)}
    <ListItem
      title={suggestion.subject ?? m.creatorUnnamed()}
      href={suggestion.creator === null
        ? undefined
        : creatorHref({ name: suggestion.subject ?? "", account_id: suggestion.creator.id })}
      description={suggestion.resolved_at !== null
        ? m.reviewDecidedOn({ date: suggestion.resolved_at })
        : m.submissionSubmittedOn({ date: suggestion.created_at })}
    >
      {#snippet meta()}
        <Badge tone={statusTone(suggestion.status)}>{statusLabel(suggestion.status)}</Badge>
      {/snippet}
      <SuggestionContent {suggestion} />
    </ListItem>
  {/each}
</List>
