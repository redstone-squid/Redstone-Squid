<script lang="ts">
  import * as m from "@/locales/messages-tasks.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import ConfirmDialog from "@/ui/patterns/ConfirmDialog.svelte";
  import ConfirmForm from "@/ui/patterns/ConfirmForm.svelte";
  import Switch from "@/ui/forms/Switch.svelte";
  import type { SaveState } from "@/ui/feedback/save-state";
  import type { MediaItem, MediaStatus } from "@/ui/patterns/media";
  import MediaUploader from "@/ui/patterns/MediaUploader.svelte";
  import FlashNotice from "@/ui/patterns/FlashNotice.svelte";
  import CopyField from "@/ui/patterns/CopyField.svelte";
  import OneTimeSecret from "@/ui/patterns/OneTimeSecret.svelte";
  import StepFlow from "@/ui/patterns/StepFlow.svelte";
  import SettingsList from "@/ui/patterns/SettingsList.svelte";
  import Variant from "./Variant.svelte";
  import Story from "./Story.svelte";

  let revokeError = $state<string>();
  const wait = () => new Promise<void>((resolve) => setTimeout(resolve, 800));
  const saveLabels = {
    idle: "",
    dirty: m.storyUnsaved(),
    saving: m.storySaving(),
    saved: m.storySaved(),
    offline: m.storyOffline(),
    error: m.storyCouldNotSave(),
    conflict: m.storyChangedElsewhere(),
    retry: m.storyRetry(),
  };
  const settingStates = $state<Record<string, SaveState>>({
    dm: "idle",
    digest: "saved",
    mentions: "error",
  });
  async function saveSetting(id: string): Promise<void> {
    settingStates[id] = "saving";
    await wait();
    settingStates[id] = id === "mentions" ? "error" : "saved";
  }
  let media = $state<MediaItem[]>([
    {
      id: "front",
      name: "front-view.png",
      status: "ready",
      primary: true,
      thumb: { src: "/favicon.svg", width: 32, height: 32 },
    },
    { id: "open", name: "door-opening.mp4", status: "processing" },
    { id: "wiring", name: "wiring-closeup.png", status: "uploading", progress: 40 },
    { id: "huge", name: "full-build-render.png", status: "failed", error: m.storyLargerThan8Mb() },
    { id: "old", name: "old-screenshot.png", status: "removed" },
  ]);
  function setMedia(id: string, change: Partial<MediaItem>): void {
    media = media.map((item) => (item.id === id ? { ...item, ...change } : item));
  }
  const mediaStatus: Record<MediaStatus, string> = {
    queued: m.storyWaitingToUpload(),
    uploading: m.storyUploading(),
    processing: m.storyProcessing(),
    ready: m.storyReady(),
    failed: m.storyUploadFailed(),
    removed: m.storyRemoved(),
  };
  const mergeSteps = ["code", "preview", "confirm"];
  let mergeStep = $state("code");
  const stepLabels = {
    pending: m.storyNotStarted(),
    current: m.storyCurrentStep(),
    done: m.storyDone(),
    error: m.storyNeedsAttention(),
  };
</script>

<Story
  name="ConfirmDialog"
  source="patterns/ConfirmDialog"
  description={m.storyConfirmdialogDescription()}
>
  <Layout pattern="cluster" gap="lg">
    <Variant label={m.storyDanger()}>
      <ConfirmDialog
        title={m.storyRevokeLaptopCli()}
        description={m.storyDeviceSignsOut()}
        confirmLabel={m.storyRevoke()}
        cancelLabel={m.storyCancel()}
        closeLabel={m.storyClose()}
        pendingLabel={m.storyRevoking()}
        trigger={{ label: m.storyRevokeDevice(), variant: "danger" }}
        fallbackHref="#confirmdialog"
        onConfirm={wait}
      />
    </Variant>
    <Variant label={m.storyTypedConfirmation()}>
      <ConfirmDialog
        title={m.storyMergeAccountsQuestion()}
        consequences={[
          m.storyBuildsMoveToCircuitsage(),
          m.storySignInLinksRemoved(),
          m.storyCannotBeUndone(),
        ]}
        requireText={{
          label: m.storyTypeCircuitsage(),
          expected: "CircuitSage",
          error: m.storyTypeAccountNameExactly(),
        }}
        confirmLabel={m.storyMergeAccounts()}
        cancelLabel={m.storyCancel()}
        closeLabel={m.storyClose()}
        trigger={{ label: m.storyMergeAccounts() }}
        onConfirm={wait}
      />
    </Variant>
    <Variant label={m.storyError()}>
      <ConfirmDialog
        title={m.storyRejectThisProposal()}
        confirmLabel={m.storyReject()}
        cancelLabel={m.storyCancel()}
        closeLabel={m.storyClose()}
        error={revokeError}
        trigger={{ label: m.storyReject() }}
        onConfirm={async () => {
          await wait();
          revokeError = m.storyProposalChanged();
          throw new Error("conflict");
        }}
      />
    </Variant>
    <Variant label={m.storyDefaultTone()}>
      <ConfirmDialog
        tone="default"
        title={m.storyPublishTheDraft()}
        description={m.storyStaffWillReview()}
        confirmLabel={m.storyPublish()}
        cancelLabel={m.storyNotYet()}
        closeLabel={m.storyClose()}
        trigger={{ label: m.storyPublish(), variant: "primary" }}
        onConfirm={wait}
      />
    </Variant>
  </Layout>
</Story>

{#snippet confirmForm(confirming: boolean)}
  <ConfirmForm
    action="#confirmform"
    fields={{ device: "laptop" }}
    title={m.storyRevokeLaptopCli()}
    description={m.storyDeviceSignsOut()}
    confirmLabel={m.storyRevoke()}
    cancelLabel={m.storyCancel()}
    closeLabel={m.storyClose()}
    pendingLabel={m.storyRevoking()}
    trigger={{ label: m.storyRevokeDevice(), variant: "danger" }}
    fallbackHref="#confirmform"
    cancelHref="#confirmform"
    {confirming}
  />
{/snippet}

<Story
  name="ConfirmForm"
  source="patterns/ConfirmForm"
  description={m.storyConfirmformDescription()}
>
  <Layout pattern="stack" gap="lg">
    <Variant label={m.storyDialog()}>{@render confirmForm(false)}</Variant>
    <Variant label={m.storyWithoutJavascript()}>{@render confirmForm(true)}</Variant>
  </Layout>
</Story>

{#snippet dmSwitch()}
  <Switch
    label={m.storyDirectMessages()}
    hint={m.storyMessagesFromTheBot()}
    checked
    onchange={() => saveSetting("dm")}
  />
{/snippet}
{#snippet digestSwitch()}
  <Switch label={m.storyWeeklyDigest()} onchange={() => saveSetting("digest")} />
{/snippet}
{#snippet mentionsSwitch()}
  <Switch
    label={m.storyMentions()}
    error={m.storyDiscordDmsClosed()}
    onchange={() => saveSetting("mentions")}
  />
{/snippet}

<Story
  name="SettingsList"
  source="patterns/SettingsList"
  description={m.storySettingslistDescription()}
>
  <SettingsList
    title={m.storyNotifications()}
    description={m.storyChangesSaveAsYouMakeThem()}
    labels={saveLabels}
    onRetry={saveSetting}
    items={[
      { id: "dm", control: dmSwitch, state: settingStates.dm ?? "idle" },
      { id: "digest", control: digestSwitch, state: settingStates.digest ?? "idle" },
      { id: "mentions", control: mentionsSwitch, state: settingStates.mentions ?? "idle" },
    ]}
  />
</Story>

<Story name="StepFlow" source="patterns/StepFlow" description={m.storyStepflowDescription()}>
  <StepFlow
    label={m.storyMergeProgress()}
    current={mergeStep}
    labels={stepLabels}
    steps={[
      {
        id: "code",
        label: m.storyEnterTheCode(),
        status: mergeStep === "code" ? "pending" : "done",
      },
      {
        id: "preview",
        label: m.storyReviewTheMerge(),
        status: mergeStep === "confirm" ? "done" : "pending",
      },
      { id: "confirm", label: m.storyConfirm(), status: "pending" },
    ]}
  >
    <Layout pattern="cluster">
      <Button
        disabled={mergeStep === "code"}
        onclick={() => (mergeStep = mergeSteps[mergeSteps.indexOf(mergeStep) - 1] ?? "code")}
        >{m.storyBack()}</Button
      >
      <Button
        variant="primary"
        disabled={mergeStep === "confirm"}
        onclick={() => (mergeStep = mergeSteps[mergeSteps.indexOf(mergeStep) + 1] ?? "confirm")}
        >{m.storyContinue()}</Button
      >
    </Layout>
  </StepFlow>
  <Variant label={m.storyFailedStep()}>
    <StepFlow
      label={m.storyFinalization()}
      current="render"
      labels={stepLabels}
      headingLevel={3}
      steps={[
        { id: "check", label: m.storyCheckTheDraft(), status: "done" },
        { id: "render", label: m.storyRenderPreviews(), status: "error" },
        { id: "publish", label: m.storyPublish(), status: "pending" },
      ]}
    >
      <Notice tone="danger">{m.storySchematicNotRendered()}</Notice>
    </StepFlow>
  </Variant>
</Story>

<Story
  name="MediaUploader"
  source="patterns/MediaUploader"
  description={m.storyMediauploaderDescription()}
>
  <MediaUploader
    items={media}
    label={m.storyImagesAndVideos()}
    hint={m.storyShowTheDoorClosedAndOpen()}
    limitsLabel={m.storyUpTo10Files()}
    accept="image/*,video/*"
    labels={{
      drop: m.storyDropFilesHereOr(),
      browse: m.storyChooseFiles(),
      status: mediaStatus,
      primary: m.storyCover(),
      remove: (name) => m.storyRemoveFile({ name }),
      undo: m.storyUndo(),
      retry: m.storyRetry(),
      setPrimary: (name) => m.storyUseAsCover({ name }),
      summary: ({ ready, failed }) => m.storyFilesSummary({ ready, failed }),
    }}
    onFiles={(files) => {
      media = [
        ...media,
        ...files.map((file) => ({
          id: crypto.randomUUID(),
          name: file.name,
          status: "queued" as const,
        })),
      ];
    }}
    onRetry={(id) => setMedia(id, { status: "uploading", progress: 10, error: undefined })}
    onRemove={(id) => setMedia(id, { status: "removed" })}
    onUndoRemove={(id) => setMedia(id, { status: "ready" })}
    onSetPrimary={(id) => {
      media = media.map((item) => ({ ...item, primary: item.id === id }));
    }}
  />
</Story>

<Story name="CopyField" source="patterns/CopyField">
  <Variant label={m.storyCopyBesideValue()}>
    <CopyField
      value="mc.example.net:25565"
      copyLabels={{
        label: m.storyCopyAddress(),
        copied: m.storyCopied(),
        failed: m.storyCopyFailed(),
      }}
    />
  </Variant>
</Story>

<Story
  name="OneTimeSecret"
  source="patterns/OneTimeSecret"
  description={m.storyOnetimesecretDescription()}
>
  <OneTimeSecret
    value="sqd_inst_7f3a9c2e41b84d0f9a6e5c1b2d3f4a5b"
    label={m.storyInstallationSecret()}
    warning={m.storyCopyThisSecretNow()}
    detail={m.storyPasteIntoConfig()}
    copyLabels={{ label: m.storyCopy(), copied: m.storyCopied(), failed: m.storyCopyFailed() }}
    acknowledgeLabel={m.storyISavedTheSecret()}
    guardUnload={false}
  />
</Story>

<Story
  name="FlashNotice"
  source="patterns/FlashNotice"
  description={m.storyFlashnoticeDescription()}
>
  <FlashNotice message={m.storyProfileSaved()} />
  <FlashNotice tone="info" message={m.storyDraftDiscarded()} />
</Story>
