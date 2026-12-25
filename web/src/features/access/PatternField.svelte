<script lang="ts">
  import type { ComponentProps } from "svelte";
  import TextField from "@/ui/forms/TextField.svelte";

  /** A permission typed by name, with the browser suggesting `options`. */
  type Props = ComponentProps<typeof TextField> & { options: { value: string; label: string }[] };
  let { options, ...field }: Props = $props();
  const listId = $props.id();
</script>

<TextField
  {...field}
  list={listId}
  autocapitalize="none"
  autocorrect="off"
  autocomplete="off"
  spellcheck={false}
/>
<datalist id={listId}>
  {#each options as { value, label } (value)}<option {value}>{label}</option>{/each}
</datalist>
