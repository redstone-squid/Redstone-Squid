<script lang="ts">
  import { SvelteSet } from "svelte/reactivity";
  import { untrack } from "svelte";
  import { similarTags } from "@/ui/lib/similar-tags";
  import type { ChoiceOptionResponse, CommunityTag } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import ListField from "@/ui/forms/ListField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { readDefinitions, type FieldValue } from "./draft-form";

  type Props = {
    label: string;
    value: FieldValue;
    options: ChoiceOptionResponse[];
    disabled: boolean;
    error?: string;
    onedit: (items: CommunityTag[]) => void;
    onerror: (message: string | null) => void;
  };
  let { label, value, options, disabled, error, onedit, onerror }: Props = $props();
  let items = $state(untrack(() => readDefinitions(value)));
  const choices = $derived(
    options.map(({ label, value }) => ({ name: label, key: value, aliases: [] })),
  );
  const fold = (name: string) => name.trim().replaceAll(/\s+/gu, " ").toLowerCase();

  function changed(): void {
    const tags = items.map(({ name, description }) => ({
      name: name.trim(),
      description: description.trim(),
    }));
    const names = new SvelteSet(choices.map((choice) => fold(choice.name)));
    for (const tag of tags) {
      if (tag.name === "" || tag.description === "") return onerror(m.draftTagMissing());
      if (names.has(fold(tag.name))) return onerror(m.draftTagDuplicate());
      names.add(fold(tag.name));
    }
    onerror(null);
    onedit(tags);
  }
</script>

<ListField
  {label}
  hint={m.draftTagHint()}
  {error}
  bind:items={() => items, (next) => ((items = next), changed())}
  newItem={(): CommunityTag => ({ name: "", description: "" })}
  max={5}
  labels={{
    add: m.draftTagCreate(),
    remove: (row) => m.draftTagRemove({ row }),
    rowLabel: (n) => m.draftTagRow({ n }),
    removed: (n) => m.draftTagRemoved({ n }),
  }}
>
  {#snippet row(item: CommunityTag)}
    {@const similar = similarTags(item.name, choices)}
    <Layout pattern="stack" gap="sm">
      <TextField
        label={m.draftTagName()}
        maxlength={80}
        {disabled}
        value={item.name}
        oninput={(event) => {
          item.name = event.currentTarget.value;
          changed();
        }}
      />
      {#each similar as tag (tag.key)}
        <Text size="sm" tone="muted"
          >{m.draftTagSimilar({ name: tag.name })}
          {options.find((option) => option.value === tag.key)?.description ?? ""}</Text
        >
      {/each}
      <TextField
        label={m.draftTagDefinition()}
        maxlength={300}
        {disabled}
        value={item.description}
        oninput={(event) => {
          item.description = event.currentTarget.value;
          changed();
        }}
      />
    </Layout>
  {/snippet}
</ListField>
