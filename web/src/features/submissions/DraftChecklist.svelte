<script lang="ts">
  import type { BuildEditMode, DraftViewer } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Progress from "@/ui/feedback/Progress.svelte";
  import ErrorSummary from "@/ui/forms/ErrorSummary.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { SUBMIT_ANCHOR } from "./draft-form";
  import type { validateDraft } from "./draft-validation";

  type Props = {
    viewer: DraftViewer;
    mode?: BuildEditMode;
    /** Required answers filled in so far, of how many. */
    required: { filled: number; required: number };
    blockers: ReturnType<typeof validateDraft>["blockers"];
    attempted: boolean;
    summaryKey: number;
    stale: boolean;
    failure: string | null;
    rebase: () => Promise<void>;
  };
  let { viewer, mode, required, blockers, attempted, summaryKey, stale, failure, rebase }: Props =
    $props();
  const reviewNote = $derived(
    mode !== undefined
      ? {
          direct: m.draftEditDirect,
          field_dependent: m.draftEditFieldDependent,
          propose: m.draftEditPropose,
          unavailable: m.draftEditPropose,
        }[mode]()
      : undefined,
  );
</script>

<Section id={SUBMIT_ANCHOR} title={m.draftSubmitTitle()} surface>
  <Layout pattern="stack">
    {#if required.required > 0}
      <Progress
        kind="meter"
        label={m.draftRequiredProgress({
          filled: required.filled,
          required: required.required,
        })}
        value={required.filled}
        max={required.required}
        tone={required.filled === required.required ? "success" : "accent"}
      />
    {/if}
    {#if attempted}
      {#key summaryKey}
        <ErrorSummary title={m.draftBlockersTitle()} errors={blockers} />
      {/key}
    {/if}
    {#if !attempted || blockers.length === 0}
      {#if blockers.length > 0}
        <Layout pattern="stack" gap="xs">
          <Text weight="semibold">{m.draftChecklistTitle()}</Text>
          <Layout as="ul" pattern="stack" gap="2xs" aria-label={m.draftChecklistTitle()}>
            {#each blockers as blocker (`${blocker.fieldId}:${blocker.message}`)}
              <li>
                <Link href={`#${blocker.fieldId}`}>{blocker.checklist ?? blocker.message}</Link>
              </li>
            {/each}
          </Layout>
        </Layout>
      {:else}
        <Text tone="muted">{m.draftChecklistDone()}</Text>
      {/if}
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
      <Text tone="muted">{reviewNote ?? m.draftSubmitNote()}</Text>
    {:else if viewer.can_edit}
      <Text tone="muted">{m.draftOwnerSubmits()}</Text>
    {/if}
  </Layout>
</Section>
