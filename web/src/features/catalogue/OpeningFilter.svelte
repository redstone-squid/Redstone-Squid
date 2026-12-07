<script lang="ts">
  import type { OpeningChoice } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import { openingLabel } from "./door-opening";

  /**
   * The door opening filter of a listing, on a line of its own above the other filters: an
   * expression field and the listing's suggested openings, with build counts when supplied.
   * Picking a suggestion replaces the expression. The field is a GET form that Enter submits
   * and the suggestions are links, so it works without JavaScript; inside a hydrated
   * `FilterBar`, typed text also applies on blur.
   */
  type Props = {
    /** The expression in the URL; empty for any opening. */
    opening: string;
    /** Suggested openings; undefined while they load. */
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

<!-- A line of its own: the opening is the listing's main axis, not one pill among the others.
     It is still a filter, so it stays compact rather than a second search bar. -->
<div class="basis-full">
  <Layout pattern="cluster" gap="sm" align="start">
    <form method="get" action={form.action} class="min-w-0">
      {#each form.hidden as [key, value], index (index)}
        <input type="hidden" name={key} {value} />
      {/each}
      <TextField
        name="opening"
        value={opening}
        label={m.doorOpeningLabel()}
        labelVisibility="beside"
        help={{ label: m.doorOpeningHelpLabel(), text: m.doorOpeningHint() }}
        placeholder={m.doorOpeningPlaceholder()}
        width="md"
        size="sm"
        enterkeyhint="go"
        autocapitalize="none"
        autocorrect="off"
        spellcheck={false}
        clearable
        clearLabel={m.doorOpeningClear()}
        {error}
      />
    </form>
    <!-- Kept with only "Any" when nothing is suggested, so the line doesn't jump. -->
    <SegmentedControl label={m.doorOpeningSuggestions()} items={picks} />
  </Layout>
</div>
