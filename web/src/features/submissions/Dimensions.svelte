<script lang="ts">
  import type { Snippet } from "svelte";
  import * as m from "@/locales/messages.gen";
  import Layout from "@/ui/layout/Layout.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import type { DraftField, FieldValue } from "./draft-form";

  type Props = {
    fields: DraftField[];
    category: string;
    values: Record<string, FieldValue>;
    cell: Snippet<[DraftField, boolean, string?, string?]>;
  };
  let { fields, values, category, cell }: Props = $props();

  const volume = $derived(
    fields.find((field) => ["reported_volume", "tile_volume"].includes(field.id)),
  );
  const approximate = $derived(fields.find((field) => field.id === "dimensions_approximate"));
  const axes = $derived(fields.filter((field) => field !== volume && field !== approximate));
  const capture = $derived(axes[0]?.id.startsWith("capture_") === true);
  const outer = $derived(capture || axes[0]?.id === "tile_width");
  const label = $derived(
    outer
      ? m.draftBuildSize()
      : category === "entrance"
        ? m.draftEntranceDimensions()
        : m.draftDoorDimensions(),
  );
  const labels = [m.draftExpansionWidth, m.draftExpansionHeight, m.draftExpansionDepth];
  const calculated = $derived.by(() => {
    if (!volume || axes.length !== 3) return undefined;
    let product = 1;
    for (const axis of axes) {
      const size = values[axis.id];
      if (typeof size !== "number") return undefined;
      product *= size;
    }
    return product;
  });
  const conflict = $derived(
    calculated !== undefined &&
      volume?.id === "reported_volume" &&
      typeof values.reported_volume === "number" &&
      values.reported_volume !== calculated &&
      values.reported_volume_approximate !== true &&
      values.dimensions_approximate !== true,
  );
</script>

<div class="@container">
  {#if axes.length}
    <FieldGroup
      {label}
      compound
      help={outer && !capture
        ? undefined
        : {
            label: m.draftHelpAbout({ label }),
            text: capture ? m.draftBuildSizeHelp() : m.draftDoorDimensionsHelp(),
          }}
    >
      <Layout pattern="cluster" gap="sm" align="start">
        <Layout class="flex-1 basis-64" gap="xs">
          <Layout pattern="cluster" align="start" gap="2xs" wrap={false}>
            {#each axes as axis, i (axis.id)}
              {#if i}<span
                  aria-hidden="true"
                  class="flex h-control items-center self-end text-fg-muted">×</span
                >{/if}
              <div class="min-w-0 flex-1">{@render cell(axis, false, labels[i]?.())}</div>
            {/each}
          </Layout>
          {#if approximate}{@render cell(approximate, false)}{/if}
        </Layout>
        {#if volume}<div class="w-40 max-w-full">
            {@render cell(volume, false, volume.label, calculated?.toString())}
          </div>{/if}
      </Layout>
      {#if conflict && calculated !== undefined}<Notice tone="warning"
          >{m.draftVolumeConflict({ volume: calculated })}</Notice
        >{/if}
    </FieldGroup>
  {:else}
    {#each fields as field (field.id)}{@render cell(field, false)}{/each}
  {/if}
</div>
