<script lang="ts">
  import * as m from "@/locales/messages-account.gen";
  import SuggestionRequests from "@/features/catalogue/creators/SuggestionRequests.svelte";
  import NotificationList from "@/features/notifications/NotificationList.svelte";
  import MergeOffers from "@/features/catalogue/creators/MergeOffers.svelte";
  import OwnSuggestions from "@/features/catalogue/creators/OwnSuggestions.svelte";
  import FollowList from "@/features/settings/FollowList.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import SettingForm from "@/features/settings/SettingForm.svelte";
  import SettingSwitch from "@/features/settings/SettingSwitch.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import {
    suggestionFixtures,
    followFixtures,
    notificationFixtures,
  } from "@/workbench/account-fixtures";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const suggestions = suggestionFixtures();
</script>

<Story name="NotificationList" source="features/notifications/NotificationList.svelte" inert>
  <Variant label={m.storyComfortable()}>
    <NotificationList
      items={notificationFixtures()}
      label={m.storyNotifications()}
      empty={m.storyEmpty()}
      unread={2}
      returnTo="#notificationlist"
    />
  </Variant>
  <Variant label={m.storyBellPanel()}>
    <div class="max-w-dialog-sm">
      <NotificationList
        items={notificationFixtures().slice(0, 2)}
        label={m.storyNotifications()}
        empty={m.storyEmpty()}
        unread={2}
        returnTo="#notificationlist"
        compact
      />
    </div>
  </Variant>
</Story>

<Story name="FollowList" source="features/settings/FollowList.svelte" inert>
  <FollowList items={followFixtures()} />
</Story>

<Story name="SettingSwitch" source="features/settings/SettingSwitch.svelte" inert>
  <Layout pattern="grid" min="card-wide">
    <SettingSwitch
      intent="story"
      label={m.storyDirectMessages()}
      hint={m.storyMessagesFromTheBot()}
      checked
    />
    <SettingSwitch intent="story" label={m.storyWeeklyDigest()} checked={false} disabled />
  </Layout>
</Story>

<Story name="SettingForm" source="features/settings/SettingForm.svelte" inert>
  <SettingForm intent="story" value="java">
    <ChoiceGroup
      label={m.storyMinecraftEdition()}
      name="story-setting"
      value="java"
      options={[
        { value: "java", label: m.storyJava() },
        { value: "bedrock", label: m.storyBedrock() },
      ]}
    />
  </SettingForm>
</Story>

<Story name="OwnSuggestions" source="features/catalogue/creators/OwnSuggestions.svelte">
  <OwnSuggestions
    suggestions={[suggestions.pending]}
    names={[{ name: "CircuitSage", build_count: 3 }]}
    more={false}
    searchHref="#ownsuggestions"
  />
</Story>

<Story name="MergeOffers" source="features/catalogue/creators/MergeOffers.svelte" inert>
  <MergeOffers offers={[suggestions.merge]} />
</Story>

<Story name="SuggestionRequests" source="features/catalogue/creators/SuggestionRequests.svelte">
  <SuggestionRequests suggestions={[suggestions.pending, suggestions.approved]} />
</Story>
