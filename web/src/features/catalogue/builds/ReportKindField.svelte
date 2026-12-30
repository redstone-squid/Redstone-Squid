<script lang="ts">
  import type { ComponentProps } from "svelte";
  import * as m from "@/locales/messages.gen";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";

  /** What is wrong with a build. Choosing the wrong build kind also asks for the right one. */
  type Props = {
    kind: string;
    kinds: ComponentProps<typeof ChoiceGroup>["options"];
    category: string;
    categories: ComponentProps<typeof SelectField>["options"];
  };
  let { kind, kinds, category, categories }: Props = $props();
</script>

{#snippet correct()}
  <SelectField
    name="category"
    label={m.buildReportCategory()}
    detail={m.buildReportOptional()}
    placeholder=""
    value={category}
    options={categories}
  />
{/snippet}

<ChoiceGroup
  name="kind"
  label={m.buildReportKind()}
  variant="cards"
  required
  value={kind}
  options={kinds}
  followUp={{ for: ["wrong_category"], content: correct }}
/>
