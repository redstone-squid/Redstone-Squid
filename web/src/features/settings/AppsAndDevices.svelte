<script lang="ts">
  import Blocks from "@lucide/svelte/icons/blocks";
  import Server from "@lucide/svelte/icons/server";
  import SquareTerminal from "@lucide/svelte/icons/square-terminal";
  import type { CliDeviceResponse, PlayerGrantResponse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import CopyField from "@/ui/patterns/CopyField.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import ConfirmAction from "./ConfirmAction.svelte";

  /**
   * Everything outside the browser that acts for the visitor: the CLI on each device, and the
   * Paper servers and Fabric mod holding a grant for their Minecraft player. Revoking asks
   * first and ends access at once.
   */
  type Props = {
    devices: CliDeviceResponse[] | null;
    grants: PlayerGrantResponse[] | null;
    confirming?: string;
  };
  let { devices, grants, confirming }: Props = $props();

  const LOGIN_COMMAND = "squid auth login";
  // Revoked devices stay listed after the active ones, as a record of what was cut off.
  const sortedDevices = $derived(
    devices?.toSorted((a, b) => Number(a.revoked_at !== null) - Number(b.revoked_at !== null)),
  );
  const grantName = (grant: PlayerGrantResponse) =>
    grant.origin === "fabric"
      ? m.settingsGrantFabric()
      : (grant.server_label ?? m.settingsGrantPaper());
</script>

{#snippet icon(Glyph: typeof Server)}
  <span class="grid size-10 place-items-center rounded-full bg-surface-muted text-fg-muted">
    <Glyph class="size-5" aria-hidden="true" />
  </span>
{/snippet}

<Layout pattern="stack" gap="xl">
  <Section id="cli" title={m.settingsCliDevices()}>
    {#if devices === null}
      <Notice>{m.settingsCliUnavailable()}</Notice>
    {:else if devices.length === 0}
      <EmptyState icon={SquareTerminal} title={m.settingsCliEmpty()}>
        {#snippet actions()}
          <Layout pattern="stack" gap="xs" align="center">
            <span class="text-sm text-fg-muted">{m.settingsCliEmptyHint()}</span>
            <CopyField
              value={LOGIN_COMMAND}
              copyLabels={{
                label: m.settingsCopy(),
                copied: m.settingsCopied(),
                failed: m.settingsCopyFailed(),
              }}
            />
          </Layout>
        {/snippet}
      </EmptyState>
    {:else}
      <List label={m.settingsCliDevices()}>
        {#each sortedDevices ?? [] as device (device.id)}
          {@const key = `device:${device.id}`}
          {@const revoke = {
            section: "apps",
            key,
            intent: "revoke-device",
            fields: { id: device.id },
            title: m.settingsRevokeTitle({ name: device.label }),
            consequences: [m.settingsRevokeDeviceConsequence()],
            confirmLabel: m.settingsRevoke(),
            trigger: {
              label: m.settingsRevoke(),
              name: m.settingsRevokeNamed({ name: device.label }),
              size: "xs" as const,
            },
          }}
          <ListItem title={device.label}>
            {#snippet leading()}{@render icon(SquareTerminal)}{/snippet}
            {#snippet meta()}
              {#if device.revoked_at !== null}
                <Badge>{m.settingsRevoked()}</Badge>
                <span>{m.settingsRevokedOn({ date: device.revoked_at })}</span>
              {:else}
                <span>{m.settingsAddedOn({ date: device.created_at })}</span>
                <span>{m.settingsLastUsed({ date: device.last_used_at })}</span>
              {/if}
            {/snippet}
            <p id={key} class="font-mono text-xs break-all text-fg-muted">
              {device.public_key_fingerprint}
            </p>
            {#if confirming === key}<ConfirmAction {...revoke} confirming />{/if}
            {#snippet trailing()}
              {#if device.revoked_at === null && confirming !== key}<ConfirmAction
                  {...revoke}
                />{/if}
            {/snippet}
          </ListItem>
        {/each}
      </List>
    {/if}
  </Section>

  <Section id="minecraft" title={m.settingsGrants()} description={m.settingsGrantsDescription()}>
    {#if grants === null}
      <Notice>{m.settingsGrantsUnavailable()}</Notice>
    {:else if grants.length === 0}
      <EmptyState
        icon={Blocks}
        title={m.settingsGrantsEmpty()}
        description={m.settingsGrantsEmptyHint()}
      />
    {:else}
      <List label={m.settingsGrants()}>
        {#each grants as grant (grant.id)}
          {@const key = `grant:${grant.id}`}
          {@const name = grantName(grant)}
          {@const revoke = {
            section: "apps",
            key,
            intent: "revoke-grant",
            fields: { id: grant.id },
            title: m.settingsRevokeTitle({ name }),
            consequences: [m.settingsRevokeGrantConsequence()],
            confirmLabel: m.settingsRevoke(),
            trigger: {
              label: m.settingsRevoke(),
              name: m.settingsRevokeNamed({ name }),
              size: "xs" as const,
            },
          }}
          <ListItem title={name}>
            {#snippet leading()}{@render icon(
                grant.origin === "fabric" ? Blocks : Server,
              )}{/snippet}
            {#snippet meta()}
              <span
                >{grant.origin === "fabric"
                  ? m.settingsGrantFabricKind()
                  : m.settingsGrantPaperKind()}</span
              >
              <span>{m.settingsExpires({ date: grant.expires_at })}</span>
            {/snippet}
            {#if confirming === key}<div id={key}>
                <ConfirmAction {...revoke} confirming />
              </div>{/if}
            {#snippet trailing()}
              {#if confirming !== key}<ConfirmAction {...revoke} />{/if}
            {/snippet}
          </ListItem>
        {/each}
      </List>
    {/if}
  </Section>
</Layout>
