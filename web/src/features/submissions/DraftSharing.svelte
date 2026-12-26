<script lang="ts">
  import UserPlus from "@lucide/svelte/icons/user-plus";
  import X from "@lucide/svelte/icons/x";
  import { ApiError, unwrap } from "@/api-client/api-error";
  import { errorMessage, type BrowserApi } from "@/api-client/mutation";
  import {
    submissionDraftEditorsList,
    submissionDraftEditorsAdd,
    submissionDraftEditorsRemove,
  } from "@/generated/sdk.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import CopyButton from "@/ui/actions/CopyButton.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Dialog from "@/ui/overlays/Dialog.svelte";

  let { api, draftId }: { api: BrowserApi; draftId: string } = $props();
  let editors = $state<string[]>([]);
  let pending = $state(false);
  let error = $state<string>();
  let account = $state("");
  let accountInput = $state<HTMLInputElement>();
  let link = $state("");

  async function update(action: "invite" | "remove" | "list", id = "") {
    if (pending) return;
    pending = true;
    error = undefined;
    const client = api.client;
    const path = { draft_id: draftId };
    try {
      if (action === "list") {
        link = window.location.href.split("#")[0] ?? "";
        editors = unwrap(await submissionDraftEditorsList({ client, path })).editors;
      } else {
        const { data } = await api.mutate(
          (headers) =>
            action === "invite"
              ? submissionDraftEditorsAdd({ client, headers, path, body: { account_id: id } })
              : submissionDraftEditorsRemove({
                  client,
                  headers,
                  path: { ...path, account_id: id },
                }),
          { idempotencyKey: crypto.randomUUID() },
        );
        editors = data.editors;
        if (action === "invite") account = "";
        // The pressed button is now gone or disabled.
        accountInput?.focus();
      }
    } catch (caught) {
      error = errorMessage(ApiError.from(caught));
    } finally {
      pending = false;
    }
  }
</script>

<Dialog
  title={m.draftShare()}
  description={m.draftShareHelp()}
  closeLabel={m.draftClose()}
  trigger={{ icon: UserPlus, iconOnly: true, label: m.draftShare(), variant: "quiet" }}
  onOpenChange={(open) => {
    if (open === true) void update("list");
  }}
>
  <Layout gap="md">
    <form
      onsubmit={(e) => {
        e.preventDefault();
        void update("invite", account.trim());
      }}
    >
      <Layout pattern="cluster" gap="xs" align="end" wrap={false}>
        <TextField
          class="flex-1"
          label={m.settingsAccountId()}
          bind:value={account}
          bind:input={accountInput}
          required
        />
        <Button type="submit" variant="primary" disabled={pending || account.trim() === ""}
          >{m.draftInvite()}</Button
        >
      </Layout>
    </form>
    {#if error}<Notice tone="danger" role="alert">{error}</Notice>{/if}
    {#each editors as editor (editor)}
      <Layout pattern="split" gap="xs" class="text-sm" wrap={false}>
        <span class="wrap-anywhere">{editor}</span>
        <IconButton
          size="sm"
          icon={X}
          variant="quiet"
          label={m.draftRemoveOption({ label: editor })}
          disabled={pending}
          onclick={() => void update("remove", editor)}
        />
      </Layout>
    {/each}
  </Layout>
  {#snippet footer()}
    <CopyButton
      value={link}
      label={m.draftCopyLink()}
      copiedLabel={m.settingsCopied()}
      failedLabel={m.settingsCopyFailed()}
    />
  {/snippet}
</Dialog>
