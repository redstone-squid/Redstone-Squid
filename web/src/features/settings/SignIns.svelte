<script lang="ts">
  import type { ComponentProps } from "svelte";
  import LogOut from "@lucide/svelte/icons/log-out";
  import Monitor from "@lucide/svelte/icons/monitor";
  import Smartphone from "@lucide/svelte/icons/smartphone";
  import { homeRoute, signOutRoute } from "@/navigation/site";
  import type { BrowserSession } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import ConfirmAction from "./ConfirmAction.svelte";

  /**
   * The browsers signed in to the account, this one first. Each other browser can be signed
   * out on its own, or all of them at once after a confirmation; this browser signs out
   * through the usual sign-out.
   */
  type Props = {
    sessions: BrowserSession[];
    total: number;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    confirming?: string;
  };
  let { sessions, total, pagination, confirming }: Props = $props();

  const sorted = $derived(sessions.toSorted((a, b) => Number(b.current) - Number(a.current)));
  const MOBILE = /android|ios|iphone|ipad/i;
  const describe = (session: BrowserSession) =>
    session.browser !== null && session.platform !== null
      ? m.settingsSessionBrowserOn({ browser: session.browser, platform: session.platform })
      : (session.browser ?? session.platform ?? m.settingsSessionUnknown());
  const others = $derived(total - (sessions.some((session) => session.current) ? 1 : 0));
  const signOutOthers = $derived({
    section: "security",
    key: "others",
    intent: "others",
    title: m.settingsSignOutOthersTitle(),
    description: m.settingsSignOutOthersDescription({ count: others }),
    confirmLabel: m.settingsSignOutOthers(),
    tone: "default" as const,
    trigger: { label: m.settingsSignOutOthers(), size: "sm" as const, icon: LogOut },
  });
</script>

<Section id="browsers" title={m.settingsBrowsers()} description={m.settingsBrowsersDescription()}>
  {#snippet actions()}
    {#if others > 0 && confirming !== "others"}<ConfirmAction {...signOutOthers} />{/if}
  {/snippet}
  <Layout pattern="stack" gap="md">
    {#if confirming === "others"}<ConfirmAction {...signOutOthers} confirming />{/if}
    <List label={m.settingsBrowsers()}>
      {#each sorted as session (session.id)}
        {@const Icon = MOBILE.test(session.platform ?? "") ? Smartphone : Monitor}
        <ListItem title={describe(session)}>
          {#snippet leading()}
            <span
              class="grid size-10 place-items-center rounded-full bg-surface-muted text-fg-muted"
            >
              <Icon class="size-5" aria-hidden="true" />
            </span>
          {/snippet}
          {#snippet meta()}
            {#if session.current}<Badge tone="success" dot>{m.settingsSessionCurrent()}</Badge>{/if}
            <span>{m.settingsSessionSignedIn({ date: session.signed_in_at })}</span>
            {#if !session.current}
              <span>{m.settingsSessionLastSeen({ date: session.last_seen_at })}</span>
            {/if}
          {/snippet}
          {#snippet trailing()}
            {#if session.current}
              <form
                method="post"
                action={signOutRoute.href({ query: { return: homeRoute.href() } })}
              >
                <Button type="submit" size="xs">{m.navSignOut()}</Button>
              </form>
            {:else}
              <form method="post">
                <input type="hidden" name="intent" value="sign-out" />
                <input type="hidden" name="id" value={session.id} />
                <Button
                  type="submit"
                  size="xs"
                  aria-label={m.settingsSignOutNamed({ name: describe(session) })}
                >
                  {m.navSignOut()}
                </Button>
              </form>
            {/if}
          {/snippet}
        </ListItem>
      {/each}
    </List>
    <Pagination
      {...pagination}
      labels={{ nav: m.navPagination(), previous: m.commonPrevious(), next: m.commonNext() }}
    />
  </Layout>
</Section>
