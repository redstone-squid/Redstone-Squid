<script lang="ts">
  import { ApiError } from "@/api-client/api-error";
  import { errorMessage, type BrowserApi } from "@/api-client/mutation";
  import { submissionDraftChangeCategory } from "@/generated/sdk.gen";
  import type { FormManifestResponse, StoredDraftResponse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import ConfirmDialog from "@/ui/patterns/ConfirmDialog.svelte";
  import { readStrings, readTags, DraftForm, type OptionSets } from "./draft-form";
  import type { DraftSnapshot, DraftSync } from "./draft-sync";

  /**
   * What kind of build a draft is. Answers the new kind has no field for are deleted, so they
   * are listed and confirmed first. The form follows the category, so changing it reloads the
   * page.
   */
  type Props = {
    api: BrowserApi;
    draft: StoredDraftResponse;
    manifest: FormManifestResponse;
    options: OptionSets;
    form: DraftForm;
    values: DraftSnapshot["values"];
    sync: DraftSync;
    disabled: boolean;
    /** Finish work the reload would lose, before the category changes. */
    onchanging: () => Promise<void>;
  };
  let { api, draft, manifest, options, form, values, sync, disabled, onchanging }: Props = $props();

  const categories = $derived(
    manifest.categories.map(({ code, label }) => ({ value: code, label })),
  );
  // svelte-ignore state_referenced_locally
  let category = $state(draft.category);
  let confirming = $state(false);
  let error = $state<string>();
  /** Answers the chosen category has no field for, which moving to it deletes. */
  const lost = $derived.by(() => {
    if (category === draft.category) return [];
    const next = new DraftForm(manifest, { category, origin: draft.origin }, options);
    return form.sections
      .flatMap((section) => section.fields)
      .flatMap((field) => {
        const answer = values[field.id];
        if (!next.field(field.id))
          return !form.companion(field) && form.display(field, answer) !== null
            ? [field.label]
            : [];
        const selected =
          field.control === "showcase_tags"
            ? readTags(answer).map((tag) => tag.key)
            : readStrings(answer);
        return form
          .options(field)
          .filter(
            (option) =>
              selected.includes(option.value) &&
              (option.applies_to?.length ?? 0) > 0 &&
              option.applies_to?.includes(category) === false,
          )
          .map((option) => option.label);
      });
  });

  async function change(): Promise<void> {
    error = undefined;
    await sync.flush();
    if (sync.snapshot.status !== "saved") {
      error = m.draftCategoryUnsaved();
      throw new Error("The draft has unsaved answers.");
    }
    try {
      await onchanging();
      await sync.save();
      await api.mutate(
        (headers) =>
          submissionDraftChangeCategory({
            client: api.client,
            headers,
            path: { draft_id: sync.id },
            body: { base_revision: sync.revision, category },
          }),
        { idempotencyKey: crypto.randomUUID() },
      );
    } catch (caught) {
      error = errorMessage(ApiError.from(caught));
      throw caught;
    }
    location.reload();
  }

  function choose(): void {
    if (category === draft.category) return;
    if (lost.length > 0) confirming = true;
    else void change().catch(() => (category = draft.category));
  }
</script>

{#if categories.length > 1}
  <SelectField
    label={m.draftCategory()}
    labelVisibility="hidden"
    width="sm"
    options={categories}
    {disabled}
    error={confirming ? undefined : error}
    bind:value={category}
    onchange={choose}
  />
  <ConfirmDialog
    bind:open={
      () => confirming,
      (open) => {
        confirming = open;
        // Reloading replaces the page, so a dialog that closes was cancelled.
        if (!open) category = draft.category;
      }
    }
    title={m.draftCategoryChange({
      category: categories.find((item) => item.value === category)?.label ?? category,
    })}
    description={m.draftCategoryLost()}
    consequences={lost}
    confirmLabel={m.draftCategoryConfirm()}
    cancelLabel={m.draftCategoryKeep()}
    closeLabel={m.draftClose()}
    {error}
    onConfirm={change}
  />
{/if}
