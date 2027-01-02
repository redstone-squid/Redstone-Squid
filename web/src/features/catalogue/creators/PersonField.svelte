<script lang="ts">
  import Link from "@lucide/svelte/icons/link";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import { suggestionsGet } from "@/generated/sdk.gen";
  import * as m from "@/locales/messages.gen";
  import Autocomplete from "@/ui/forms/Autocomplete.svelte";

  /**
   * Choose someone who has a page, by name, username or platform ID. It posts `person_id` once
   * chosen, and `person` as typed, where a pasted page address also works.
   */
  type Props = {
    label: string;
    hint?: string;
    error?: string | null;
    baseUrl: string;
    /** The typed text and chosen page, when a submit failed. */
    initial?: { text: string; id: string };
  };
  let { label, hint, error, baseUrl, initial = { text: "", id: "" } }: Props = $props();
  const api = $derived(new BrowserApi(baseUrl));
  // The field starts from the server's values and then belongs to the visitor.
  // svelte-ignore state_referenced_locally
  let text = $state(initial.text);
  // svelte-ignore state_referenced_locally
  let chosen = $state({ name: initial.text, id: initial.id });
  const id = $derived(text === chosen.name ? chosen.id : "");
</script>

<input type="hidden" name="person_id" value={id} />
<Autocomplete
  name="person"
  {label}
  {hint}
  {error}
  required
  icon={id === "" ? undefined : Link}
  bind:value={text}
  labels={{
    suggestions: m.searchSuggestions(),
    loading: m.draftLoadingOptions(),
    error: m.searchSuggestionError(),
    noResults: m.personNone(),
    count: (count) => m.buildVersionsSuggestionCount({ count }),
  }}
  load={async (q, _cursor, signal) => ({
    items: unwrap(
      await suggestionsGet({
        client: api.client,
        path: { source: "people" },
        query: { q },
        signal,
      }),
    ).items.filter((option) => option.kind === "creator"),
  })}
  onChoose={(option) => {
    chosen = { name: option.label, id: option.value };
    return option.label;
  }}
/>
