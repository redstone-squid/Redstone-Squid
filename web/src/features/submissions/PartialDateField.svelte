<script lang="ts">
  import { untrack } from "svelte";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import type { FieldValue } from "./draft-form";

  /**
   * A date known to the year, the month or the day, saved as `2019`, `2019-03` or
   * `2019-03-14`. Parts that don't make a date yet go to `onedit` as they are, such as
   * `-03` for a month alone, so the form can say what is wrong.
   */
  type Props = {
    label: string;
    detail?: string;
    error?: string;
    disabled?: boolean;
    value: FieldValue;
    onedit: (value: string | null, when: "idle" | "now") => void;
  };
  let { label, detail, error, disabled = false, value, onedit }: Props = $props();

  const split = (saved: FieldValue) => {
    const [year = "", month = "", day = ""] = typeof saved === "string" ? saved.split("-") : [];
    return { year, month, day: day.replace(/^0/, "") };
  };
  let parts = $state(untrack(() => split(value)));
  const text = $derived.by(() => {
    const { year, month, day } = parts;
    if (day !== "") return `${year}-${month}-${day.padStart(2, "0")}`;
    return month === "" ? year : `${year}-${month}`;
  });
  // Follow a date saved elsewhere, but leave parts the reader is still filling in.
  $effect(() => {
    const saved = typeof value === "string" ? value : "";
    untrack(() => {
      if (error === undefined && saved !== text) parts = split(saved);
    });
  });

  const months = [
    { value: "", label: "—" },
    ...Array.from({ length: 12 }, (_, index) => ({
      value: String(index + 1).padStart(2, "0"),
      label: m.draftDateMonthName({ date: new Date(2000, index, 15) }),
    })),
  ];

  function change(part: Partial<typeof parts>, when: "idle" | "now"): void {
    parts = { ...parts, ...part };
    onedit(text === "" ? null : text, when);
  }

  function pickToday(): void {
    const now = new Date();
    change(
      {
        year: String(now.getFullYear()),
        month: String(now.getMonth() + 1).padStart(2, "0"),
        day: String(now.getDate()),
      },
      "now",
    );
  }
</script>

<FieldGroup {label} {detail} {error} layout="row">
  <TextField
    label={m.draftDateYear()}
    width="xs"
    inputmode="numeric"
    maxlength={4}
    {disabled}
    value={parts.year}
    oninput={(event) => change({ year: event.currentTarget.value.trim() }, "idle")}
  />
  <SelectField
    label={m.draftDateMonth()}
    options={months}
    {disabled}
    value={parts.month}
    onchange={(event) => change({ month: event.currentTarget.value }, "now")}
  />
  <TextField
    label={m.draftDateDay()}
    width="xs"
    inputmode="numeric"
    maxlength={2}
    {disabled}
    value={parts.day}
    oninput={(event) => change({ day: event.currentTarget.value.trim() }, "idle")}
  />
  {#if text === "" && !disabled}
    <Button size="sm" variant="quiet" onclick={pickToday}>{m.draftDateToday()}</Button>
  {/if}
</FieldGroup>
