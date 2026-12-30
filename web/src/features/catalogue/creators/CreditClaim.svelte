<script lang="ts">
  import UserCheck from "@lucide/svelte/icons/user-check";
  import * as m from "@/locales/messages.gen";
  import ConfirmForm from "@/ui/patterns/ConfirmForm.svelte";

  /** "Ask to be credited" as `name`, on the `count` builds nobody owns yet. */
  type Props = {
    name: string;
    count: number;
    /** This page, and this page asking for confirmation without JavaScript. */
    href: string;
    confirmHref: string;
    confirming: boolean;
  };
  let { name, count, href, confirmHref, confirming }: Props = $props();
</script>

<ConfirmForm
  action={href}
  fields={{ action: "claim" }}
  trigger={{ label: m.creditedNameClaim(), variant: "primary", icon: UserCheck }}
  title={m.creditedNameRequestTitle({ name })}
  description={m.creditedNameRequestDescription({ name, count })}
  confirmLabel={m.creditedNameRequestSubmit()}
  cancelLabel={m.creditedNameClaimCancel()}
  closeLabel={m.settingsClose()}
  pendingLabel={m.settingsWorking()}
  tone="default"
  fallbackHref={confirmHref}
  cancelHref={href}
  {confirming}
/>
