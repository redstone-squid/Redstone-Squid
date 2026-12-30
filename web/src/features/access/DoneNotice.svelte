<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import type { ChangeKind } from "@/navigation/access";
  import Notice from "@/ui/feedback/Notice.svelte";

  /** Confirms the change a visitor just saved, when they come back to the page they started from. */
  type Props = { done: ChangeKind | "create-role" | undefined };
  let { done }: Props = $props();
  const messages = {
    assign: m.accessDoneSaved,
    grant: m.accessDoneSaved,
    "pattern-add": m.accessDoneSaved,
    "include-add": m.accessDoneSaved,
    rank: m.accessDoneSaved,
    unassign: m.accessDoneRemoved,
    revoke: m.accessDoneRemoved,
    "pattern-remove": m.accessDoneRemoved,
    "include-remove": m.accessDoneRemoved,
    clear: m.accessDoneCleared,
    "delete-role": m.accessDoneDeleted,
    "create-role": m.accessDoneCreated,
  } satisfies Record<NonNullable<Props["done"]>, () => string>;
</script>

{#if done !== undefined}<Notice outcome tone="success" role="status">{messages[done]()}</Notice
  >{/if}
