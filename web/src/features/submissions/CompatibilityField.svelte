<script lang="ts">
  import type { ChoiceOptionResponse } from "@/generated/types.gen";
  import type { ComponentProps } from "svelte";
  import { claimLabel, claimSpan, compatibilityEdition } from "@/locales/releases";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { editions, readCompatibility, type Edition, type EditionClaims } from "./compatibility";
  import type { FieldValue } from "./draft-form";

  /**
   * The editions a build works in, and for each the release it works from and, if it breaks
   * later, the one it stops working in. A new submission starts at the newest release
   * (`submitting`), which the server also assumes when none is chosen. Claims this can't
   * express, such as two separate ranges, are listed and can only be removed.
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
  let removed = $state<EditionClaims[]>([]);
  let breaking = $state<Edition[]>([]);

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

  const setSpan = (edition: Edition, works: string, breaks?: string) =>
    replace(edition, [
      { kind: "exact", first: works },
      ...(breaks === undefined ? [] : [{ kind: "exact" as const, first: breaks, exclude: true }]),
    ]);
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
    {@const span = claimSpan(claims)}
    {#if span}
      {@const known = releases(edition)}
      {@const works =
        span.works ??
        (submitting ? known.find((item) => item.kind === "release")?.value : undefined)}
      {@const start = known.find((item) => item.value === works)}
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
            if (typeof next !== "string" || next === "") return;
            const from = known.find((item) => item.value === next);
            const end = known.find((item) => item.value === span.breaks);
            // Keep the end only while it still comes after the start.
            setSpan(edition, next, from && end && end.rank < from.rank ? end.value : undefined);
          }}
        />
        {#if start && works !== undefined}
          {#if span.breaks !== undefined || breaking.includes(edition)}
            <Combobox
              {labels}
              {disabled}
              name="breaks"
              label={m.draftCompatibilityBreaksIn()}
              placeholder={m.draftCompatibilityChoose()}
              options={known.filter((item) => item.kind === start.kind && item.rank < start.rank)}
              value={span.breaks ?? ""}
              onchange={(next) => {
                if (typeof next === "string" && next !== "") setSpan(edition, works, next);
              }}
            />
            <Button
              size="sm"
              variant="quiet"
              {disabled}
              onclick={() => {
                breaking = breaking.filter((item) => item !== edition);
                if (span.breaks !== undefined) setSpan(edition, works);
              }}>{m.draftCompatibilityStillWorks()}</Button
            >
          {:else if known.some((item) => item.kind === start.kind && item.rank < start.rank)}
            <Button
              size="sm"
              variant="quiet"
              {disabled}
              onclick={() => (breaking = [...breaking, edition])}
              >{m.draftCompatibilityBreaksLater()}</Button
            >
          {/if}
        {/if}
      </Layout>
    {:else}
      <FieldGroup label={name} compound>
        {#each claims as claim, index (index)}
          <Layout pattern="cluster" gap="xs">
            <Text>{claimLabel(claim)}</Text>
            <Button
              size="xs"
              variant="quiet"
              {disabled}
              onclick={() =>
                replace(
                  edition,
                  claims.filter((_, n) => n !== index),
                )}>{m.draftRemoveOption({ label: claimLabel(claim) })}</Button
            >
          </Layout>
        {/each}
      </FieldGroup>
    {/if}
  {/each}
</FieldGroup>
