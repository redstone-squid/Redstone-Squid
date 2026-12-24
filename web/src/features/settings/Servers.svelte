<script lang="ts">
  import KeyRound from "@lucide/svelte/icons/key-round";
  import Plus from "@lucide/svelte/icons/plus";
  import Server from "@lucide/svelte/icons/server";
  import { settingRoute } from "@/navigation/accounts";
  import type { InstallationResponse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Code from "@/ui/content/Code.svelte";
  import CopyField from "@/ui/patterns/CopyField.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import OneTimeSecret from "@/ui/patterns/OneTimeSecret.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import ConfirmAction from "./ConfirmAction.svelte";

  /**
   * The Paper servers running the Squid plugin for the visitor. Adding a server or rotating
   * its key shows the new key once, in the response to that POST. Each active server has a
   * public listing to edit, a key to rotate, and can be revoked.
   */
  type Props = {
    servers: InstallationResponse[] | null;
    issued: { installation: InstallationResponse; secret: string } | null;
    confirming?: string;
    /** A failed form, with what it was about and its fields, so the message shows beside them. */
    failure: { intent: string; id: string; message: string; typed: Record<string, string> } | null;
  };
  let { servers, issued, confirming, failure }: Props = $props();

  // The plugin reads its credentials from these environment variables (minecraft/README.md).
  const ENV_ID = "SQUID_MINECRAFT_INSTALLATION_ID";
  const ENV_SECRET = "SQUID_MINECRAFT_INSTALLATION_SECRET";
  const back = $derived(settingRoute({ section: "servers" }).href({ fragment: "servers" }));
  const copyLabels = $derived({
    label: m.settingsCopy(),
    copied: m.settingsCopied(),
    failed: m.settingsCopyFailed(),
  });
  const sorted = $derived(
    servers?.toSorted((a, b) => Number(a.revoked_at !== null) - Number(b.revoked_at !== null)),
  );
  const failedOn = (intent: string, id = "") =>
    failure !== null && failure.intent === intent && failure.id === id ? failure.message : null;
</script>

<Layout pattern="stack" gap="xl">
  {#if issued !== null}
    <Section id="key" title={m.settingsServerKeyTitle({ name: issued.installation.label })} surface>
      <OneTimeSecret
        value={issued.secret}
        label={m.settingsServerKey()}
        warning={m.settingsServerKeyWarning()}
        {copyLabels}
        acknowledgeLabel={m.settingsServerKeyDone()}
        acknowledgeHref={back}
      />
      <Layout pattern="stack" gap="xs">
        <p class="text-sm font-semibold">{m.settingsServerId()}</p>
        <CopyField value={issued.installation.id} {copyLabels} />
      </Layout>
      <p class="text-sm text-fg-muted">
        {m.settingsServerKeyHowTo()}
        <Code>{ENV_ID}</Code>, <Code>{ENV_SECRET}</Code>
      </p>
    </Section>
  {/if}

  <Section
    id="servers"
    title={m.settingsServersList()}
    description={m.settingsServersDescription()}
  >
    <Layout pattern="stack" gap="md">
      {#if servers === null}
        <Notice>{m.settingsServersUnavailable()}</Notice>
      {:else if servers.length === 0}
        <EmptyState
          icon={Server}
          title={m.settingsServersEmpty()}
          description={m.settingsServersEmptyHint()}
        />
      {:else}
        <List label={m.settingsServersList()}>
          {#each sorted ?? [] as server (server.id)}
            {@const rotateKey = `rotate:${server.id}`}
            {@const revokeKey = `revoke:${server.id}`}
            {@const common = { section: "servers", fields: { id: server.id } }}
            {@const rotate = {
              ...common,
              key: rotateKey,
              intent: "rotate",
              tone: "default" as const,
              title: m.settingsRotateTitle({ name: server.label }),
              consequences: [m.settingsRotateConsequence()],
              confirmLabel: m.settingsRotate(),
              trigger: {
                label: m.settingsRotate(),
                name: m.settingsRotateNamed({ name: server.label }),
                size: "xs" as const,
                icon: KeyRound,
                variant: "quiet" as const,
              },
            }}
            {@const revoke = {
              ...common,
              key: revokeKey,
              intent: "revoke",
              title: m.settingsRevokeTitle({ name: server.label }),
              consequences: [m.settingsRotateConsequence(), m.settingsRevokeServerConsequence()],
              confirmLabel: m.settingsRevoke(),
              trigger: {
                label: m.settingsRevoke(),
                name: m.settingsRevokeNamed({ name: server.label }),
                size: "xs" as const,
              },
            }}
            {@const profile = server.profile}
            {@const typed = failedOn("listing", server.id) === null ? null : failure?.typed}
            {@const active = server.revoked_at === null}
            <ListItem title={server.label}>
              {#snippet leading()}
                <span
                  class="grid size-10 place-items-center rounded-full bg-surface-muted text-fg-muted"
                >
                  <Server class="size-5" aria-hidden="true" />
                </span>
              {/snippet}
              {#snippet meta()}
                {#if !active}
                  <Badge>{m.settingsRevoked()}</Badge>
                {:else if profile.enabled}
                  <Badge tone="success" dot>{m.settingsServerListed()}</Badge>
                {/if}
                <span>{m.settingsAddedOn({ date: server.created_at })}</span>
                {#if server.rotated_at !== null}<span
                    >{m.settingsKeyRotatedOn({ date: server.rotated_at })}</span
                  >{/if}
              {/snippet}
              <Layout id={`server:${server.id}`} pattern="stack" gap="sm">
                {#if confirming === rotateKey}<ConfirmAction {...rotate} confirming />{/if}
                {#if confirming === revokeKey}<ConfirmAction {...revoke} confirming />{/if}
                {#if failedOn("rotate", server.id) ?? failedOn("revoke", server.id)}
                  <Notice tone="danger" role="alert"
                    >{failedOn("rotate", server.id) ?? failedOn("revoke", server.id)}</Notice
                  >
                {/if}
                {#if active}
                  <Disclosure
                    summary={m.settingsServerListing()}
                    open={failedOn("listing", server.id) !== null}
                  >
                    <form method="post">
                      <input type="hidden" name="intent" value="listing" />
                      <input type="hidden" name="id" value={server.id} />
                      <Layout pattern="stack" gap="md">
                        {#if failedOn("listing", server.id)}
                          <Notice tone="danger" role="alert"
                            >{failedOn("listing", server.id)}</Notice
                          >
                        {/if}
                        <CheckField
                          name="enabled"
                          label={m.settingsServerListOnAbout()}
                          hint={m.settingsServerListOnAboutHint()}
                          checked={typed ? "enabled" in typed : profile.enabled}
                        />
                        <TextField
                          name="display_name"
                          label={m.settingsServerDisplayName()}
                          detail={m.settingsOptional()}
                          value={typed?.display_name ?? profile.display_name ?? ""}
                          maxlength={80}
                          width="md"
                        />
                        <TextField
                          name="address"
                          label={m.settingsServerAddress()}
                          detail={m.settingsOptional()}
                          placeholder={m.settingsServerAddressExample()}
                          value={typed?.address ?? profile.address ?? ""}
                          maxlength={255}
                          width="md"
                          spellcheck="false"
                        />
                        <TextareaField
                          name="description"
                          label={m.settingsServerDescription()}
                          detail={m.settingsOptional()}
                          value={typed?.description ?? profile.description ?? ""}
                          maxlength={500}
                          rows={3}
                          counter
                          autosize
                        />
                        <TextField
                          name="website_url"
                          label={m.settingsServerWebsite()}
                          detail={m.settingsOptional()}
                          type="url"
                          inputmode="url"
                          placeholder={m.settingsUrlExample()}
                          value={typed?.website_url ?? profile.website_url ?? ""}
                          maxlength={2048}
                        />
                        <CheckField
                          name="sponsor"
                          label={m.settingsServerSponsor()}
                          hint={m.settingsServerSponsorHint()}
                          checked={typed ? "sponsor" in typed : (profile.sponsor_opt_in ?? false)}
                        />
                        <FormActions>
                          {#snippet primary()}
                            <Button type="submit" variant="primary">{m.settingsSave()}</Button>
                          {/snippet}
                        </FormActions>
                      </Layout>
                    </form>
                  </Disclosure>
                {/if}
              </Layout>
              {#snippet trailing()}
                {#if active && confirming !== rotateKey && confirming !== revokeKey}
                  <ConfirmAction {...rotate} />
                  <ConfirmAction {...revoke} />
                {/if}
              {/snippet}
            </ListItem>
          {/each}
        </List>
      {/if}
    </Layout>
  </Section>

  {#if servers !== null}
    <Section
      id="add"
      title={m.settingsServerAdd()}
      description={m.settingsServerAddDescription()}
      surface
    >
      <form method="post">
        <input type="hidden" name="intent" value="create" />
        <Layout pattern="stack" gap="md">
          <TextField
            name="label"
            label={m.settingsServerLabel()}
            hint={m.settingsServerLabelHint()}
            value={failure?.intent === "create" ? failure.typed.label : undefined}
            error={failedOn("create") ?? undefined}
            maxlength={80}
            width="md"
            required
          />
          <FormActions>
            {#snippet primary()}
              <Button type="submit" variant="primary" icon={Plus}
                >{m.settingsServerAddButton()}</Button
              >
            {/snippet}
          </FormActions>
        </Layout>
      </form>
    </Section>
  {/if}
</Layout>
