<script lang="ts">
  import type { BuildDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildEditRoute } from "@/navigation/builds";
  import { MEASUREMENTS_FORM } from "@/navigation/review";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { measuredRows } from "./corrections";
  import MeasurementFields from "./MeasurementFields.svelte";

  /**
   * A pending build's measurements, which staff correct where they read them. Approving the
   * submission saves them too, since its button belongs to this form. Everything else about the
   * build is changed in the full editor.
   */
  type Props = {
    build: BuildDetail;
    /** The submission the build is under review in. */
    submission: string;
    /** Why the last correction was refused, with what was entered. */
    failure?: { message: string; values: Record<string, string> };
  };
  let { build, submission, failure }: Props = $props();
  const rows = $derived(measuredRows(build));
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
    <input type="hidden" name="submission_id" value={submission} />
    <input type="hidden" name="revision" value={build.revision} />
    <Layout pattern="stack" gap="sm">
      {#if failure}<Notice tone="danger" role="alert">{failure.message}</Notice>{/if}
      {#if rows.length === 0}
        <Text size="sm" tone="muted">{m.submissionMeasurementsScaled()}</Text>
      {:else}
        <MeasurementFields {rows} values={failure?.values} />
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
