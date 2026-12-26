<script lang="ts">
  import { SvelteMap, SvelteSet } from "svelte/reactivity";
  import { isEqual } from "es-toolkit";
  import { untrack } from "svelte";
  import type { ChoiceOptionResponse, CommunityTag } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { similarTags } from "@/ui/lib/similar-tags";
  import {
    pickerLabels,
    readDefinitions,
    readStrings,
    readTags,
    type FieldValue,
    type ShowcaseTag,
  } from "./draft-form";

  /**
   * Community tags and measurements in one picker. A measurement such as "Tick count" asks for
   * its value once chosen, and a name nobody has used yet asks when the new tag applies.
   *
   * The draft keeps community tags, measurements and new tags as three answers, so each has
   * its own value and edit callback; one the form lacks is left out. `onerror` reports a
   * measurement or new tag that can't be saved yet.
   */
  type Answer<Value> = {
    value: FieldValue;
    onedit: (value: Value, when: "idle" | "now") => void;
    onerror?: (message: string | null) => void;
  };
  type Props = {
    error?: string;
    disabled?: boolean;
    community?: Answer<string[]> & { options: ChoiceOptionResponse[] };
    measurements?: Answer<ShowcaseTag[]> & { options: ChoiceOptionResponse[] };
    created?: Answer<CommunityTag[]>;
  };
  let { error, disabled = false, community, measurements, created }: Props = $props();

  const MAX_NEW = 5;
  const communityOptions = $derived(community?.options ?? []);
  const measurementOptions = $derived(measurements?.options ?? []);
  let measured = $derived(readTags(measurements?.value));
  let fresh = $state(untrack(() => readDefinitions(created?.value)));
  /** What was typed for a measurement that isn't the number it needs, by key. */
  const invalid = new SvelteMap<string, string>();

  const chosen = $derived([
    ...readStrings(community?.value),
    ...measured.map((tag) => tag.key),
    ...fresh.map((tag) => tag.name),
  ]);
  const measurement = (key: string) => measurementOptions.find((option) => option.value === key);
  const typeOf = (key: string) => measurement(key)?.value_type ?? null;
  const labelOf = (key: string) => measurement(key)?.label ?? key;
  const choices = $derived(
    communityOptions.map(({ label, value }) => ({ name: label, key: value, aliases: [] })),
  );
  const fold = (name: string) => name.trim().replaceAll(/\s+/gu, " ").toLowerCase();

  function choose(keys: string[]): void {
    const tags = keys.filter((key) => communityOptions.some((option) => option.value === key));
    if (tags.join("\n") !== readStrings(community?.value).join("\n"))
      community?.onedit(tags, "now");

    const measures = keys
      .filter((key) => measurement(key) !== undefined)
      .map(
        (key) =>
          measured.find((tag) => tag.key === key) ??
          (typeOf(key) === "boolean" ? { key, value: "false" } : { key }),
      );
    if (measures.length !== measured.length) {
      for (const { key } of measured) if (!keys.includes(key)) invalid.delete(key);
      reportNumbers();
      measured = measures;
      measurements?.onedit(measures, "now");
    }

    const names = keys.filter((key) => !tags.includes(key) && measurement(key) === undefined);
    if (names.length !== fresh.length) {
      fresh = names.map(
        (name) => fresh.find((tag) => tag.name === name) ?? { name, description: "" },
      );
      define("now");
    }
  }

  const reportNumbers = () =>
    measurements?.onerror?.(invalid.size > 0 ? m.draftErrorNumber() : null);

  function setValue(key: string, raw: string | boolean): void {
    let next: ShowcaseTag["value"];
    if (typeof raw === "boolean") next = String(raw);
    else if (raw.trim() !== "") next = raw.trim();
    if (typeOf(key) === "numeric" && typeof next === "string") {
      const number = Number(next.replace(",", "."));
      if (!Number.isFinite(number)) {
        invalid.set(key, String(raw));
        reportNumbers();
        return;
      }
      next = String(number);
    }
    invalid.delete(key);
    reportNumbers();
    measured = measured.map((tag) =>
      tag.key === key ? (next === undefined ? { key } : { key, value: next }) : tag,
    );
    measurements?.onedit(measured, typeof raw === "boolean" ? "now" : "idle");
  }

  const definitions = () =>
    fresh.map(({ name, description }) => ({
      name: name.trim(),
      description: description.trim(),
    }));

  /** Why the new tags can't be saved: each needs a definition and a name of its own. */
  function definitionProblem(tags: CommunityTag[]): string | null {
    const names = new SvelteSet(choices.map((choice) => fold(choice.name)));
    for (const tag of tags) {
      if (names.has(fold(tag.name))) return m.draftTagDuplicate();
      if (tag.description === "") return m.draftTagMissing({ name: tag.name });
      names.add(fold(tag.name));
    }
    return null;
  }

  function define(when: "idle" | "now"): void {
    const tags = definitions();
    const problem = definitionProblem(tags);
    created?.onerror?.(problem);
    if (problem === null) created?.onedit(tags, when);
  }

  // Follow new tags saved elsewhere, but keep one that can't be saved yet.
  $effect(() => {
    const saved = readDefinitions(created?.value);
    untrack(() => {
      const tags = definitions();
      if (definitionProblem(tags) === null && !isEqual(tags, saved)) fresh = saved;
    });
  });
</script>

<Layout pattern="stack" gap="sm">
  <Combobox
    label={m.draftTagsOther()}
    {error}
    name="tags"
    multiple
    options={[
      ...[...communityOptions, ...measurementOptions].map(({ value, label, description }) => ({
        value,
        label,
        description: description ?? undefined,
      })),
      ...fresh.map(({ name }) => ({ value: name, label: m.draftTagNew({ name }) })),
    ]}
    {disabled}
    labels={pickerLabels(
      created !== undefined && fresh.length < MAX_NEW
        ? (name) => m.draftTagCreateNamed({ name })
        : undefined,
    )}
    value={chosen}
    onchange={(keys) => choose(Array.isArray(keys) ? keys : [keys])}
  />
  {#each measured.filter((tag) => typeOf(tag.key) !== null) as tag (tag.key)}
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
        error={invalid.has(tag.key) ? m.draftErrorNumber() : undefined}
        {disabled}
        value={invalid.get(tag.key) ?? (tag.value === undefined ? "" : String(tag.value))}
        oninput={(event) => setValue(tag.key, event.currentTarget.value)}
      />
    {/if}
  {/each}
  {#each fresh as tag (tag.name)}
    <TextField
      label={m.draftTagDefinitionNamed({ name: tag.name })}
      hint={m.draftTagHint()}
      maxlength={300}
      {disabled}
      value={tag.description}
      oninput={(event) => {
        tag.description = event.currentTarget.value;
        define("idle");
      }}
    />
    {#each similarTags(tag.name, choices) as similar (similar.key)}
      <Text size="sm" tone="muted"
        >{m.draftTagSimilar({ name: similar.name })}
        {communityOptions.find((option) => option.value === similar.key)?.description ?? ""}</Text
      >
    {/each}
  {/each}
</Layout>
