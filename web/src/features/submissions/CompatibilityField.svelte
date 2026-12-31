<script lang="ts">
  import type { ChoiceOptionResponse } from "@/generated/types.gen";
  import { tick, type ComponentProps } from "svelte";
  import X from "@lucide/svelte/icons/x";
  import { claimLabel, compatibilityEdition } from "@/locales/releases";
  import * as m from "@/locales/messages.gen";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import Text from "@/ui/content/Text.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { editions, type Edition, type EditionRows, type RangeRow } from "@/locales/releases";
  import { readCompatibility } from "./compatibility";
  import type { VersionSpec } from "@/generated/types.gen";
  import type { FieldValue } from "./draft-form";

  /** Keep version ranges and server evidence optional, even when both editions are selected. */
  type Props = {
    label: string;
    requiredLabel?: string;
    server?: {
      options: ChoiceOptionResponse[];
      value: string;
      error?: string;
      onedit: (value: string | null) => void;
    };
    error?: string;
    disabled?: boolean;
    submitting?: boolean;
    value: FieldValue;
    options: ChoiceOptionResponse[];
    labels: ComponentProps<typeof Combobox>["labels"];
    onedit: (value: VersionSpec) => void;
  };
  let {
    label,
    requiredLabel,
    server,
    error,
    disabled = false,
    submitting = false,
    value,
    options,
    labels,
    onedit,
  }: Props = $props();
  const id = $props.id();
  const entries = $derived(readCompatibility(value));
  /** The choice for a range without an end; the picker treats "" as nothing chosen. */
  const ONWARD = "onward";
  let removed = $state<EditionRows[]>([]);
  let excluding = $state<Edition[]>([]);
  function save(entries: EditionRows[]) {
    const spec: VersionSpec = {};
    for (const { edition, claims } of entries) {
      const include = claims.filter((item) => !item.exclude);
      const exclude = claims
        .filter((item) => item.exclude)
        .map(({ from, to }) => (to == null ? { from } : { from, to }));
      spec[edition === "Java" ? "java" : "bedrock"] = {
        ...(include.length > 0 && { include }),
        ...(exclude.length > 0 && { exclude }),
      };
    }
    onedit(spec);
  }
  const preset = $derived(server?.options.find((option) => option.value === server.value));

  /** An edition's releases, newest first. */
  const releases = (edition: Edition) =>
    options.flatMap(({ release }) =>
      release?.edition === edition
        ? [{ value: release.number, label: release.number, kind: release.kind, rank: release.rank }]
        : [],
    );

  function toggle(edition: Edition, enabled: boolean) {
    if (enabled) {
      const entry = removed.find((item) => item.edition === edition) ?? { edition, claims: [] };
      removed = removed.filter((item) => item.edition !== edition);
      save([...entries, entry]);
    } else {
      const entry = entries.find((item) => item.edition === edition);
      if (preset?.edition === edition) server?.onedit(null);
      if (entry) removed = [...removed, entry];
      save(entries.filter((item) => item.edition !== edition));
    }
  }

  const replace = (edition: Edition, claims: EditionRows["claims"]) =>
    save(entries.map((item) => (item.edition === edition ? { edition, claims } : item)));

  const fromId = (edition: Edition, index: number) => `${id}-${edition}-${index}`;

  /** Remove a range, and focus the one now in its place, whose remove button may be gone. */
  async function removeRange(edition: Edition, claims: RangeRow[], index: number) {
    replace(
      edition,
      claims.filter((_, n) => n !== index),
    );
    await tick();
    document.getElementById(fromId(edition, index))?.focus();
  }

  const saved = (rows: RangeRow[]) => rows.filter((claim) => claim.from !== "");

  function setRow(edition: Edition, rows: RangeRow[], index: number, first: string, last: string) {
    const claim: RangeRow = {
      from: first,
      ...(last !== ONWARD && { to: last }),
      ...(rows[index]?.exclude && { exclude: true }),
    };
    replace(edition, saved(rows.map((item, n) => (n === index ? claim : item))));
  }
</script>

<FieldGroup
  {label}
  {requiredLabel}
  {error}
  {disabled}
  compound
  help={{ label: m.draftHelpAbout({ label }), text: m.draftCompatibilityHelp() }}
>
  <Layout pattern="cluster" gap="lg">
    {#each editions as edition (edition)}
      {@const selected = entries.find((item) => item.edition === edition)}
      {@const latest = releases(edition).find((item) => item.kind === "release")?.value}
      <Layout pattern="cluster" gap="xs">
        <CheckField
          label={compatibilityEdition(edition)}
          name="edition"
          checked={!!selected}
          disabled={disabled || (entries.length === 1 && !!selected)}
          onchange={(event) => toggle(edition, event.currentTarget.checked)}
        />
        {#if selected}
          <Text size="sm" tone="muted"
            >{selected.claims.length > 0
              ? selected.claims.map(claimLabel).join(", ")
              : submitting && latest !== undefined
                ? m.buildReleasesOnward({ first: latest })
                : ""}</Text
          >
        {/if}
      </Layout>
    {/each}
  </Layout>
  {#each removed.filter((item) => item.claims.length > 0) as item (item.edition)}
    <Text size="sm" tone="muted"
      >{m.draftCompatibilityRemoving({
        edition: compatibilityEdition(item.edition),
        releases: item.claims.map(claimLabel).join(", "),
      })}</Text
    >
  {/each}
  {#each entries as { edition, claims } (edition)}
    {@const known = releases(edition)}
    {@const presets = server?.options.filter((item) => item.edition === edition) ?? []}
    {@const latest = known.find((item) => item.kind === "release")?.value}
    {@const ranges =
      submitting && claims.length === 0 && latest !== undefined ? [{ from: latest }] : claims}
    {@const rows: RangeRow[] = [...ranges, {from:""}, ...(excluding.includes(edition) ? [{from:"",exclude:true}] : [])]}
    <Layout gap="xs">
      {#if entries.length > 1}<Text weight="semibold">{compatibilityEdition(edition)}</Text>{/if}
      {#each rows as claim, index (index)}
        <Layout pattern="cluster" gap="xs" wrap={false}>
          {#if claim.exclude}
            <Text>{m.draftExcludeVersions()}</Text>
          {/if}
          {@const from = known.find((item) => item.value === claim.from)}
          <Combobox
            {labels}
            {disabled}
            id={fromId(edition, index)}
            name="from"
            label={m.draftCompatibilityFrom()}
            labelVisibility="hidden"
            width="full"
            class="min-w-0 flex-1"
            placeholder={m.draftCompatibilityFrom()}
            options={[
              ...(claim.exclude ? [] : presets).map((item) => ({
                ...item,
                group: m.draftServers(),
                description: undefined,
              })),
              ...known,
            ]}
            value={claim.from}
            onchange={(next) => {
              if (typeof next !== "string" || next === "") return;
              const match = presets.some((item) => item.value === next);
              if (match) {
                server?.onedit(next);
                if (next.startsWith("server-only:")) return;
                const release = next.split(" ").at(-1);
                if (release !== undefined && known.some((item) => item.value === release))
                  setRow(edition, rows, index, release, release);
                return;
              }
              const start = known.find((item) => item.value === next);
              const last = claim.to ?? ONWARD;
              const end = known.find((item) => item.value === last);
              const kept =
                claim.from !== "" &&
                claim.from !== claim.to &&
                (last === ONWARD || (start && start.kind === end?.kind && end.rank <= start.rank));
              setRow(edition, rows, index, next, kept ? last : next);
            }}
          />
          {#if from}
            <span aria-hidden="true">–</span>
            <Combobox
              {labels}
              {disabled}
              name="to"
              label={m.draftCompatibilityTo()}
              labelVisibility="hidden"
              width="full"
              class="min-w-0 flex-1"
              options={[
                { value: ONWARD, label: m.draftCompatibilityOnward() },
                ...known.filter((item) => item.kind === from.kind && item.rank <= from.rank),
              ]}
              value={claim.to ?? ONWARD}
              onchange={(next) => {
                if (typeof next === "string" && next !== "")
                  setRow(edition, rows, index, claim.from, next);
              }}
            />
          {/if}
          {#if claim.from !== "" && claims.length > 0}
            <IconButton
              icon={X}
              variant="quiet"
              size="sm"
              label={m.draftCompatibilityRemoveRange()}
              {disabled}
              onclick={() => void removeRange(edition, claims, index)}
            />
          {/if}
        </Layout>
      {/each}
      {#if !excluding.includes(edition)}
        <div>
          <InlineButton {disabled} onclick={() => (excluding = [...excluding, edition])}
            >{m.draftExcludeVersions()}</InlineButton
          >
        </div>
      {/if}
    </Layout>
  {/each}
  {#if server?.value}
    <Layout pattern="cluster">
      <Text size="sm">{preset?.label ?? m.draftServers()}</Text>
      <IconButton
        size="sm"
        icon={X}
        variant="quiet"
        {disabled}
        label={m.draftRemoveOption({ label: preset?.label ?? m.draftServers() })}
        onclick={() => {
          server.onedit(null);
          const [first] = entries;
          if (first) document.getElementById(fromId(first.edition, 0))?.focus();
        }}
      />
    </Layout>
  {/if}
  {#if server?.error}<Text tone="danger">{server.error}</Text>{/if}
</FieldGroup>
