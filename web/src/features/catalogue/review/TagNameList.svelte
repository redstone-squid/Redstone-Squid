<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import { onMount, tick } from "svelte";
  import { postInPlace } from "@/api-client/post-in-place";
  import { buildHref, linkPreview } from "@/features/catalogue/presentation";
  import type { ReviewedNameView } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { focusAfterRemoval } from "@/ui/lib/focus";
  import { similarTags, type TagChoice } from "@/ui/lib/similar-tags";

  /**
   * A measurement request has no build values to map. Only legacy names have
   * holders whose tags can be corrected in bulk.
   *
   * Hydrated, a decision applies in place and its row says what happened, so the reviewer keeps
   * their place in the queue, and focus moves to the next open one. A row whose builds didn't
   * all change shows why and stays open.
   */
  type Props = {
    names: ReviewedNameView[];
    choices: Record<ReviewedNameView["kind"], TagChoice[]>;
    label: string;
    canApprove: boolean;
    canReject: boolean;
  };
  let { names, choices, label, canApprove, canReject }: Props = $props();

  type Row = { pending: boolean; done?: string; error?: string };
  const rows = $state<Record<string, Row>>({});
  let hydrated = $state(false);
  onMount(() => (hydrated = true));

  let root = $state<HTMLElement>();
  const openRows = () =>
    [...(root?.querySelectorAll("li") ?? [])].filter((row) => row.querySelector("form"));

  const rowKey = (item: ReviewedNameView) => `${item.kind}:${item.name}:${item.proposal?.id ?? ""}`;

  async function decide(event: SubmitEvent, item: ReviewedNameView): Promise<void> {
    if (!hydrated) return;
    event.preventDefault();
    const form = event.currentTarget as HTMLFormElement;
    const fields = new FormData(form);
    const key = rowKey(item);
    const button = event.submitter;
    const row = form.closest("li");
    rows[key] = { pending: true };
    let index = -1;
    try {
      await postInPlace(form);
      index = openRows().findIndex((open) => open === row);
      const tag = choices[item.kind].find((choice) => choice.key === fields.get("tag_key"));
      const action = fields.get("action");
      rows[key] = {
        pending: false,
        done:
          action === "tag-map"
            ? m.reviewTagMappedNamed({ tag: tag?.name ?? "" })
            : action === "tag-approve"
              ? m.reviewTagApproved()
              : m.reviewTagDropped(),
      };
    } catch (caught) {
      rows[key] = { pending: false, error: (caught as Error).message };
    }
    // Disabling or removing the pressed button loses its focus, unless the reviewer moved on.
    const focused = document.activeElement;
    if (focused !== document.body && row?.contains(focused) !== true) return;
    await tick();
    if (index === -1) button?.focus();
    else
      focusAfterRemoval(
        openRows().map((open) =>
          open.querySelector<HTMLElement>("button:enabled, input:enabled:not([type=hidden])"),
        ),
        index,
        root,
      );
  }
</script>

<div bind:this={root}>
  <List {label}>
    {#each names as item (rowKey(item))}
      {@const row = rows[rowKey(item)] ?? { pending: false }}
      {@const measurement =
        item.proposal && item.proposal.value_type !== "none" ? item.proposal : null}
      {@const options = measurement ? [] : choices[item.kind]}
      {@const similar = similarTags(item.name, options)}
      <ListItem
        title={item.name}
        description={measurement
          ? m.reviewMeasurement({ type: measurement.value_type })
          : m.reviewTagSummary({ kind: item.kind, count: item.builds })}
      >
        {#snippet meta()}
          {#if item.proposal}
            <span
              >{m.reviewProposedBy({
                name: item.proposal.proposer?.name ?? m.reportsFormerMember(),
              })}</span
            >
          {/if}
          {#if item.examples.length > 0}
            <Layout pattern="cluster" gap="xs">
              {m.reviewTagUsedOn()}
              {#each item.examples as build (build.id)}
                <Link href={buildHref(build.id)} hoverCard={linkPreview.build(build.id)}
                  >{build.catalogue_name.inline}</Link
                >
              {/each}
            </Layout>
          {/if}
        {/snippet}
        {#if row.done}
          <div role="status">
            <Layout pattern="cluster" gap="xs">
              <Check class="size-4 text-success" aria-hidden="true" />
              <Text as="span" size="sm" tone="success">{row.done}</Text>
            </Layout>
          </div>
        {:else}
          <Layout pattern="cluster" gap="sm" align="end">
            {#if canApprove && item.kind === "showcase"}
              <form method="post" onsubmit={(event) => decide(event, item)}>
                <input type="hidden" name="action" value="tag-approve" />
                <input type="hidden" name="kind" value={item.kind} />
                <input type="hidden" name="name" value={item.name} />
                <input type="hidden" name="tag_id" value={item.proposal?.id ?? ""} />
                <input type="hidden" name="revision" value={item.proposal?.revision ?? ""} />
                <Button type="submit" variant="primary" size="sm" disabled={row.pending}>
                  {m.reviewTagApprove()}
                </Button>
              </form>
            {/if}
            {#if canApprove}
              {#each similar as tag, index (tag.key)}
                <form method="post" onsubmit={(event) => decide(event, item)}>
                  <input type="hidden" name="action" value="tag-map" />
                  <input type="hidden" name="kind" value={item.kind} />
                  <input type="hidden" name="name" value={item.name} />
                  <input type="hidden" name="tag_key" value={tag.key} />
                  <Button
                    type="submit"
                    size="sm"
                    variant={index === 0 && item.kind !== "showcase" ? "primary" : "secondary"}
                    disabled={row.pending}
                  >
                    {m.reviewTagMapNamed({ tag: tag.name })}
                  </Button>
                </form>
              {/each}
            {/if}
            {#if canApprove && options.length > 0}
              <form method="post" onsubmit={(event) => decide(event, item)}>
                <input type="hidden" name="action" value="tag-map" />
                <input type="hidden" name="kind" value={item.kind} />
                <input type="hidden" name="name" value={item.name} />
                <Layout pattern="cluster" gap="sm" align="end">
                  <Combobox
                    name="tag_key"
                    label={similar.length > 0 ? m.reviewTagMapOther() : m.reviewTagMapTo()}
                    placeholder={m.reviewTagChoose()}
                    options={options.map((tag) => ({
                      value: tag.key,
                      label: tag.name,
                      description: tag.aliases.length > 0 ? tag.aliases.join(", ") : undefined,
                    }))}
                    labels={{
                      toggle: m.draftShowOptions(),
                      noResults: m.draftNoOptions(),
                      loading: m.draftLoadingOptions(),
                      error: m.draftOptionsFailed(),
                      remove: (name) => m.draftRemoveOption({ label: name }),
                    }}
                    required
                    disabled={row.pending}
                  />
                  <Button type="submit" size="sm" disabled={row.pending}>{m.reviewTagMap()}</Button>
                </Layout>
              </form>
            {/if}
            {#if canReject}
              <!-- Destructive, so it sits apart from the choices that keep the name's meaning. -->
              <form class="ms-auto" method="post" onsubmit={(event) => decide(event, item)}>
                <input
                  type="hidden"
                  name="action"
                  value={measurement ? "measurement-reject" : "tag-drop"}
                />
                {#if measurement}
                  <input type="hidden" name="tag_id" value={measurement.id} />
                  <input type="hidden" name="revision" value={measurement.revision} />
                {/if}
                <input type="hidden" name="kind" value={item.kind} />
                <input type="hidden" name="name" value={item.name} />
                <Button type="submit" size="sm" variant="quiet" disabled={row.pending}>
                  {item.builds > 0 ? m.reviewTagDrop() : m.reviewTagReject()}
                </Button>
              </form>
            {/if}
          </Layout>
          {#if row.error}<div role="alert">
              <Text size="sm" tone="danger">{row.error}</Text>
            </div>{/if}
        {/if}
      </ListItem>
    {/each}
  </List>
</div>
