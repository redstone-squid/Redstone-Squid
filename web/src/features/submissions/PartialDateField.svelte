<script lang="ts">
  import { untrack } from "svelte";
  import * as m from "@/locales/messages.gen";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import type { FieldValue } from "./draft-form";

  type Props = {
    label: string;
    detail?: string;
    error?: string;
    disabled?: boolean;
    value: FieldValue;
    onedit: (value: string | null, when: "idle" | "now") => void;
  };
  let { label, detail, error, disabled = false, value, onedit }: Props = $props();

  const saved = $derived(typeof value === "string" ? value : "");
  const precisionOf = (text: string) =>
    text.length === 4 ? "year" : text.length === 7 ? "month" : "day";
  let day = $state<HTMLInputElement>();
  let precision = $state(untrack(() => precisionOf(saved)));
  let text = $state(untrack(() => saved));
  $effect(() => {
    const next = saved;
    untrack(() => {
      if (error === undefined && text !== next) {
        text = next;
        precision = precisionOf(next);
      }
    });
  });
  const choices = [
    { value: "day", label: m.draftDateDay() },
    { value: "month", label: m.draftDateMonth() },
    { value: "year", label: m.draftDateYear() },
  ];
  const months = [
    { value: "", label: "—" },
    ...Array.from({ length: 12 }, (_, index) => ({
      value: String(index + 1).padStart(2, "0"),
      label: m.draftDateMonthName({ date: new Date(2000, index, 15) }),
    })),
  ];
  function change(next: string, when: "now" | "idle" = "now") {
    text = next;
    onedit(next === "" ? null : next, when);
  }
  function today() {
    const now = new Date();
    precision = "day";
    change(
      [
        now.getFullYear(),
        String(now.getMonth() + 1).padStart(2, "0"),
        String(now.getDate()).padStart(2, "0"),
      ].join("-"),
    );
    // The button is about to go.
    day?.focus();
  }
</script>

<FieldGroup {label} {detail} {error} layout="row" compound>
  <SelectField
    label={m.draftDatePrecision()}
    labelVisibility="hidden"
    options={choices}
    {disabled}
    value={precision}
    onchange={(event) => {
      precision = event.currentTarget.value;
      if (precision === "year") change(text.slice(0, 4));
      if (precision === "month") change(text.slice(0, 7));
    }}
  />
  {#if precision === "day"}
    <TextField
      type="date"
      bind:input={day}
      {label}
      labelVisibility="hidden"
      {disabled}
      value={text.length === 10 ? text : ""}
      onchange={(event) => change(event.currentTarget.value)}
    />
    {#if !disabled && text.length !== 10}
      <InlineButton class="self-center" onclick={today}>{m.draftDateToday()}</InlineButton>
    {/if}
  {:else}
    <TextField
      label={m.draftDateYear()}
      labelVisibility="hidden"
      width="xs"
      inputmode="numeric"
      maxlength={4}
      {disabled}
      placeholder={m.draftDateYear()}
      value={text.split("-")[0] ?? ""}
      oninput={(event) =>
        change(String(event.currentTarget.value).trim() + text.replace(/^[^-]*/, ""), "idle")}
    />
    {#if precision === "month"}
      <SelectField
        label={m.draftDateMonth()}
        labelVisibility="hidden"
        options={months}
        value={text.split("-")[1] ?? ""}
        {disabled}
        onchange={(event) =>
          change([text.split("-")[0], event.currentTarget.value].join("-").replace(/-$/, ""))}
      />
    {/if}
  {/if}
</FieldGroup>
