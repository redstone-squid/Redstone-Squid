<script lang="ts">
  import Link2 from "@lucide/svelte/icons/link-2";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import Unlink from "@lucide/svelte/icons/unlink";
  import { settingRoute } from "@/navigation/accounts";
  import { privacyRoute } from "@/navigation/site";
  import type { IdentityDetail, MergePreviewDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import BulletList from "@/ui/content/BulletList.svelte";
  import DiscordLogo from "@/ui/content/DiscordLogo.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import Card from "@/ui/data/Card.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import ConfirmAction from "./ConfirmAction.svelte";
  import { identityName, mergeSummary, providerIcon, providerLabel } from "./presentation";
  import SettingSwitch from "./SettingSwitch.svelte";

  /** A `/link` code the API is holding for this account, with the notice to agree to. */
  export type JavaLinkPreview = {
    code: string;
    token: string;
    ign: string;
    uuid: string;
    expiresAt: string;
    noticeVersion: string;
    noticeTitle: string;
  };
  /** An account a link found, offered to be merged into this one. */
  export type MergeOffer = {
    id: string;
    preview: MergePreviewDetail;
    /** Whether this browser signed in recently enough to merge. */
    recent: boolean;
    reauthHref: string;
    error: string | null;
    /** Why the typed confirmation was refused. */
    typo: string | null;
  };

  /**
   * The accounts that are this account: each identity with its profile switch, name refresh
   * for Java players, and unlink. Then Discord's build indexing, linking another Discord account
   * or a Java player by its in-game `/link` code, and the merge a link can offer.
   */
  type Props = {
    identities: IdentityDetail[];
    indexing: boolean;
    /** The unlink waiting for confirmation without JavaScript, as `unlink:<id>`. */
    confirming?: string;
    java: { code: string; error: string | null; preview: JavaLinkPreview | null };
    mergeOffer: MergeOffer | null;
  };
  let { identities, indexing, confirming, java, mergeOffer }: Props = $props();

  const ORDER = { discord: 0, java: 1, bedrock: 2 };
  const sorted = $derived(identities.toSorted((a, b) => ORDER[a.provider] - ORDER[b.provider]));
  const back = $derived(settingRoute({ section: "connections" }).href());
</script>

<Layout pattern="stack" gap="xl">
  {#if mergeOffer !== null}
    {@const { preview } = mergeOffer}
    <Section id="merge" title={m.settingsMergeOfferTitle()} surface>
      <Layout pattern="stack" gap="md">
        <p class="text-sm">{m.settingsMergeOfferDescription()}</p>
        <BulletList items={mergeSummary(preview)} />
        {#if mergeOffer.error !== null}<Notice tone="danger" role="alert">{mergeOffer.error}</Notice
          >{/if}
        {#if mergeOffer.recent}
          <form method="post">
            <input type="hidden" name="intent" value="merge-offer" />
            <input type="hidden" name="account" value={mergeOffer.id} />
            <Layout pattern="stack" gap="md">
              <TextField
                name="confirm_text"
                label={m.settingsTypeToConfirm({ word: m.settingsMergeWord() })}
                error={mergeOffer.typo ?? undefined}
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
          <Notice tone="warning" title={m.settingsReauthTitle()}>
            {m.settingsReauthDescription()}
            {#snippet actions()}
              <Button href={mergeOffer.reauthHref} size="sm" variant="primary">
                {m.settingsReauth()}
              </Button>
            {/snippet}
          </Notice>
        {/if}
      </Layout>
    </Section>
  {/if}

  <Section
    id="accounts"
    title={m.settingsLinkedAccounts()}
    description={m.settingsLinkedAccountsDescription()}
  >
    {#snippet actions()}
      <form method="post">
        <input type="hidden" name="intent" value="link-discord" />
        <Button type="submit" size="sm" icon={DiscordLogo}>{m.settingsLinkDiscord()}</Button>
      </form>
    {/snippet}
    <List label={m.settingsLinkedAccounts()}>
      {#each sorted as identity (identity.id)}
        {@const key = `unlink:${identity.id}`}
        {@const Icon = providerIcon(identity.provider)}
        {@const name = identityName(identity)}
        {@const unlink = {
          section: "connections",
          key,
          intent: "unlink",
          fields: { id: String(identity.id) },
          title: m.settingsUnlinkTitle({ name }),
          description: m.settingsUnlinkDescription({ provider: providerLabel(identity.provider) }),
          confirmLabel: m.settingsUnlink(),
          trigger: {
            label: m.settingsUnlink(),
            name: m.settingsUnlinkNamed({ name }),
            size: "xs" as const,
            icon: Unlink,
          },
        }}
        <ListItem title={name}>
          {#snippet leading()}
            <span
              class="grid size-10 place-items-center rounded-full bg-surface-muted text-fg-muted"
            >
              <Icon class="size-5" aria-hidden="true" />
            </span>
          {/snippet}
          {#snippet meta()}
            <span>{providerLabel(identity.provider)}</span>
            {#if identity.verified_at !== null}<span
                >{m.settingsLinkedOn({ date: identity.verified_at })}</span
              >{/if}
            {#if !identity.can_unlink}<span>{m.settingsOnlySignIn()}</span>{/if}
          {/snippet}
          <Layout id={key} pattern="stack" gap="sm">
            <SettingSwitch
              intent="visibility"
              fields={{ id: String(identity.id) }}
              label={m.settingsShowOnProfile()}
              checked={identity.is_public}
            />
            {#if identity.provider === "java" || (identity.can_unlink && confirming !== key)}
              <Layout pattern="cluster" gap="xs">
                {#if identity.provider === "java"}
                  <form method="post">
                    <input type="hidden" name="intent" value="refresh" />
                    <Button type="submit" size="xs" icon={RefreshCw}>
                      {m.settingsRefreshName()}
                    </Button>
                  </form>
                {/if}
                {#if identity.can_unlink && confirming !== key}<ConfirmAction {...unlink} />{/if}
              </Layout>
            {/if}
            {#if confirming === key}<ConfirmAction {...unlink} confirming />{/if}
          </Layout>
        </ListItem>
      {/each}
    </List>
  </Section>

  {#if identities.some((identity) => identity.provider === "discord")}
    <Section id="discord" title={m.settingsDiscord()} surface>
      <SettingSwitch
        intent="indexing"
        label={m.indexingTitle()}
        hint={m.indexingDescription()}
        checked={indexing}
      />
    </Section>
  {/if}

  <Section
    id="java"
    title={m.settingsLinkJava()}
    description={m.settingsLinkJavaDescription()}
    surface
  >
    {#if java.preview === null}
      <form method="post">
        <input type="hidden" name="intent" value="java-preview" />
        <Layout pattern="stack" gap="md">
          <BulletList
            ordered
            items={[
              m.settingsLinkJavaStepJoin(),
              m.settingsLinkJavaStepCommand(),
              m.settingsLinkJavaStepCode(),
            ]}
          />
          <TextField
            name="code"
            label={m.settingsLinkJavaCode()}
            value={java.code}
            error={java.error ?? undefined}
            maxlength={32}
            autocomplete="one-time-code"
            spellcheck="false"
            width="sm"
            required
          />
          <FormActions>
            {#snippet primary()}
              <Button type="submit" variant="primary" icon={Link2}>{m.settingsContinue()}</Button>
            {/snippet}
          </FormActions>
        </Layout>
      </form>
    {:else}
      {@const preview = java.preview}
      <form method="post">
        <input type="hidden" name="intent" value="java-link" />
        <input type="hidden" name="code" value={preview.code} />
        <input type="hidden" name="token" value={preview.token} />
        <input type="hidden" name="notice" value={preview.noticeVersion} />
        <Layout pattern="stack" gap="md">
          {#if java.error !== null}<Notice tone="danger" role="alert">{java.error}</Notice>{/if}
          <Card padding="sm" tone="muted">
            <Layout pattern="cluster" gap="md" wrap={false}>
              <Avatar src={`https://mc-heads.net/avatar/${preview.uuid}`} name={preview.ign} />
              <Layout pattern="stack" gap="none">
                <Text weight="semibold">{preview.ign}</Text>
                <Text size="xs" tone="muted" class="break-all">{preview.uuid}</Text>
              </Layout>
            </Layout>
          </Card>
          <p class="text-sm text-fg-muted">{m.settingsLinkJavaHeld({ date: preview.expiresAt })}</p>
          <p class="text-sm">
            <Link href={privacyRoute.href()}>{preview.noticeTitle}</Link>
          </p>
          <CheckField name="consent" required label={m.settingsLinkJavaConsent()} />
          <FormActions>
            {#snippet primary()}
              <Button type="submit" variant="primary"
                >{m.settingsLinkJavaConfirm({ name: preview.ign })}</Button
              >
            {/snippet}
            {#snippet secondary()}
              <Button
                href={settingRoute({ section: "connections" }).href({ fragment: "java" })}
                variant="quiet"
              >
                {m.settingsCancel()}
              </Button>
            {/snippet}
          </FormActions>
        </Layout>
      </form>
    {/if}
  </Section>
</Layout>
