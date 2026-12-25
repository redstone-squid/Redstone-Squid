<script lang="ts">
  import type { SuggestionItem } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { creatorRoute } from "@/navigation/accounts";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";

  /** People a search found, from the `creator_profiles` suggestions, linked to their pages. */
  type Props = { people: SuggestionItem[]; surface?: boolean };
  let { people, surface = true }: Props = $props();
</script>

<List label={m.searchPeople()} {surface}>
  {#each people as person (person.value)}
    <ListItem
      density="compact"
      title={person.label}
      href={creatorRoute({ id: person.value }).href()}
      description={m.searchPerson()}
    />
  {/each}
</List>
