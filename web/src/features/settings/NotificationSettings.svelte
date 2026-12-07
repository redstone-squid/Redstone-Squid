<script lang="ts">
  import type { ComponentProps } from "svelte";
  import BellOff from "@lucide/svelte/icons/bell-off";
  import type {
    NotificationPreferencesDetail,
    NotificationSubscriptionDetail,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import BulletList from "@/ui/content/BulletList.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import FollowList from "./FollowList.svelte";
  import SettingSwitch from "./SettingSwitch.svelte";

  /**
   * Where notifications go, what arrives without following anything, and what the visitor
   * follows. `reviewer` adds new submissions to the automatic list.
   */
  type Props = {
    preferences: NotificationPreferencesDetail;
    follows: (NotificationSubscriptionDetail & { href: string | null })[];
    total: number;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    reviewer: boolean;
  };
  let { preferences, follows, total, pagination, reviewer }: Props = $props();

  const automatic = $derived([
    m.settingsAutomaticReviews(),
    m.settingsAutomaticRecords(),
    m.settingsAutomaticDrafts(),
    ...(reviewer ? [m.settingsAutomaticSubmissions()] : []),
  ]);
</script>

<Layout pattern="stack" gap="xl">
  <Section id="channels" title={m.settingsChannels()} surface>
    <Layout pattern="stack" gap="lg">
      <SettingSwitch
        intent="web"
        label={m.settingsChannelInbox()}
        hint={m.settingsChannelInboxHint()}
        checked={preferences.web_enabled}
      />
      {#if preferences.dm_suspended}
        <Notice tone="warning" title={m.settingsDmSuspendedTitle()}>
          {m.settingsDmSuspended()}
        </Notice>
      {/if}
      <SettingSwitch
        intent="dm"
        label={m.settingsChannelDiscord()}
        hint={m.settingsChannelDiscordHint()}
        checked={preferences.dm_enabled && !preferences.dm_suspended}
      />
    </Layout>
  </Section>
  <Section
    id="automatic"
    title={m.settingsAutomatic()}
    description={m.settingsAutomaticDescription()}
  >
    <BulletList items={automatic} />
  </Section>
  <Section
    id="following"
    title={m.settingsFollowing()}
    description={total > 0 ? m.settingsFollowingCount({ count: total }) : undefined}
  >
    {#if follows.length === 0}
      <EmptyState
        icon={BellOff}
        title={m.settingsFollowingEmpty()}
        description={m.settingsFollowingEmptyHint()}
      />
    {:else}
      <FollowList items={follows} />
      <Pagination
        {...pagination}
        labels={{ nav: m.navPagination(), previous: m.commonPrevious(), next: m.commonNext() }}
      />
    {/if}
  </Section>
</Layout>
