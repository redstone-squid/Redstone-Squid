<script lang="ts">
  import { untrack } from "svelte";
  import type { SubmissionView } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import ChangeList from "./ChangeList.svelte";
  import { comparedVersion, reviewChanges } from "./review-versions";
  import VersionSelect from "./VersionSelect.svelte";

  /**
   * How the latest version of a submission differs from an earlier one, for a page whose facts
   * cannot show it themselves. Someone who voted on an earlier version is told that vote no
   * longer counts. Renders nothing until there is a second version.
   */
  type Props = { detail: Pick<SubmissionView, "conversation" | "fields"> };
  let { detail }: Props = $props();
  const versions = $derived(detail.conversation?.versions ?? []);
  const outdated = $derived(detail.conversation?.outdated_vote);
  let compared = $state(untrack(() => comparedVersion(detail) ?? 0));
  const rows = $derived(reviewChanges(versions[compared - 1]?.since ?? [], detail));
</script>

{#if versions.length > 1}
  <Layout pattern="stack" gap="md">
    {#if outdated}
      <Notice tone="warning">
        {outdated.choice === "deny"
          ? m.versionVotedAgainst({ version: outdated.version })
          : m.versionVotedFor({ version: outdated.version })}
      </Notice>
    {/if}
    <Section title={m.versionChanges()} panel>
      <Layout pattern="stack" gap="md">
        <VersionSelect latest={versions.length} bind:value={compared} />
        {#if rows.length > 0}<ChangeList {rows} />{/if}
      </Layout>
    </Section>
  </Layout>
{/if}
