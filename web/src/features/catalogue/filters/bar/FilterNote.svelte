<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";

  /** Why a filter's panel has nothing to choose: its choices are loading, failed, or ruled out. */
  type Props = { empty: boolean; pending?: boolean; failed?: boolean };
  let { empty, pending = false, failed = false }: Props = $props();
</script>

{#if pending}
  <Text size="sm" tone="muted">{failed ? m.recordsFilterFailed() : m.recordsFilterLoading()}</Text>
{:else if empty}
  <Text size="sm" tone="muted">{m.recordsFilterNoneLeft()}</Text>
{/if}
