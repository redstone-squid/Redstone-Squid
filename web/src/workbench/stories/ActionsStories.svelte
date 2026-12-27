<script lang="ts">
  import * as m from "@/locales/messages-actions.gen";
  import ArrowUpRight from "@lucide/svelte/icons/arrow-up-right";
  import Bell from "@lucide/svelte/icons/bell";
  import Download from "@lucide/svelte/icons/download";
  import Check from "@lucide/svelte/icons/check";
  import Plus from "@lucide/svelte/icons/plus";
  import Trash from "@lucide/svelte/icons/trash-2";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import CopyButton from "@/ui/actions/CopyButton.svelte";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  let pending = $state(false);
</script>

<Story name="Button" source="actions/Button" description={m.storyButtonDescription()}>
  {#each ["md", "sm", "xs"] as const as size (size)}
    <Variant label={m.storyButtonVariants({ size })}>
      <div class="flex flex-wrap items-center gap-3">
        <Button variant="primary" {size} icon={Plus}>{m.workbenchNewDraft()}</Button>
        <Button {size}>{m.storyPreview()}</Button>
        <Button variant="quiet" {size}>{m.storyCancel()}</Button>
        <Button variant="success" {size} icon={Check}>{m.reviewClaimApprove()}</Button>
        <Button variant="danger" {size} icon={Trash}>{m.storyRevoke()}</Button>
      </div>
    </Variant>
  {/each}
  <Variant label={m.storyLinkDisabledLinkDisabled()}>
    <div class="flex flex-wrap items-center gap-3">
      <Button href="#button" variant="primary" iconEnd={ArrowUpRight}
        >{m.submissionPageTitle()}</Button
      >
      <Button href="#button" disabled>{m.storyNoNextPage()}</Button>
      <Button disabled>{m.workbenchUnavailable()}</Button>
    </div>
  </Variant>
  <Variant label={m.storyPending()}>
    <div class="flex flex-wrap items-center gap-3">
      <Button variant="primary" pending pendingLabel={m.storySaving()}>{m.storySave()}</Button>
      <Button href="#button" pending pendingLabel={m.storySaving()}>{m.collectionDone()}</Button>
      <Button
        icon={Plus}
        {pending}
        pendingLabel={m.storySaving()}
        onclick={() => {
          pending = true;
          setTimeout(() => (pending = false), 1500);
        }}>{m.workbenchSaveDraft()}</Button
      >
    </div>
  </Variant>
  <Variant label={m.storyFullWidth()}>
    <Button variant="primary" fullWidth>{m.storySubmitForReview()}</Button>
  </Variant>
</Story>

<Story name="IconButton" source="actions/IconButton" description={m.storyIconButtonDescription()}>
  {#each ["md", "sm", "xs"] as const as size (size)}
    <Variant label={m.storyButtonVariants({ size })}>
      <div class="flex flex-wrap items-center gap-3">
        <IconButton {size} icon={Plus} label={m.storyAdd()} />
        <IconButton {size} variant="danger" icon={Trash} label={m.storyRevoke()} />
        <IconButton {size} variant="quiet" icon={Trash} label={m.storyRevoke()} />
        <IconButton {size} variant="quiet" icon={Plus} label={m.storyAdd()} disabled />
        <IconButton
          {size}
          variant="quiet"
          icon={Bell}
          label={m.notificationsBell({ count: 3 })}
          badge={m.notificationsBadge({ count: 3 })}
        />
      </div>
    </Variant>
  {/each}
</Story>

<Story
  name="InlineButton"
  source="actions/InlineButton"
  description={m.storyInlineButtonDescription()}
>
  <Variant label={m.storyInSentence()}>
    <p class="text-sm">
      {m.storyCopyFailed()}. <InlineButton>{m.storyRetry()}</InlineButton>
    </p>
  </Variant>
  <Variant label={m.storyInlineButtonStates()}>
    <div class="flex flex-wrap items-baseline gap-4 text-sm">
      <InlineButton>{m.storyClearField()}</InlineButton>
      <InlineButton icon={Plus}>{m.storyAdd()}</InlineButton>
      <InlineButton pending pendingLabel={m.storySaving()}>{m.storySave()}</InlineButton>
      <InlineButton disabled>{m.workbenchUnavailable()}</InlineButton>
    </div>
  </Variant>
</Story>

<Story name="CopyButton" source="actions/CopyButton" description={m.storyCopyButtonDescription()}>
  <!-- One control size per row: sm alone, md among a page's actions. -->
  <Layout pattern="stack" gap="lg">
    <Variant label={m.storyCopyWithText()}>
      <Layout pattern="cluster">
        <CopyButton
          value="mc.example.net:25565"
          label={m.storyCopyAddress()}
          copiedLabel={m.storyCopied()}
          failedLabel={m.storyCopyFailed()}
        />
      </Layout>
    </Variant>
    <Variant label={m.storyCopySizeMd()}>
      <Layout pattern="cluster">
        <Button href="#copybutton" icon={Download}>{m.storyDownload()}</Button>
        <CopyButton
          value="mc.example.net:25565"
          label={m.storyCopyAddress()}
          copiedLabel={m.storyCopied()}
          failedLabel={m.storyCopyFailed()}
          size="md"
        />
      </Layout>
    </Variant>
  </Layout>
</Story>
