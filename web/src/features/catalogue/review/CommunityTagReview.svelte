<script lang="ts">
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import type { TagProposalDetail, TagUse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { reviewRoute } from "@/navigation/review";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  type Props = {
    management: {
      tags: TagProposalDetail[];
      current?: TagProposalDetail;
      uses: TagUse[];
      total: number;
      previous: string | null;
      next: string | null;
    } | null;
    canRevise: boolean;
    canReassign: boolean;
  };
  let { management, canRevise, canReassign }: Props = $props();
  const tag = $derived(management?.current);
  const options = $derived(
    (management?.tags ?? [])
      .filter((item) => item.status === "approved" && item.id !== tag?.id && item.edition === null)
      .map((item) => ({ label: item.name, value: String(item.id) })),
  );
</script>

{#snippet identity(source: TagProposalDetail)}
  <input type="hidden" name="tag_id" value={source.id} />
  <input type="hidden" name="revision" value={source.revision} />
{/snippet}

{#if !management}
  <Link href={reviewRoute.href({ query: { tab: "tags", manage: 0 } })}>{m.reviewManageTags()}</Link>
{:else}
  <Section title={m.reviewManageTags()} level={3}>
    <Layout pattern="stack" gap="lg">
      <form method="get" data-in-place>
        <input type="hidden" name="tab" value="tags" />
        <Layout pattern="cluster" align="end">
          <SelectField
            name="manage"
            label={m.tagsCommunity()}
            required
            placeholder={m.reviewTagChoose()}
            value={String(tag?.id ?? "")}
            data-open-tag
            options={management.tags.map((item) => ({
              value: String(item.id),
              label:
                item.status === "archived" ? m.reviewArchivedTag({ name: item.name }) : item.name,
            }))}
          />
          <!-- `assign.ts` opens a tag once it is chosen. -->
          <div class="not-noscript:hidden">
            <Button type="submit">{m.reviewOpenTag()}</Button>
          </div>
        </Layout>
      </form>
      {#if tag}
        <Text>{tag.name} · {m.tagsBuildCount({ count: management.total })}</Text>
        {#each tag.previous_meanings ?? [] as old (old.revision)}
          <Text tone="muted"
            >{m.reviewTagRevision({ revision: old.revision })} · {old.name} · {old.description ??
              ""}</Text
          >
        {/each}
        {#if canRevise && tag.status === "approved"}
          <form method="post">
            <input type="hidden" name="action" value="tag-define" />
            <Layout pattern="stack" gap="sm">
              {@render identity(tag)}
              <TextField
                name="name"
                label={m.draftTagName()}
                value={tag.name}
                maxlength={80}
                required
              />
              <TextField
                name="description"
                label={m.draftTagDefinition()}
                value={tag.description ?? ""}
                maxlength={300}
                required
              />
              <Button type="submit">{m.reviewSaveDefinition()}</Button>
            </Layout>
          </form>
        {:else}
          <Text>{tag.description ?? ""}</Text>
        {/if}
        {#if canReassign && tag.status === "approved" && options.length}
          <form method="post">
            <input type="hidden" name="action" value="tag-reassign" />
            <Layout pattern="stack" gap="sm">
              {@render identity(tag)}
              <SelectField
                name="merge_into"
                label={m.reviewMergeInto()}
                {options}
                placeholder={m.reviewTagChoose()}
                required
              />
              <CheckField required label={m.reviewConfirmMerge({ name: tag.name })} />
              <Button type="submit">{m.reviewMergeTags()}</Button>
            </Layout>
          </form>
        {/if}
        {#if canReassign && (tag.status === "approved" || management.uses.length)}
          <form method="post">
            <input type="hidden" name="action" value="tag-reassign" />
            <Layout pattern="stack" gap="md">
              {@render identity(tag)}
              <Text>{m.reviewSplitHint()}</Text>
              {#each management.uses as use (use.build_id)}
                <input type="hidden" name="build_id" value={use.build_id} />
                <Layout pattern="cluster">
                  <Link href={buildHref(use.build_id)}>#{use.build_id}</Link>
                  {#if use.definition_revision}<Text tone="muted"
                      >{m.reviewTagRevision({ revision: use.definition_revision })}</Text
                    >{/if}
                  {#if use.inherited_from}<Text tone="muted"
                      >{m.reviewInherited({ id: use.inherited_from })}</Text
                    >{/if}
                </Layout>
                <Layout pattern="cluster" align="end">
                  <SelectField
                    name={`targets-${use.build_id}`}
                    multiple
                    label={m.reviewReplacementTags()}
                    {options}
                  />
                  <CheckField name={`remove-${use.build_id}`} label={m.reviewRemoveTag()} />
                </Layout>
              {/each}
              <Layout pattern="cluster">
                {#if management.previous}<Link href={management.previous}>{m.commonPrevious()}</Link
                  >{/if}
                {#if management.next}<Link href={management.next}>{m.commonNext()}</Link>{/if}
              </Layout>
              <CheckField required label={m.reviewConfirmSplit({ name: tag.name })} />
              <Button type="submit">{m.reviewSaveSplit()}</Button>
            </Layout>
          </form>
        {/if}
      {/if}
    </Layout>
  </Section>
{/if}
