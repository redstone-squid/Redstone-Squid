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
  import CopyButton from "@/ui/actions/CopyButton.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Dialog from "@/ui/overlays/Dialog.svelte";

  let { api, draftId }: { api: BrowserApi; draftId: string } = $props();
  let editors = $state<string[]>([]);
  let pending = $state(false);
  let error = $state<string>();
  let account = $state("");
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
    if (open) void update("list");
  }}
>
  <div class="grid gap-4">
    <form
      class="flex items-end gap-2"
      onsubmit={(e) => {
        e.preventDefault();
        void update("invite", account.trim());
      }}
    >
      <TextField class="flex-1" label={m.settingsAccountId()} bind:value={account} required />
      <Button type="submit" variant="primary" disabled={pending || !account.trim()}
        >{m.draftInvite()}</Button
      >
    </form>
    {#if error}<Notice tone="danger" role="alert">{error}</Notice>{/if}
    {#each editors as editor (editor)}
      <div class="flex items-center justify-between gap-2 text-sm">
        <span class="wrap-anywhere">{editor}</span>
        <Button
          size="sm"
          icon={X}
          variant="quiet"
          iconOnly
          label={m.draftRemoveOption({ label: editor })}
          disabled={pending}
          onclick={() => void update("remove", editor)}
        />
      </div>
    {/each}
  </div>
  {#snippet footer()}
    <CopyButton
      value={link}
      label={m.draftCopyLink()}
      copiedLabel={m.settingsCopied()}
      failedLabel={m.settingsCopyFailed()}
    />
  {/snippet}
</Dialog>
