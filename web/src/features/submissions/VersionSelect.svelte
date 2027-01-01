<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import SelectField from "@/ui/forms/SelectField.svelte";

  /** Picks the earlier version to compare the latest of `latest` with; 0 compares with none. */
  type Props = { latest: number; value: number };
  let { latest, value = $bindable() }: Props = $props();
</script>

<SelectField
  label={m.versionCompare()}
  width="sm"
  bind:value={() => String(value), (chosen) => (value = Number(chosen))}
  options={[
    { value: "0", label: m.versionCompareNone() },
    ...Array.from({ length: latest - 1 }, (_, i) => ({
      value: String(i + 1),
      label: m.versionNumber({ version: i + 1 }),
    })),
  ]}
/>
