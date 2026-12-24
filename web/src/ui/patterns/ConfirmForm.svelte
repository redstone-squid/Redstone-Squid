<script lang="ts">
  import Button from "@/ui/actions/Button.svelte";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { OverlayTrigger } from "@/ui/overlays/props";
  import ConfirmDialog from "@/ui/patterns/ConfirmDialog.svelte";

  /**
   * An action that asks first and then posts `fields` to `action`, such as revoking a device.
   *
   * Hydrated, the trigger opens a `ConfirmDialog` and confirming submits the form, so the page
   * reloads with its outcome. Without JavaScript the trigger links to `fallbackHref`, a page
   * that renders this component again with `confirming`: the same question as a notice with
   * the form, and a link back to `cancelHref`. Place that where it has room, such as under the
   * row's title.
   */
  type Props = {
    action: string;
    fields: Record<string, string>;
    trigger: OverlayTrigger;
    title: string;
    description?: string;
    consequences?: string[];
    confirmLabel: string;
    cancelLabel: string;
    closeLabel: string;
    pendingLabel?: string;
    tone?: "danger" | "default";
    fallbackHref: string;
    cancelHref: string;
    confirming?: boolean;
  };
  let {
    action,
    fields,
    trigger,
    title,
    description,
    consequences = [],
    confirmLabel,
    cancelLabel,
    closeLabel,
    pendingLabel,
    tone = "danger",
    fallbackHref,
    cancelHref,
    confirming = false,
  }: Props = $props();
  let form: HTMLFormElement | undefined = $state();
</script>

{#snippet hidden()}
  {#each Object.entries(fields) as [name, value] (name)}
    <input type="hidden" {name} {value} />
  {/each}
{/snippet}

{#if confirming}
  <Notice tone={tone === "danger" ? "danger" : "info"} role="alert" {title}>
    {#if description}<p>{description}</p>{/if}
    {#if consequences.length > 0}<BulletList items={consequences} />{/if}
    {#snippet actions()}
      <form method="post" {action}>
        <Layout pattern="cluster">
          {@render hidden()}
          <Button type="submit" size="sm" variant={tone === "danger" ? "danger" : "primary"}>
            {confirmLabel}
          </Button>
          <Button size="sm" variant="quiet" href={cancelHref}>{cancelLabel}</Button>
        </Layout>
      </form>
    {/snippet}
  </Notice>
{:else}
  <form method="post" {action} bind:this={form} hidden>{@render hidden()}</form>
  <ConfirmDialog
    {trigger}
    {title}
    {description}
    {consequences}
    {confirmLabel}
    {tone}
    {cancelLabel}
    {closeLabel}
    {pendingLabel}
    {fallbackHref}
    onConfirm={() => {
      form?.submit();
      // The page is leaving, so the dialog stays busy until Back restores the page.
      return new Promise<void>((resolve) => {
        addEventListener("pageshow", () => resolve(), { once: true });
      });
    }}
  />
{/if}
