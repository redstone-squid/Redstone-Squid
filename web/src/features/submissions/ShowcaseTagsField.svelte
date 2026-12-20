<script lang="ts">
  import type { ComponentProps } from "svelte";
  import type { ChoiceOptionResponse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { readTags, type FieldValue, type ShowcaseTag } from "./draft-form";

  /**
   * Showcase tags chosen from a list. A tag whose definition takes a value, such as "Tick
   * count", gets its own field once chosen; a numeric value that does not parse is not sent.
   */
  type Props = {
    label: string;
    detail?: string;
    hint?: string;
    error?: string;
    disabled?: boolean;
    options: ChoiceOptionResponse[];
    labels: ComponentProps<typeof Combobox>["labels"];
    value: FieldValue;
    onedit: (tags: ShowcaseTag[], when: "idle" | "now") => void;
    /** Names typed that are not in `options`, which staff review as new tags. */
    proposals?: { names: string[]; onchange: (names: string[]) => void };
  };
  let {
    label,
    detail,
    hint,
    error,
    disabled = false,
    options,
    labels,
    value,
    onedit,
    proposals,
  }: Props = $props();

  let tags = $derived(readTags(value));
  const typeOf = (key: string) =>
    options.find((option) => option.value === key)?.value_type ?? null;
  const labelOf = (key: string) => options.find((option) => option.value === key)?.label ?? key;
  const valued = $derived(tags.filter((tag) => typeOf(tag.key) !== null));
  const invalid = $state<Record<string, boolean>>({});

  function choose(keys: string[]): void {
    const known = new Set(options.map((option) => option.value));
    tags = keys
      .filter((key) => known.has(key))
      .map(
        (key) =>
          tags.find((tag) => tag.key === key) ??
          (typeOf(key) === "boolean" ? { key, value: "false" } : { key }),
      );
    onedit(tags, "now");
    proposals?.onchange(keys.filter((key) => !known.has(key)));
  }

  function setValue(key: string, raw: string | boolean): void {
    const kind = typeOf(key);
    let next: ShowcaseTag["value"];
    if (typeof raw === "boolean" || kind === "text")
      next = typeof raw === "string" ? (raw.trim() === "" ? undefined : raw.trim()) : String(raw);
    else {
      const number = Number(raw.trim().replace(",", "."));
      invalid[key] = raw.trim() !== "" && !Number.isFinite(number);
      if (invalid[key]) return;
      next = raw.trim() === "" ? undefined : String(number);
    }
    tags = tags.map((tag) =>
      tag.key === key ? (next === undefined ? { key } : { key, value: next }) : tag,
    );
    onedit(tags, typeof raw === "boolean" ? "now" : "idle");
  }
</script>

<Layout pattern="stack" gap="sm">
  <Combobox
    {label}
    {detail}
    {hint}
    {error}
    name="showcase_tags"
    multiple
    options={[
      ...options.map(({ value, label }) => ({ value, label })),
      ...(proposals?.names ?? []).map((name) => ({
        value: name,
        label: m.draftProposed({ name }),
      })),
    ]}
    {disabled}
    {labels}
    allowCreate={proposals !== undefined}
    value={[...tags.map((tag) => tag.key), ...(proposals?.names ?? [])]}
    onchange={(keys) => choose(Array.isArray(keys) ? keys : [keys])}
  />
  {#each valued as tag (tag.key)}
    {#if typeOf(tag.key) === "boolean"}
      <CheckField
        label={labelOf(tag.key)}
        {disabled}
        checked={tag.value === true || tag.value === "true"}
        onchange={(event) => setValue(tag.key, event.currentTarget.checked)}
      />
    {:else}
      <TextField
        label={m.draftTagValueLabel({ tag: labelOf(tag.key) })}
        width={typeOf(tag.key) === "numeric" ? "xs" : "md"}
        inputmode={typeOf(tag.key) === "numeric" ? "decimal" : undefined}
        error={invalid[tag.key] ? m.draftErrorNumber() : undefined}
        {disabled}
        value={tag.value === undefined ? "" : String(tag.value)}
        oninput={(event) => setValue(tag.key, event.currentTarget.value)}
      />
    {/if}
  {/each}
</Layout>
