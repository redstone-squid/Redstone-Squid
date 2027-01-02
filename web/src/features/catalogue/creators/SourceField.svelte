<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import TextareaField from "@/ui/forms/TextareaField.svelte";

  /** How the visitor knows what they suggest. Accounts, links and merges need it. */
  type Props = { value?: string; label?: string; hint?: string; required?: boolean };
  let {
    value = "",
    label = m.personSource(),
    hint = m.personSourceHint(),
    required = false,
  }: Props = $props();
</script>

<TextareaField name="source" {label} {hint} {required} {value} maxlength={1000} rows={2} autosize />
