<script lang="ts">
  import CopyButton from "@/ui/actions/CopyButton.svelte";

  /**
   * An identifier, command or secret to copy, with the copy button inside its frame. The
   * frame fits the value and wraps a long one. One click selects the whole value, so it can be
   * copied without JavaScript too.
   */
  type Props = {
    value: string;
    copyLabels: { label: string; copied: string; failed: string };
  };
  let { value, copyLabels }: Props = $props();
</script>

<!-- One line of the value is exactly as tall as the button, so the two stay level when the
     value wraps and the frame keeps its height before the button appears. -->
<div
  class="flex w-fit max-w-full min-w-0 items-start gap-1 rounded-sm border border-line bg-surface-muted p-1 ps-3"
>
  <code class="min-w-0 py-1 font-mono text-sm leading-5 wrap-anywhere select-all">{value}</code>
  <CopyButton
    {value}
    label={copyLabels.label}
    copiedLabel={copyLabels.copied}
    failedLabel={copyLabels.failed}
    variant="quiet"
    size="xs"
    iconOnly
    class="shrink-0 text-fg-muted hover:text-fg"
  />
</div>
