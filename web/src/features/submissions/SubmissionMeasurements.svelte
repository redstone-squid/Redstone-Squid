<script lang="ts">
  import type { BuildDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildEditRoute } from "@/navigation/builds";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import FieldTable from "@/ui/forms/FieldTable.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { MEASUREMENTS_FORM, measuredRows } from "./corrections";
  import type { SubmissionFailure } from "./status";

  /**
   * A pending build's measurements, which staff correct where they read them. Approving the
   * submission saves them too, since its button belongs to this form. Everything else about the
   * build is changed in the full editor.
   */
  type Props = {
    build: BuildDetail;
    /** Why the last correction was refused, with what was entered. */
    failure?: SubmissionFailure["correction"];
  };
  let { build, failure }: Props = $props();
  const rows = $derived(measuredRows(build));
  const units = { blocks: m.draftUnitBlocks, game_ticks: m.draftUnitGameTicks };
</script>

{#snippet editor()}
  <Text as="span" size="sm"
    ><InlineButton href={buildEditRoute({ id: build.id }).href()} data-hotkey="e"
      >{m.submissionEditAll()}</InlineButton
    ></Text
  >
{/snippet}

<Section title={m.submissionMeasurements()} panel actions={editor}>
  <form method="post" id={MEASUREMENTS_FORM}>
    <input type="hidden" name="revision" value={build.revision} />
    <Layout pattern="stack" gap="sm">
      {#if failure}<Notice tone="danger" role="alert">{failure.message}</Notice>{/if}
      {#if rows.length === 0}
        <Text size="sm" tone="muted">{m.submissionMeasurementsScaled()}</Text>
      {:else}
        <FieldTable
          label={m.submissionMeasurements()}
          columns={[{ id: "value", label: m.submissionMeasurements() }]}
          rows={rows.map(({ label }) => ({ id: label, label, cells: ["value"] }))}
        >
          {#snippet cell(label)}
            {@const row = rows.find((item) => item.label === label)}
            <Layout pattern="cluster" gap="2xs" wrap={false}>
              {#each row?.fields ?? [] as field, index (field.name)}
                {#if index > 0}<span class="text-fg-muted" aria-hidden="true">×</span>{/if}
                <div class="min-w-0 flex-1">
                  <TextField
                    size="sm"
                    width="full"
                    name={field.name}
                    label={field.label}
                    labelVisibility="hidden"
                    inputmode="numeric"
                    autocomplete="off"
                    suffix={row?.unit === undefined ? undefined : units[row.unit]()}
                    value={failure?.values[field.name] ?? field.value?.toString() ?? ""}
                  />
                </div>
              {/each}
            </Layout>
          {/snippet}
        </FieldTable>
        <Layout pattern="cluster" gap="xs">
          <Text as="span" size="sm"
            ><InlineButton type="submit" name="action" value="correct"
              >{m.submissionMeasurementsSave()}</InlineButton
            ></Text
          >
        </Layout>
      {/if}
    </Layout>
  </form>
</Section>
