<script lang="ts">
  import type { Snippet } from "svelte";
  import type { ChoiceOptionResponse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { SCALING, scalingOf, type Scaling } from "./scaling";

  /**
   * Whether a door is Expandable or Tileable, and which tier of it. The choice is stored as the
   * matching restriction tag, so the restriction picker leaves these tags out. `sizes` asks for
   * the sizes the door can reach once one is chosen.
   */
  type Props = {
    name: string;
    error?: string;
    disabled?: boolean;
    /** Whether the draft already lists other sizes, which only an expandable or tileable door has. */
    sized: boolean;
    /** Whether a listed size has no upper limit, which makes an expandable door infinite. */
    unbounded: boolean;
    tags: string[];
    options: ChoiceOptionResponse[];
    onchange: (tags: string[], scaling: Scaling | null) => void;
    sizes: Snippet;
  };
  let { name, error, disabled, sized, unbounded, tags, options, onchange, sizes }: Props = $props();

  const scaling = $derived(scalingOf(tags) ?? (sized ? "expandable" : null));
  const labels: Record<Scaling, () => string> = {
    expandable: m.draftScalingExpandable,
    tileable: m.draftScalingTileable,
  };
  const helps: Record<Scaling, () => string> = {
    expandable: m.draftScalingExpandableHelp,
    tileable: m.draftScalingTileableHelp,
  };
  const tiers = $derived(
    scaling === null
      ? []
      : options.filter((option) => SCALING[scaling].tiers.includes(option.value)),
  );
  const tier = $derived(
    tiers.find((option) => tags.includes(option.value))?.value ??
      (scaling === "expandable" && unbounded ? "infinitely_expandable" : ""),
  );

  /** Tag the door with `tag` if the catalogue has it, in place of its other scaling tags. */
  function choose(next: Scaling | null, tag: string | null): void {
    onchange(options.some((option) => option.value === tag) && tag !== null ? [tag] : [], next);
  }
</script>

<Layout pattern="stack">
  <ChoiceGroup
    label={m.draftScaling()}
    labelVisibility="hidden"
    {error}
    name={`${name}-kind`}
    variant="inline"
    clearLabel={m.draftClear()}
    {disabled}
    options={(["expandable", "tileable"] as const).map((value) => ({
      value,
      label: labels[value](),
      help: { label: m.draftHelpAbout({ label: labels[value]() }), text: helps[value]() },
    }))}
    value={scaling ?? ""}
    onchange={(next) => {
      const kind = next === "expandable" || next === "tileable" ? next : null;
      choose(kind, kind);
    }}
  />
  {#if scaling !== null}
    {#if tiers.length > 0}
      <ChoiceGroup
        label={scaling === "expandable" ? m.draftScalingLimit() : m.draftScalingTiles()}
        name={`${name}-tier`}
        clearLabel={m.draftClear()}
        {disabled}
        options={tiers.map(({ value, label, description }) => ({
          value,
          label,
          description: description ?? undefined,
        }))}
        value={tier}
        onchange={(next) => choose(scaling, next === "" ? scaling : String(next))}
      />
    {/if}
    {@render sizes()}
  {/if}
</Layout>
