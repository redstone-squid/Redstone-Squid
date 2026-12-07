<script lang="ts">
  import { settingRoute } from "@/navigation/accounts";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { OverlayTrigger } from "@/ui/overlays/props";
  import ConfirmDialog from "@/ui/patterns/ConfirmDialog.svelte";

  /**
   * A settings action that asks first, such as revoking a device. It posts `intent` and
   * `fields` to the settings page `section`.
   *
   * Hydrated, the trigger opens a dialog and confirming submits the form, so the page reloads
   * with its outcome. Without JavaScript the trigger links to the page with `confirm=<key>`, and
   * the page renders this component again with `confirming`, which shows the same question as a
   * notice with the form. Place that where it has room, such as under the row's title.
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
  let {
    section,
    key,
    intent,
    fields = {},
    trigger,
    title,
    description,
    consequences = [],
    confirmLabel,
    tone = "danger",
    confirming = false,
    page,
  }: Props = $props();
  const route = $derived(settingRoute({ section }));
  let form: HTMLFormElement | undefined = $state();
</script>

{#snippet hidden()}
  <input type="hidden" name="intent" value={intent} />
  {#each Object.entries(fields) as [name, value] (name)}
    <input type="hidden" {name} {value} />
  {/each}
{/snippet}

{#if confirming}
  <Notice tone={tone === "danger" ? "danger" : "info"} role="alert" {title}>
    {#if description}<p>{description}</p>{/if}
    {#if consequences.length > 0}<BulletList items={consequences} />{/if}
    {#snippet actions()}
      <form method="post" action={route.href({ query: { page } })}>
        <Layout pattern="cluster">
          {@render hidden()}
          <Button type="submit" size="sm" variant={tone === "danger" ? "danger" : "primary"}>
            {confirmLabel}
          </Button>
          <Button size="sm" variant="quiet" href={route.href({ query: { page } })}>
            {m.settingsCancel()}
          </Button>
        </Layout>
      </form>
    {/snippet}
  </Notice>
{:else}
  <form method="post" bind:this={form} hidden>{@render hidden()}</form>
  <ConfirmDialog
    {trigger}
    {title}
    {description}
    {consequences}
    {confirmLabel}
    {tone}
    cancelLabel={m.settingsCancel()}
    closeLabel={m.settingsClose()}
    pendingLabel={m.settingsWorking()}
    fallbackHref={route.href({ query: { confirm: key, page }, fragment: key })}
    onConfirm={() => {
      form?.submit();
      // The page is leaving; keep the dialog busy until it does.
      return new Promise<void>(() => undefined);
    }}
  />
{/if}
