<script lang="ts">
  import Bell from "@lucide/svelte/icons/bell";
  import BellOff from "@lucide/svelte/icons/bell-off";
  import EyeOff from "@lucide/svelte/icons/eye-off";
  import Pencil from "@lucide/svelte/icons/pencil";
  import type { ComponentProps } from "svelte";
  import type {
    CreatorStats,
    IdentityProvider,
    PublicAccountDetail,
    PublicBuildSummary,
  } from "@/generated/types.gen";
  import { localizePath } from "@/locales/locale";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type Pagination from "@/ui/navigation/Pagination.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import CreatorPage from "./CreatorPage.svelte";
  import { creatorRoute, type CreatorView } from "./creator-route";

  /**
   * An account's profile: who they are, then the shared creator body. A hidden profile
   * exposes nothing but its ID, so it renders only the notice saying so.
   *
   * Follow and moderation are POST forms answered by the page. `signInHref` is for anonymous
   * visitors, whose `viewer` is null. `moderation` carries the profile's ETag for staff who
   * may clear it; with `confirming`, the header asks before clearing. `nameFilter` is the
   * credited name the builds are narrowed to, from "Also credited as".
   */
  type Props = {
    url: URL;
    profile: PublicAccountDetail;
    stats: CreatorStats | null;
    builds: { items: PublicBuildSummary[]; total: number } | null;
    view: CreatorView;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels"> | null;
    signInHref: string;
    moderation: { etag: string; confirming: boolean } | null;
    nameFilter: string | null;
  };
  let { url, profile, stats, builds, view, pagination, signInHref, moderation, nameFilter }: Props =
    $props();

  const nav = $derived(creatorRoute.at(url));
  const name = $derived(profile.display_name ?? profile.aliases?.[0]?.name ?? m.creatorUnnamed());
  const viewer = $derived(profile.viewer ?? null);
  const aliases = $derived((profile.aliases ?? []).filter((alias) => alias.name !== name));
  const links = $derived(profile.links ?? []);
  const identities = $derived(
    (profile.identities ?? []).filter((identity) => identity.display_name != null),
  );
  const hasAbout = $derived(
    (profile.bio ?? "") !== "" || links.length > 0 || identities.length > 0 || aliases.length > 0,
  );
  const meta = $derived([
    ...(profile.pronouns == null ? [] : [profile.pronouns]),
    ...(profile.joined_at == null ? [] : [m.creatorJoined({ date: new Date(profile.joined_at) })]),
  ]);
  const providerLabels = {
    discord: m.creatorIdentityDiscord,
    java: m.creatorIdentityJava,
    bedrock: m.creatorIdentityBedrock,
  } satisfies Record<IdentityProvider, () => string>;
</script>

{#snippet avatar()}
  <Avatar src={profile.avatar_url ?? null} {name} size="lg" />
{/snippet}

{#snippet details()}
  {#if meta.length > 0}<MetaList items={meta} />{/if}
{/snippet}

{#snippet actions()}
  {#if viewer?.is_self === true}
    <Button href={localizePath("/settings/profile")} variant="primary" icon={Pencil}
      >{m.creatorEditProfile()}</Button
    >
  {:else if !profile.hidden}
    {#if viewer === null}
      <Button href={signInHref} variant="primary" icon={Bell}>{m.creatorFollow()}</Button>
    {:else if viewer.subscription_id === null}
      <form method="post">
        <Button type="submit" name="action" value="follow" variant="primary" icon={Bell}
          >{m.creatorFollow()}</Button
        >
      </form>
    {:else}
      <form method="post">
        <input type="hidden" name="subscription" value={viewer.subscription_id} />
        <Button
          type="submit"
          name="action"
          value="unfollow"
          icon={BellOff}
          aria-pressed="true"
          title={m.creatorUnfollow()}>{m.creatorFollowing()}</Button
        >
      </form>
    {/if}
    {#if moderation !== null && !moderation.confirming}
      <Button href={nav.update({ confirm: "clear" })} variant="quiet">{m.creatorClear()}</Button>
    {/if}
  {/if}
{/snippet}

{#snippet confirmClear()}
  {#if moderation?.confirming === true}
    <Notice tone="danger" role="alert" title={m.creatorClearTitle({ name })}>
      {m.creatorClearDescription()}
      {#snippet actions()}
        <form method="post">
          <input type="hidden" name="etag" value={moderation.etag} />
          <Layout pattern="cluster">
            <Button type="submit" name="action" value="clear" variant="danger"
              >{m.creatorClear()}</Button
            >
            <Button href={nav.update({ confirm: null })} variant="quiet"
              >{m.creatorClearCancel()}</Button
            >
          </Layout>
        </form>
      {/snippet}
    </Notice>
  {/if}
{/snippet}

{#snippet about()}
  <Section title={m.creatorAbout()} surface>
    <Layout pattern="stack" gap="md">
      {#if (profile.bio ?? "") !== ""}
        <Text class="wrap-break-word whitespace-pre-line">{profile.bio}</Text>
      {/if}
      {#if links.length > 0}
        <Layout as="ul" pattern="stack" gap="xs">
          {#each links as link (link.url)}
            <li>
              <Link
                href={link.url}
                variant="standalone"
                rel="nofollow ugc noreferrer"
                externalLabel={m.catalogueExternal()}>{link.label}</Link
              >
            </li>
          {/each}
        </Layout>
      {/if}
      {#if identities.length > 0}
        <Layout pattern="stack" gap="xs">
          <Heading level={3} size="sm">{m.creatorIdentities()}</Heading>
          <Layout as="ul" pattern="stack" gap="2xs">
            {#each identities as identity (`${identity.provider}:${identity.subject}`)}
              <li>
                <Text size="sm"
                  ><span class="text-fg-muted">{providerLabels[identity.provider]()}</span>
                  {identity.display_name}</Text
                >
              </li>
            {/each}
          </Layout>
        </Layout>
      {/if}
      {#if aliases.length > 0}
        <Layout pattern="stack" gap="xs">
          <Heading level={3} size="sm">{m.creatorAlsoCredited()}</Heading>
          <Layout as="ul" pattern="cluster" gap="xs">
            {#each aliases as alias (alias.name)}
              <li>
                <Link
                  href={`${nav.update({ name: alias.name, page: null })}#builds`}
                  variant="standalone">{alias.name}</Link
                >
              </li>
            {/each}
          </Layout>
        </Layout>
      {/if}
    </Layout>
  </Section>
{/snippet}

{#if profile.hidden || stats === null || builds === null || pagination === null}
  <Layout pattern="stack" gap="lg">
    <PageHeader title={m.creatorHidden()} {actions} />
    <EmptyState icon={EyeOff} size="page" title={m.creatorHiddenDetail()} />
  </Layout>
{:else}
  <CreatorPage
    {url}
    {name}
    {stats}
    {builds}
    {view}
    {pagination}
    media={avatar}
    meta={meta.length > 0 ? details : undefined}
    {actions}
    notice={moderation?.confirming === true ? confirmClear : undefined}
    about={hasAbout ? about : undefined}
    buildsFilter={nameFilter === null
      ? undefined
      : {
          label: m.creatorNameFilter({ name: nameFilter }),
          removeLabel: m.creatorNameFilterRemove({ name: nameFilter }),
          clearHref: `${nav.update({ name: null, page: null })}#builds`,
        }}
  />
{/if}
