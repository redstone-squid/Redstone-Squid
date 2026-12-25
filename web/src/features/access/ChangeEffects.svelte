<script lang="ts">
  import type { ChangePreviewDetail } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Heading from "@/ui/content/Heading.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { AccessDirectory } from "./directory";
  import { outcomes } from "./effects";
  import PermissionList from "./PermissionList.svelte";

  /** What a change will do: who gains, loses and keeps which permissions. People it treats alike share a list. */
  type Props = { preview: ChangePreviewDetail; directory: AccessDirectory };
  let { preview, directory }: Props = $props();
  const groups = $derived(outcomes(preview.effects, directory));

  const parts = [
    { key: "gained", title: m.accessGains },
    { key: "lost", title: m.accessLoses },
    { key: "kept", title: m.accessKeeps },
  ] as const;
</script>

<Layout pattern="stack" gap="md">
  {#if preview.subjects.length === 0}
    <Text tone="muted">{m.accessNobodyAffected()}</Text>
  {:else if groups.length === 0}
    <Text tone="muted">{m.accessNoEffect()}</Text>
  {/if}
  {#each groups as outcome (outcome.names.join("\n"))}
    {@const names = formatList(outcome.names)}
    {#each parts as { key, title } (key)}
      {#if outcome[key].length > 0}
        <Layout pattern="stack" gap="xs">
          <Heading level={2} size="sm">{title({ names, count: outcome.names.length })}</Heading>
          <PermissionList
            label={title({ names, count: outcome.names.length })}
            items={outcome[key]}
            {directory}
            limit={6}
          />
        </Layout>
      {/if}
    {/each}
  {/each}
  {#if !preview.memberships_known}
    <Notice tone="warning">{m.accessMembershipsUnknown()}</Notice>
  {/if}
</Layout>
