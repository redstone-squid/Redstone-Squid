<script lang="ts">
  import type { OtherHandle } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import ConfirmForm from "@/ui/patterns/ConfirmForm.svelte";
  import { handleName, platformLabel } from "@/locales/people";

  /**
   * Every account and link recorded for someone, including those only staff see, each with who
   * sees it and a way to remove it for good. Forms post `handle-visibility` or `handle-forget`
   * with the handle's ID to `action`, as the field named `actionField`. Without JavaScript, the
   * page at `action` asks about one handle's removal when its query has that handle as `confirm`.
   */
  type Props = {
    handles: OtherHandle[];
    label: string;
    action: string;
    actionField?: "action" | "intent";
    confirming?: number;
  };
  let { handles, label, action, actionField = "action", confirming }: Props = $props();
</script>

{#snippet forget(handle: OtherHandle, title: string)}
  <ConfirmForm
    {action}
    fields={{ [actionField]: "handle-forget", handle: String(handle.id) }}
    trigger={{ label: m.personHandleForget(), size: "xs", variant: "quiet" }}
    title={m.personHandleForgetTitle({ handle: title })}
    description={m.personHandleForgetDescription()}
    confirmLabel={m.personHandleForget()}
    cancelLabel={m.settingsCancel()}
    closeLabel={m.settingsClose()}
    pendingLabel={m.settingsWorking()}
    fallbackHref={`${action}?confirm=${String(handle.id)}`}
    cancelHref={action}
    confirming={confirming === handle.id}
  />
{/snippet}

<List {label}>
  {#each handles as handle (handle.id)}
    {@const title = handleName(handle)}
    <ListItem {title} density="compact">
      {#snippet meta()}
        <span>{platformLabel(handle.platform)}</span>
        {#if !handle.is_public}<Badge>{m.personHandleStaff()}</Badge>{/if}
      {/snippet}
      {#snippet trailing()}
        <Layout pattern="cluster" gap="2xs">
          <form method="post" {action}>
            <input type="hidden" name={actionField} value="handle-visibility" />
            <input type="hidden" name="handle" value={handle.id} />
            <Button type="submit" size="xs" name="public" value={String(!handle.is_public)}
              >{handle.is_public ? m.personHandleHide() : m.personHandleShow()}</Button
            >
          </form>
          {#if confirming !== handle.id}{@render forget(handle, title)}{/if}
        </Layout>
      {/snippet}
      {#if confirming === handle.id}{@render forget(handle, title)}{/if}
    </ListItem>
  {/each}
</List>
