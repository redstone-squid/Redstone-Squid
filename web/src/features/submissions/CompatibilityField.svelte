<script lang="ts">
  import type { ChoiceOptionResponse } from "@/generated/types.gen";
  import type { ComponentProps } from "svelte";
  import { carriesOn, claimLabel, compatibilityEdition } from "@/locales/releases";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import {
    editions,
    readCompatibility,
    type Edition,
    type EditionClaims,
    type ReleaseClaim,
  } from "./compatibility";
  import type { FieldValue } from "./draft-form";

  /**
   * The editions a build works in, each with one version or, after "Enter ranges", rows with
   * both ends. A new submission starts at the newest release (`submitting`), which the server
   * also assumes when none is chosen. The newest release carries on to later ones by itself; an
   * older one does when "Later versions too" is checked.
   */
  type Props = {
    label: string;
    detail?: string;
    hint?: string;
    error?: string;
    disabled?: boolean;
    submitting?: boolean;
    value: FieldValue;
    options: ChoiceOptionResponse[];
    labels: ComponentProps<typeof Combobox>["labels"];
    onedit: (value: { editions: EditionClaims[] }) => void;
  };
  let {
    label,
    detail,
    hint,
    error,
    disabled = false,
    submitting = false,
    value,
    options,
    labels,
    onedit,
  }: Props = $props();
  const entries = $derived(readCompatibility(value));
  /** The choice for a range without an end; the picker treats "" as nothing chosen. */
  const ONWARD = "onward";
  let removed = $state<EditionClaims[]>([]);
  let ranged = $state<Edition[]>([]);
  let adding = $state<Edition[]>([]);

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
      onedit({ editions: [...entries, entry] });
    } else {
      const entry = entries.find((item) => item.edition === edition);
      if (entry) removed = [...removed, entry];
      onedit({ editions: entries.filter((item) => item.edition !== edition) });
    }
  }

  const replace = (edition: Edition, claims: EditionClaims["claims"]) =>
    onedit({
      editions: entries.map((item) => (item.edition === edition ? { edition, claims } : item)),
    });

  const saved = (rows: ReleaseClaim[]) => rows.filter((claim) => claim.first !== "");

  /** Where a range ends, or `ONWARD` when it covers later releases, as one reaching the newest does. */
  function rangeEnd(claim: ReleaseClaim, known: ReturnType<typeof releases>) {
    const end = claim.last ?? claim.first;
    return carriesOn(claim) || isNewest(end, known) ? ONWARD : end;
  }

  const isNewest = (number: string, known: ReturnType<typeof releases>) => {
    const chosen = known.find((item) => item.value === number);
    return (
      chosen !== undefined &&
      !known.some((item) => item.kind === chosen.kind && item.rank < chosen.rank)
    );
  };

  function setRow(
    edition: Edition,
    rows: ReleaseClaim[],
    index: number,
    first: string,
    last: string,
  ) {
    if (rows[index]?.first === "") adding = adding.filter((item) => item !== edition);
    const claim: ReleaseClaim =
      last === ONWARD
        ? { kind: "from", first }
        : last === first
          ? { kind: "exact", first }
          : { kind: "between", first, last };
    replace(edition, saved(rows.map((item, n) => (n === index ? claim : item))));
  }
</script>

<FieldGroup {label} {hint} {detail} {error} {disabled}>
  <Layout pattern="cluster">
    {#each editions as edition (edition)}
      <CheckField
        label={compatibilityEdition(edition)}
        name="edition"
        checked={entries.some((item) => item.edition === edition)}
        disabled={disabled || (entries.length === 1 && entries[0]?.edition === edition)}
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
  {#each entries as { edition, claims } (edition)}
    {@const name = compatibilityEdition(edition)}
    {@const [only] = claims}
    {@const known = releases(edition)}
    {@const works =
      only?.first ??
      (submitting ? known.find((item) => item.kind === "release")?.value : undefined)}
    {@const rows = [
      ...(claims.length > 0 ? claims : [{ kind: "exact" as const, first: works ?? "" }]),
      ...(adding.includes(edition) ? [{ kind: "exact" as const, first: "" }] : []),
    ]}
    {#if claims.length <= 1 && only?.kind !== "between" && !ranged.includes(edition)}
      <Layout pattern="cluster" align="end">
        <Combobox
          {labels}
          {disabled}
          name="works"
          label={m.draftCompatibilityWorksFrom({ edition: name })}
          placeholder={m.draftCompatibilityUnstated()}
          options={known}
          value={works ?? ""}
          onchange={(next) => {
            if (typeof next === "string" && next !== "")
              replace(edition, [{ kind: "exact", first: next }]);
          }}
        />
        {#if only && !isNewest(only.first, known)}
          <CheckField
            label={m.draftCompatibilityOnward()}
            name="onward"
            checked={carriesOn(only)}
            {disabled}
            onchange={(event) =>
              replace(edition, [
                {
                  kind: event.currentTarget.checked === true ? "from" : "exact",
                  first: only.first,
                },
              ])}
          />
        {/if}
        <Button size="sm" variant="quiet" {disabled} onclick={() => (ranged = [...ranged, edition])}
          >{m.draftCompatibilityUseRanges()}</Button
        >
      </Layout>
    {:else}
      <FieldGroup label={m.draftCompatibilityWorksFrom({ edition: name })}>
        {#each rows as claim, index (index)}
          {#if claim.exclude}
            <Layout pattern="cluster" gap="xs">
              <Text>{claimLabel(claim)}</Text>
              {@render remove(edition, rows, index)}
            </Layout>
          {:else}
            {@const from = known.find((item) => item.value === claim.first)}
            <Layout pattern="cluster" align="end">
              <Combobox
                {labels}
                {disabled}
                name="from"
                label={m.draftCompatibilityFrom()}
                placeholder={m.draftCompatibilityChoose()}
                options={known}
                value={claim.first}
                onchange={(next) => {
                  if (typeof next !== "string" || next === "") return;
                  const start = known.find((item) => item.value === next);
                  const last = rangeEnd(claim, known);
                  const end = known.find((item) => item.value === last);
                  // Keep the end unless it now comes before the start.
                  const kept = last === ONWARD || (start && end && end.rank <= start.rank);
                  setRow(edition, rows, index, next, claim.first !== "" && kept ? last : next);
                }}
              />
              <Combobox
                {labels}
                disabled={disabled || from === undefined}
                name="to"
                label={m.draftCompatibilityTo()}
                options={[
                  { value: ONWARD, label: m.draftCompatibilityOnward() },
                  ...known.filter((item) => item.kind === from?.kind && item.rank <= from.rank),
                ]}
                value={from ? rangeEnd(claim, known) : ""}
                onchange={(next) => {
                  if (typeof next === "string" && next !== "")
                    setRow(edition, rows, index, claim.first, next);
                }}
              />
              {#if rows.length > 1}{@render remove(edition, rows, index)}{/if}
            </Layout>
          {/if}
        {/each}
        {#if !adding.includes(edition)}
          <div>
            <Button
              size="sm"
              variant="quiet"
              {disabled}
              onclick={() => (adding = [...adding, edition])}
              >{m.draftCompatibilityAddRange()}</Button
            >
          </div>
        {/if}
      </FieldGroup>
    {/if}
  {/each}
</FieldGroup>

{#snippet remove(edition: Edition, rows: ReleaseClaim[], index: number)}
  <Button
    size="sm"
    variant="quiet"
    {disabled}
    onclick={() => {
      // The blank row being added is not saved yet.
      if (rows[index]?.first === "") adding = adding.filter((item) => item !== edition);
      else replace(edition, saved(rows.filter((_, n) => n !== index)));
    }}>{m.draftCompatibilityRemoveRange()}</Button
  >
{/snippet}
