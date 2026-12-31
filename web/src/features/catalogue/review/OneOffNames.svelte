<script lang="ts">
  import { onMount, untrack } from "svelte";
  import { buildHref, buildName } from "@/features/catalogue/builds/presentation";
  import type { OneOffNameView } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages-workspace.gen";
  import Button from "@/ui/actions/Button.svelte";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Image from "@/ui/data/Image.svelte";
  import FieldTable from "@/ui/forms/FieldTable.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { TagChoice } from "@/ui/lib/similar-tags";
  import { APPROVE_NAME, DROP_NAME, nameField } from "./names";

  /**
   * Tag names only one build uses, each with its words from the post, and what to change it to.
   * A suggestion is often wrong, so it waits for a press. One button saves every row changed.
   */
  type Props = {
    names: OneOffNameView[];
    choices: Record<OneOffNameView["kind"], TagChoice[]>;
    canApprove: boolean;
    canReject: boolean;
    /** What a refused save had chosen, by field. */
    chosen?: Record<string, string[]>;
  };
  let { names, choices, canApprove, canReject, chosen = {} }: Props = $props();

  const byField = $derived(new Map(names.map((row) => [nameField(row), row])));
  let hydrated = $state(false);
  onMount(() => (hydrated = true));
  const changes = $state<Record<string, string>>(
    untrack(() =>
      Object.fromEntries(names.map((row) => [nameField(row), chosen[nameField(row)]?.[0] ?? ""])),
    ),
  );
  const count = $derived(Object.values(changes).filter((value) => value !== "").length);
  const suggested = (row: OneOffNameView) =>
    row.suggestions.flatMap((key) => choices[row.kind].find((tag) => tag.key === key) ?? []);

  function options(row: OneOffNameView) {
    const best = suggested(row);
    const tags = [...best, ...choices[row.kind].filter((tag) => !best.includes(tag))];
    return [
      { value: "", label: m.namesLeave() },
      ...(canReject ? [{ value: DROP_NAME, label: m.namesRemove() }] : []),
      ...(canApprove && row.kind === "showcase"
        ? [{ value: APPROVE_NAME, label: m.namesNew() }]
        : []),
      ...(canApprove ? tags.map(({ key, name }) => ({ value: key, label: name })) : []),
    ];
  }
</script>

<form method="post">
  <Layout pattern="stack" gap="md">
    <FieldTable
      label={m.reviewTabNames()}
      columns={[
        { id: "post", label: m.namesPost() },
        { id: "build", label: m.namesBuild() },
        { id: "tags", label: m.namesTags() },
        { id: "change", label: m.namesChange() },
      ]}
      rows={names.map((row) => ({
        id: nameField(row),
        label: row.name,
        cells: ["post", "build", "tags", "change"],
      }))}
    >
      {#snippet cell(field, column)}
        {@const row = byField.get(field)}
        {#if row === undefined}<!-- Every row comes from `names`. -->
        {:else if column === "post"}
          {#if row.excerpt}
            <Text as="span" size="sm" class="wrap-anywhere"
              >{row.excerpt.before}<mark class="rounded-xs bg-accent-soft text-fg"
                >{row.excerpt.name}</mark
              >{row.excerpt.after}</Text
            >
          {:else}<Text as="span" size="sm" tone="muted">{m.namesNoPost()}</Text>{/if}
        {:else if column === "build"}
          <Layout pattern="cluster" gap="xs" align="center" wrap={false}>
            {#if row.build.preview}<span class="w-16 shrink-0"
                ><Image
                  src={row.build.preview.thumbnail_url ?? row.build.preview.url}
                  alt=""
                  width={128}
                  height={96}
                  fit="cover"
                  fallback="icon"
                  fallbackLabel={m.issueUnavailable()}
                /></span
              >{/if}
            <Text as="span" size="sm"
              ><Link href={buildHref(row.build.id)} target="_blank" rel="noopener noreferrer"
                >{buildName(row.build)}</Link
              ></Text
            >
          </Layout>
        {:else if column === "tags"}
          <Text as="span" size="sm">{formatList(row.build.tags.map((tag) => tag.name))}</Text>
        {:else}
          <Layout pattern="stack" gap="2xs">
            <SelectField
              name={field}
              label={m.namesChangeNamed({ name: row.name })}
              labelVisibility="hidden"
              width="full"
              options={options(row)}
              bind:value={changes[field]}
            />
            {#if hydrated && canApprove && changes[field] === ""}
              <Layout pattern="cluster" gap="sm">
                {#each suggested(row) as tag (tag.key)}
                  <Text as="span" size="sm"
                    ><InlineButton type="button" onclick={() => (changes[field] = tag.key)}
                      >{tag.name}</InlineButton
                    ></Text
                  >
                {/each}
              </Layout>
            {/if}
          </Layout>
        {/if}
      {/snippet}
    </FieldTable>
    <div>
      <Button type="submit" variant="primary" size="sm" disabled={hydrated && count === 0}
        >{m.namesSave({ count })}</Button
      >
    </div>
  </Layout>
</form>
