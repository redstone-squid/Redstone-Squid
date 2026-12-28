<script lang="ts">
  import type { BuildEditMode, DraftViewer } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import ErrorSummary from "@/ui/forms/ErrorSummary.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { SUBMIT_ANCHOR } from "./draft-form";
  import type { validateDraft } from "./draft-validation";

  type Props = {
    viewer: DraftViewer;
    mode?: BuildEditMode;
    /** An edit draft's build is still in review. */
    pending?: boolean;
    blockers: ReturnType<typeof validateDraft>["blockers"];
    attempted: boolean;
    summaryKey: number;
    stale: boolean;
    failure: string | null;
    rebase: () => Promise<void>;
  };
  let {
    viewer,
    mode,
    pending = false,
    blockers,
    attempted,
    summaryKey,
    stale,
    failure,
    rebase,
  }: Props = $props();
</script>

<div id={SUBMIT_ANCHOR} tabindex="-1">
  <Layout pattern="stack">
    {#if attempted}
      {#key summaryKey}
        <ErrorSummary title={m.draftBlockersTitle()} errors={blockers} />
      {/key}
    {/if}
    {#if stale}
      <Notice tone="warning" role="alert" title={m.draftStaleTitle()}>
        {m.draftStaleBody()}
        {#snippet actions()}
          <Button size="sm" onclick={() => void rebase()}>{m.draftStaleRebase()}</Button>
        {/snippet}
      </Notice>
    {/if}
    {#if failure}<Notice tone="danger" role="alert">{failure}</Notice>{/if}
    {#if viewer.role !== "editor" && viewer.can_edit}
      {#if pending}<Text tone="muted">{m.draftEditPending()}</Text>
      {:else if mode === "field_dependent"}<Text tone="muted">{m.draftEditFieldDependent()}</Text>
      {:else if mode === undefined}<Text tone="muted">{m.draftSubmitNote()}</Text>{/if}
    {:else if viewer.can_edit}
      <Text tone="muted">{m.draftOwnerSubmits()}</Text>
    {/if}
  </Layout>
</div>
