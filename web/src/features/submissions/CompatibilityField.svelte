<script lang="ts">
  import type { ChoiceOptionResponse } from "@/generated/types.gen";
  import type { ComponentProps } from "svelte";
  import { claimLabel, compatibilityEdition } from "@/locales/releases";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import {
    claimKinds,
    editions,
    readCompatibility,
    type Edition,
    type ReleaseClaim,
    type EditionClaims,
  } from "./compatibility";
  import type { FieldValue } from "./draft-form";

  type Props = {
    label: string;
    detail?: string;
    hint?: string;
    error?: string;
    disabled?: boolean;
    value: FieldValue;
    options: ChoiceOptionResponse[];
    labels: ComponentProps<typeof Combobox>["labels"];
    onedit: (value: { editions: EditionClaims[] }) => void;
    onerror: (message: string | null) => void;
  };
  let {
    label,
    detail,
    hint,
    error,
    disabled = false,
    value,
    options,
    labels,
    onedit,
    onerror,
  }: Props = $props();
  const entries = $derived(readCompatibility(value));
  let editing = $state<{ edition: Edition; index: number; claim: ReleaseClaim } | null>(null);
  let removed = $state<EditionClaims[]>([]);
  const kindLabels = {
    exact: m.draftCompatibilityExact,
    from: m.draftCompatibilityFrom,
    between: m.draftCompatibilityBetween,
  };

  function toggle(edition: Edition, enabled: boolean) {
    if (enabled) {
      const entry = removed.find((item) => item.edition === edition) ?? { edition, claims: [] };
      removed = removed.filter((item) => item.edition !== edition);
      onedit({ editions: [...entries, entry] });
    } else {
      const entry = entries.find((item) => item.edition === edition);
      if (entry) removed = [...removed, entry];
      onedit({ editions: entries.filter((item) => item.edition !== edition) });
    }
  }

  function edit(edition: Edition, index: number, claim: ReleaseClaim) {
    editing = { edition, index, claim: { ...claim } };
    onerror(m.draftCompatibilityFinish());
  }

  function replace(entry: EditionClaims, claims: ReleaseClaim[]) {
    onedit({
      editions: entries.map((item) =>
        item.edition === entry.edition ? { ...entry, claims } : item,
      ),
    });
  }

  function close() {
    editing = null;
    onerror(null);
  }
  function apply(entry: EditionClaims) {
    if (!editing) return;
    const { index, claim } = editing;
    const updated: ReleaseClaim = {
      kind: claim.kind,
      first: claim.first,
      ...(claim.kind === "between" && { last: claim.last }),
      ...(claim.exclude && { exclude: true }),
    };
    const claims = entry.claims.slice();
    claims[index] = updated;
    close();
    replace(entry, claims);
  }
</script>

<FieldGroup {label} {hint} {detail} {error} {disabled}>
  <Layout pattern="cluster">
    {#each editions as edition (edition)}
      <CheckField
        label={compatibilityEdition(edition)}
        name="edition"
        checked={entries.some((item) => item.edition === edition)}
        disabled={disabled ||
          editing !== null ||
          (entries.length === 1 && entries[0]?.edition === edition)}
        onchange={(event) => toggle(edition, event.currentTarget.checked)}
      />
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
  {#each entries as entry (entry.edition)}
    <FieldGroup
      label={m.draftCompatibilityKnown({ edition: compatibilityEdition(entry.edition) })}
      compound
    >
      {#if entry.claims.length === 0}<Text size="sm" tone="muted">{m.buildReleaseUnknown()}</Text
        >{/if}
      {#each entry.claims as claim, index (index)}
        <Layout pattern="cluster" gap="xs">
          <Button
            size="sm"
            disabled={disabled || editing !== null}
            onclick={() => edit(entry.edition, index, claim)}>{claimLabel(claim)}</Button
          >
          <Button
            size="xs"
            variant="quiet"
            disabled={disabled || editing !== null}
            onclick={() =>
              replace(
                entry,
                entry.claims.filter((_, n) => n !== index),
              )}>{m.draftRemoveOption({ label: claimLabel(claim) })}</Button
          >
        </Layout>
      {/each}
      {#if editing?.edition === entry.edition}
        {@const releases = options.flatMap(({ release }) =>
          release?.edition === entry.edition
            ? [
                {
                  value: release.number,
                  label: release.number,
                  kind: release.kind,
                  rank: release.rank,
                },
              ]
            : [],
        )}
        {@const current = editing.claim}
        {@const start = releases.find((item) => item.value === current.first)}
        {@const ends = releases.filter(
          (item) => item.kind === start?.kind && item.rank <= start.rank,
        )}
        <ChoiceGroup
          label={m.draftCompatibilityKind()}
          name="claim-kind"
          variant="inline"
          options={claimKinds.map((value) => ({ value, label: kindLabels[value]() }))}
          value={current.kind}
          onchange={(next) => {
            current.kind = next as ReleaseClaim["kind"];
          }}
        />
        <Combobox
          {labels}
          name="first"
          label={current.kind === "exact" ? m.buildVersionsRelease() : m.draftCompatibilityFirst()}
          placeholder={m.draftCompatibilityChoose()}
          options={releases}
          value={current.first}
          onchange={(next) => {
            if (typeof next === "string") current.first = next;
          }}
        />
        {#if current.kind === "between"}
          <Combobox
            {labels}
            name="last"
            label={m.draftCompatibilityLast()}
            placeholder={m.draftCompatibilityChoose()}
            options={ends}
            value={current.last ?? ""}
            onchange={(next) => {
              if (typeof next === "string") current.last = next;
            }}
          />
        {/if}
        <Disclosure
          summary={m.draftCompatibilityAdvanced()}
          open={editing.index < entry.claims.length &&
            entry.claims[editing.index]?.exclude === true}
        >
          <CheckField
            name="exclude"
            label={m.draftCompatibilityExclude()}
            checked={current.exclude === true}
            onchange={(event) => {
              current.exclude = event.currentTarget.checked;
            }}
          />
        </Disclosure>
        <Layout pattern="cluster">
          <Button
            size="sm"
            disabled={disabled ||
              start === undefined ||
              (current.kind === "between" && !ends.some((item) => item.value === current.last))}
            onclick={() => apply(entry)}>{m.draftCompatibilityApply()}</Button
          >
          <Button size="sm" variant="quiet" onclick={close}>{m.commonCancel()}</Button>
        </Layout>
      {:else}
        <div>
          <Button
            size="sm"
            disabled={disabled || editing !== null}
            onclick={() => edit(entry.edition, entry.claims.length, { kind: "exact", first: "" })}
            >{m.draftCompatibilityAdd()}</Button
          >
        </div>
      {/if}
    </FieldGroup>
  {/each}
</FieldGroup>
