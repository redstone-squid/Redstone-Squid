<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import ListField from "@/ui/forms/ListField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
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
    detail?: string;
    hint?: string;
    error?: string;
    disabled?: boolean;
    value: FieldValue;
    max?: number;
    onedit: (links: DraftLink[]) => void;
    onerror: (message: string | null) => void;
  };
  let {
    label,
    detail,
    hint,
    error,
    disabled = false,
    value,
    max,
    onedit,
    onerror,
  }: Props = $props();

  type Row = { url: string; kind: LinkKind; chosen: boolean };
  let items = $state<Row[]>(readLinks(value).map((link) => ({ ...link, chosen: true })));
  const kindLabels = {
    video: m.draftLinkVideo,
    image: m.draftLinkImage,
    "world-download": m.draftLinkWorld,
  } satisfies Record<LinkKind, () => string>;
  const kinds = LINK_KINDS.map((kind) => ({ value: kind, label: kindLabels[kind]() }));
  const invalid = (row: Row) => row.url.trim() !== "" && !isWebUrl(row.url.trim());

  function changed(): void {
    if (items.some(invalid)) {
      onerror(m.draftLinkInvalid());
      return;
    }
    onerror(null);
    onedit(
      items.flatMap(({ url, kind }) => (url.trim() === "" ? [] : [{ url: url.trim(), kind }])),
    );
  }
</script>

<ListField
  {label}
  {detail}
  {hint}
  {error}
  bind:items={() => items, (next) => ((items = next), changed())}
  newItem={(): Row => ({ url: "", kind: "video", chosen: false })}
  {max}
  labels={{
    add: m.draftLinkAdd(),
    remove: (row) => m.draftLinkRemove({ row }),
    rowLabel: (n) => m.draftLinkRow({ n }),
    removed: (n) => m.draftLinkRemoved({ n }),
  }}
>
  {#snippet row(item: Row)}
    <Layout pattern="cluster" align="start">
      <TextField
        label={m.draftLinkAddress()}
        type="url"
        inputmode="url"
        width="md"
        {disabled}
        error={invalid(item) ? m.draftLinkInvalid() : undefined}
        value={item.url}
        oninput={(event) => {
          item.url = event.currentTarget.value;
          if (!item.chosen) item.kind = guessLinkKind(item.url.trim());
          changed();
        }}
      />
      <SelectField
        label={m.draftLinkKind()}
        options={kinds}
        {disabled}
        value={item.kind}
        onchange={(event) => {
          item.kind = event.currentTarget.value as LinkKind;
          item.chosen = true;
          changed();
        }}
      />
    </Layout>
  {/snippet}
</ListField>
