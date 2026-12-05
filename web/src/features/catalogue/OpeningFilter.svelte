<script lang="ts">
  import type { OpeningChoice } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";
  import { openingLabel } from "./door-opening";

  /**
   * The door opening filter of a listing, on a row of its own above the other filters: an
   * expression field and the listing's suggested openings, with build counts when supplied. Picking
   * a suggestion replaces the expression. The field is a GET form and the suggestions are
   * links, so it works without JavaScript; inside a hydrated `FilterBar`, typed text applies on
   * Enter or blur.
   */
  type Props = {
    /** The expression in the URL; empty for any opening. */
    opening: string;
    /** Suggested openings; undefined while they load, which keeps the row with only "Any". */
    choices: (OpeningChoice | string)[] | undefined;
    /** Why the API rejected `opening`, shown under the field. */
    error?: string;
    form: { action: string; hidden: [string, string][] };
    /** The listing with `opening` in place of the current one; null removes it. */
    href: (opening: string | null) => string;
  };
  let { opening, choices, error, form, href }: Props = $props();

  const picks = $derived([
    { label: m.doorOpeningAny(), href: href(null), current: opening === "" },
    ...(choices ?? []).map((choice) => {
      const expression = typeof choice === "string" ? choice : choice.expression;
      const label = openingLabel(expression);
      return {
        label:
          typeof choice === "string"
            ? label
            : m.doorOpeningChoice({ opening: label, builds: choice.builds }),
        href: href(expression),
        current: expression === opening,
      };
    }),
  ]);
</script>

<!-- A row of its own: the opening is the listing's main axis, not one pill among the others. -->
<div class="basis-full">
  <Layout pattern="stack" gap="sm">
    <SearchBox
      action={form.action}
      hidden={form.hidden}
      name="opening"
      value={opening}
      label={m.doorOpeningLabel()}
      aria-label={m.doorOpeningLandmark()}
      placeholder={m.doorOpeningPlaceholder()}
      submitLabel={m.doorOpeningApply()}
      clearLabel={m.doorOpeningClear()}
      {error}
    />
    <Text size="sm" tone="muted">{m.doorOpeningHint()}</Text>
    {#if choices === undefined || choices.length > 0}
      <SegmentedControl label={m.doorOpeningSuggestions()} items={picks} />
    {/if}
  </Layout>
</div>
