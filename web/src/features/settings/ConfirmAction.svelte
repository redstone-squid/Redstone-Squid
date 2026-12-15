<script lang="ts">
  import { settingRoute } from "@/navigation/accounts";
  import * as m from "@/locales/messages.gen";
  import type { OverlayTrigger } from "@/ui/overlays/props";
  import ConfirmForm from "@/ui/patterns/ConfirmForm.svelte";

  /**
   * A settings action that asks first: a `ConfirmForm` posting `intent` and `fields` to the
   * settings page `section`. Without JavaScript the page links to itself with `confirm=<key>`
   * and renders this again with `confirming`.
   */
  type Props = {
    section: string;
    key: string;
    intent: string;
    fields?: Record<string, string>;
    trigger: OverlayTrigger;
    title: string;
    description?: string;
    consequences?: string[];
    confirmLabel: string;
    tone?: "danger" | "default";
    confirming?: boolean;
    /** The list page the action sits on, kept in the confirm and cancel links. */
    page?: number;
  };
  let { section, key, intent, fields = {}, page, ...rest }: Props = $props();
  const route = $derived(settingRoute({ section }));
</script>

<ConfirmForm
  {...rest}
  action={route.href({ query: { page } })}
  fields={{ intent, ...fields }}
  cancelLabel={m.settingsCancel()}
  closeLabel={m.settingsClose()}
  pendingLabel={m.settingsWorking()}
  fallbackHref={route.href({ query: { confirm: key, page }, fragment: key })}
  cancelHref={route.href({ query: { page } })}
/>
