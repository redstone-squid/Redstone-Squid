<script lang="ts">
  import X from "@lucide/svelte/icons/x";
  import { isEqual } from "es-toolkit";
  import { tick, untrack } from "svelte";
  import * as m from "@/locales/messages.gen";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Button from "@/ui/actions/Button.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import {
    LINK_KINDS,
    guessLinkKind,
    isWebUrl,
    readLinks,
    type DraftLink,
    type FieldValue,
    type LinkKind,
  } from "./draft-form";

  /**
   * Links as rows of an address and what it points to. The kind follows the address, such as
   * Video for a YouTube link, until the submitter picks one. Rows whose address is not a web
   * address stay here with an error and are not sent.
   */
  type Props = {
    label: string;
    error?: string;
    disabled?: boolean;
    value: FieldValue;
    max?: number;
    onedit: (links: DraftLink[]) => void;
    onerror: (message: string | null) => void;
  };
  let { label, error, disabled = false, value, max, onedit, onerror }: Props = $props();

  type Row = { url: string; kind: LinkKind; chosen: boolean };
  const rows = (links: DraftLink[]): Row[] => links.map((link) => ({ ...link, chosen: true }));
  let items = $state<Row[]>(untrack(() => rows(readLinks(value))));
  let list = $state<HTMLElement>();
  let announcement = $state("");
  function appendBlank() {
    if (!disabled && items.length < (max ?? Infinity) && items.at(-1)?.url.trim() !== "")
      items.push({ url: "", kind: "video", chosen: false });
  }
  untrack(appendBlank);

  async function remove(index: number) {
    items.splice(index, 1);
    changed();
    announcement = m.draftLinkRemoved({ n: index + 1 });
    await tick();
    list?.querySelectorAll("input")[index]?.focus();
  }
  const kindLabels = {
    video: m.draftLinkVideo,
    image: m.draftLinkImage,
    "world-download": m.draftLinkWorld,
  } satisfies Record<LinkKind, () => string>;
  const kinds = LINK_KINDS.map((kind) => ({ value: kind, label: kindLabels[kind]() }));
  const invalid = (row: Row) => row.url.trim() !== "" && !isWebUrl(row.url.trim());

  const links = (): DraftLink[] =>
    items.flatMap(({ url, kind }) => (url.trim() === "" ? [] : [{ url: url.trim(), kind }]));
  // Follow links saved elsewhere, but keep an address that can't be sent yet.
  $effect(() => {
    const saved = readLinks(value);
    untrack(() => {
      if (!items.some(invalid) && !isEqual(links(), saved)) {
        items = rows(saved);
        appendBlank();
      }
    });
  });

  function changed(): void {
    appendBlank();
    if (items.some(invalid)) {
      onerror(m.draftLinkInvalid());
      return;
    }
    onerror(null);
    onedit(links());
  }
</script>

<FieldGroup {label} labelVisibility="hidden" {error} compound>
  <div bind:this={list}>
    <Layout gap="xs">
      {#each items as item, i (item)}
        <Layout pattern="cluster" align="start" gap="xs" wrap={false}>
          <TextField
            label={m.draftLinkAddress()}
            labelVisibility="hidden"
            placeholder={m.draftPasteLink()}
            type="url"
            inputmode="url"
            width="full"
            class="flex-1"
            {disabled}
            error={invalid(item) ? m.draftLinkInvalid() : undefined}
            value={item.url}
            oninput={(event) => {
              item.url = event.currentTarget.value;
              if (!item.chosen) item.kind = guessLinkKind(item.url.trim());
              changed();
            }}
            onblur={() => {
              if (item.url.trim() === "" && i < items.length - 1) items.splice(i, 1);
            }}
          />
          {#if item.url.trim()}
            <SelectField
              label={m.draftLinkKind()}
              labelVisibility="hidden"
              options={kinds}
              class="w-2/5 max-w-field-sm"
              {disabled}
              value={item.kind}
              onchange={(event) => {
                item.kind = event.currentTarget.value as LinkKind;
                item.chosen = true;
                changed();
              }}
            />
            <Button
              icon={X}
              iconOnly
              variant="quiet"
              label={m.draftLinkRemove({ row: m.draftLinkRow({ n: i + 1 }) })}
              {disabled}
              onclick={() => void remove(i)}
            />
          {/if}
        </Layout>
      {/each}
    </Layout>
  </div>
  <span class="sr-only" role="status">{announcement}</span>
</FieldGroup>
