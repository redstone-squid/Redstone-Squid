<script lang="ts">
  import type { OpeningChoice } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import { OPENING_PICKS, openingLabel } from "./door-opening";

  /**
   * The opening filter of a listing of doors or entrances, for a `FilterRow`: a fixed list of common openings, and
   * "Other", which opens an expression field. Openings the listing has no builds for are disabled, and
   * build counts are shown when supplied. Picks are links and Enter submits the field, so it
   * works without JavaScript; inside a hydrated `FilterBar`, typed text also applies on blur.
   */
  type Props = {
    /** What the opening is called, such as "Door size". */
    label: string;
    /** The expression in the URL; empty for any opening. */
    opening: string;
    /** The openings with builds; undefined while they load. */
    choices: (OpeningChoice | string)[] | undefined;
    /** Why the API rejected `opening`, shown in the panel and under the filters. */
    error?: string;
    form: { action: string; hidden: [string, string][] };
    /** The listing with `opening` in place of the current one; null removes it. */
    href: (opening: string | null) => string;
  };
  let { label, opening, choices, error, form, href }: Props = $props();

  const available = $derived(
    choices === undefined
      ? undefined
      : new Map(
          choices.map((choice) =>
            typeof choice === "string" ? [choice, undefined] : [choice.expression, choice.builds],
          ),
        ),
  );
  const picks = $derived([
    { label: m.doorOpeningAny(), href: href(null), current: opening === "" },
    ...OPENING_PICKS.map((expression) => {
      const builds = available?.get(expression);
      return {
        label:
          builds === undefined
            ? openingLabel(expression)
            : m.doorOpeningChoice({ opening: openingLabel(expression), builds }),
        href: href(expression),
        current: expression === opening,
        disabled: available !== undefined && !available.has(expression) && expression !== opening,
      };
    }),
  ]);
  const typed = $derived(opening !== "" && !picks.some(({ current }) => current));
</script>

{#snippet panel()}
  <FilterPanel
    action={form.action}
    hidden={form.hidden}
    title={label}
    applyLabel={m.recordsFilterApply()}
  >
    <TextField
      name="opening"
      value={opening}
      {label}
      labelVisibility="hidden"
      hint={m.doorOpeningHint()}
      placeholder={m.doorOpeningPlaceholder()}
      size="sm"
      enterkeyhint="go"
      autocapitalize="none"
      autocorrect="off"
      spellcheck={false}
      clearLabel={m.recordsFilterClear({ filter: label })}
      {error}
    />
    {#if available?.size === 0}
      <Text size="sm" tone="muted">{m.recordsFilterNoneLeft()}</Text>
    {/if}
  </FilterPanel>
{/snippet}

<SegmentedControl {label} items={picks}>
  {#snippet more()}
    <FilterButton
      shape="segment"
      label={m.doorOpeningOther()}
      value={typed ? openingLabel(opening) : undefined}
      active={typed}
      children={panel}
    />
  {/snippet}
</SegmentedControl>
<!-- The panel closes on submit, so a rejected expression is also explained under the row. -->
{#if error !== undefined}
  <Text size="sm" tone="danger" class="order-last basis-full">{error}</Text>
{/if}
