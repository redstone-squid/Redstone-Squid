<script lang="ts">
  import Download from "@lucide/svelte/icons/download";
  import { settingRoute } from "@/navigation/accounts";
  import { mySubmissionsRoute } from "@/navigation/builds";
  import type { MergeCodeDetail, MergePreviewDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import CopyButton from "@/ui/actions/CopyButton.svelte";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Code from "@/ui/content/Code.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import OneTimeSecret from "@/ui/patterns/OneTimeSecret.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { mergeSummary } from "./presentation";

  /** What a merge form showed after its POST: a new code, or what a code would move. */
  export type MergeShown =
    | { kind: "code"; code: MergeCodeDetail }
    | { kind: "preview"; code: string; preview: MergePreviewDetail };

  /**
   * The account itself: its ID and age, a copy of its data, merging two accounts with a code,
   * and deletion. Merging and deleting need a sign-in from the last few minutes; until then
   * they offer "Sign in again", which returns here.
   */
  type Props = {
    id: string;
    createdAt: string | null;
    /** Links that download the account's data as JSON and as zipped CSV. */
    exports: { json: string; csv: string };
    merge: MergeShown | null;
    recent: boolean;
    reauthHref: string;
    /** A failed form, with its intent, so the message shows beside it. */
    /** `typo` says why the typed confirmation was refused; it shows on that field instead. */
    failure: { intent: string; message: string; code: string | null; typo: string | null } | null;
  };
  let { id, createdAt, exports, merge, recent, reauthHref, failure }: Props = $props();

  const back = $derived(settingRoute({ section: "account" }).href({ fragment: "merge" }));
  const failedOn = (...intents: string[]) =>
    failure !== null && failure.typo === null && intents.includes(failure.intent)
      ? failure.message
      : null;
  const typoOn = (intent: string) =>
    failure?.intent === intent ? (failure.typo ?? undefined) : undefined;
  const copyLabels = $derived({
    label: m.settingsCopy(),
    copied: m.settingsCopied(),
    failed: m.settingsCopyFailed(),
  });
</script>

{#snippet reauth()}
  <Notice tone="warning" title={m.settingsReauthTitle()}>
    {m.settingsReauthDescription()}
    {#snippet actions()}
      <Button href={reauthHref} size="sm" variant="primary">{m.settingsReauth()}</Button>
    {/snippet}
  </Notice>
{/snippet}

<Layout pattern="stack" gap="xl">
  <Section id="details" title={m.settingsAccountDetails()} surface>
    <Layout pattern="stack" gap="md">
      <Layout pattern="stack" gap="xs">
        <p class="text-sm text-fg-muted">{m.settingsAccountId()}</p>
        <Layout pattern="cluster" gap="xs">
          <Code>{id}</Code>
          <CopyButton
            value={id}
            label={copyLabels.label}
            copiedLabel={copyLabels.copied}
            failedLabel={copyLabels.failed}
            variant="quiet"
            iconOnly
          />
        </Layout>
      </Layout>
      {#if createdAt !== null}
        <DescriptionList
          items={[
            {
              term: m.settingsAccountCreated(),
              value: { datetime: createdAt, label: m.catalogueDate({ date: createdAt }) },
            },
          ]}
        />
      {/if}
    </Layout>
  </Section>

  <Section
    id="export"
    title={m.settingsExport()}
    description={m.settingsExportDescription()}
    surface
  >
    <Layout pattern="cluster">
      <Button href={exports.json} icon={Download} download>{m.settingsExportJson()}</Button>
      <Button href={exports.csv} icon={Download} download>{m.settingsExportCsv()}</Button>
    </Layout>
  </Section>

  <Section id="merge" title={m.settingsMerge()} description={m.settingsMergeDescription()} surface>
    {#if merge?.kind === "code"}
      <OneTimeSecret
        value={merge.code.code}
        label={m.settingsMergeCode()}
        warning={m.settingsMergeCodeWarning()}
        detail={m.settingsMergeCodeExpires({ date: merge.code.expires_at })}
        {copyLabels}
        acknowledgeLabel={m.settingsServerKeyDone()}
        acknowledgeHref={back}
      />
    {:else if merge?.kind === "preview"}
      {@const { preview } = merge}
      <Layout pattern="stack" gap="md">
        <Heading level={3}>{m.settingsMergePreviewTitle()}</Heading>
        <BulletList items={mergeSummary(preview)} />
        {#if failedOn("merge")}<Notice tone="danger" role="alert">{failedOn("merge")}</Notice>{/if}
        {#if recent}
          <form method="post">
            <input type="hidden" name="intent" value="merge" />
            <input type="hidden" name="code" value={merge.code} />
            <Layout pattern="stack" gap="md">
              <TextField
                name="confirm_text"
                label={m.settingsTypeToConfirm({ word: m.settingsMergeWord() })}
                error={typoOn("merge")}
                autocomplete="off"
                spellcheck="false"
                width="sm"
                required
              />
              <FormActions>
                {#snippet primary()}
                  <Button type="submit" variant="danger">{m.settingsMergeConfirm()}</Button>
                {/snippet}
                {#snippet secondary()}
                  <Button href={back} variant="quiet">{m.settingsCancel()}</Button>
                {/snippet}
              </FormActions>
            </Layout>
          </form>
        {:else}
          {@render reauth()}
        {/if}
      </Layout>
    {:else}
      <Layout pattern="grid" min="card" gap="xl">
        <form method="post">
          <input type="hidden" name="intent" value="merge-preview" />
          <Layout pattern="stack" gap="md">
            <Heading level={3}>{m.settingsMergeIn()}</Heading>
            <p class="text-sm text-fg-muted">{m.settingsMergeInDescription()}</p>
            <TextField
              name="code"
              label={m.settingsMergeCode()}
              error={failedOn("merge-preview", "merge") ?? undefined}
              autocomplete="off"
              spellcheck="false"
              width="sm"
              required
            />
            <div><Button type="submit">{m.settingsContinue()}</Button></div>
          </Layout>
        </form>
        <form method="post">
          <input type="hidden" name="intent" value="merge-code" />
          <Layout pattern="stack" gap="md">
            <Heading level={3}>{m.settingsMergeOut()}</Heading>
            <p class="text-sm text-fg-muted">{m.settingsMergeOutDescription()}</p>
            {#if failedOn("merge-code")}<Notice tone="danger" role="alert"
                >{failedOn("merge-code")}</Notice
              >{/if}
            <div><Button type="submit">{m.settingsMergeCreateCode()}</Button></div>
          </Layout>
        </form>
      </Layout>
    {/if}
  </Section>

  <Section id="delete" title={m.settingsDelete()} surface>
    <form method="post">
      <input type="hidden" name="intent" value="delete" />
      <Layout pattern="stack" gap="md">
        <p class="text-sm">{m.settingsDeleteDescription()}</p>
        <BulletList
          items={[m.settingsDeleteErased(), m.settingsDeleteKept(), m.settingsDeleteSignedOut()]}
        />
        <Notice>{m.settingsDeleteExportFirst()}</Notice>
        {#if failedOn("delete")}
          <Notice tone="danger" role="alert">
            {failedOn("delete")}
            {#snippet actions()}
              {#if failure?.code === "ACCOUNT_DELETION_BLOCKED"}
                <Button href={mySubmissionsRoute.href()} size="sm">{m.accountSubmissions()}</Button>
              {/if}
            {/snippet}
          </Notice>
        {/if}
        {#if recent}
          <ChoiceGroup
            name="credits"
            label={m.settingsDeleteCredits()}
            value="keep_name"
            options={[
              {
                value: "keep_name",
                label: m.settingsDeleteKeepNames(),
                description: m.settingsDeleteKeepNamesHint(),
              },
              {
                value: "remove",
                label: m.settingsDeleteRemoveCredits(),
                description: m.settingsDeleteRemoveCreditsHint(),
              },
            ]}
          />
          <TextField
            name="confirm_text"
            label={m.settingsTypeToConfirm({ word: m.settingsDeleteWord() })}
            error={typoOn("delete")}
            autocomplete="off"
            spellcheck="false"
            width="sm"
            required
          />
          <FormActions>
            {#snippet primary()}
              <Button type="submit" variant="danger">{m.settingsDeleteConfirm()}</Button>
            {/snippet}
          </FormActions>
        {:else}
          {@render reauth()}
        {/if}
      </Layout>
    </form>
  </Section>
</Layout>
