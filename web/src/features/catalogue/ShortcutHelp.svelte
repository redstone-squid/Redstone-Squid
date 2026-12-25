<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { appearanceRoute } from "@/navigation/site";
  import Code from "@/ui/content/Code.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { pageActions, type Destination } from "@/ui/lib/hotkeys";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Dialog from "@/ui/overlays/Dialog.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /**
   * The keys that work on this page, and the switch that turns single letters off. The switch
   * reloads the page, which then starts with or without them.
   */
  type Props = { destinations: Destination[]; mac: boolean; enabled: boolean };
  let { destinations, mac, enabled }: Props = $props();
  let open = $state(true);
  // The `?` key opens this from anywhere, so focus goes back there rather than to the footer.
  const trigger = document.activeElement;

  type Shortcut = { keys: string[]; label: string };
  const lists = document.querySelector("[data-list]") !== null;
  const groups = $derived<{ title: string; shortcuts: Shortcut[] }[]>([
    {
      title: m.shortcutsPage(),
      shortcuts: enabled
        ? [
            ...(lists
              ? [
                  { keys: ["j"], label: m.shortcutsNextItem() },
                  { keys: ["k"], label: m.shortcutsPreviousItem() },
                ]
              : []),
            ...pageActions().map(({ key, label }) => ({ keys: [key], label })),
          ]
        : [],
    },
    {
      title: m.shortcutsAnywhere(),
      shortcuts: [
        { keys: [mac ? "⌘" : "Ctrl", "K"], label: m.commandPaletteTitle() },
        ...(enabled
          ? [
              { keys: ["/"], label: m.navSearch() },
              ...destinations.flatMap(({ key, label }) =>
                key === undefined ? [] : [{ keys: ["g", key], label }],
              ),
            ]
          : []),
      ],
    },
  ]);
</script>

<Dialog
  bind:open
  title={m.shortcutsTitle()}
  closeLabel={m.shortcutsClose()}
  returnFocus={() => (trigger instanceof HTMLElement ? trigger : null)}
>
  <Layout pattern="stack" gap="lg">
    {#each groups.filter(({ shortcuts }) => shortcuts.length > 0) as group (group.title)}
      <Section title={group.title}>
        <Layout as="ul" pattern="stack" gap="xs">
          {#each group.shortcuts as { keys, label } (keys.join(" "))}
            <Layout as="li" pattern="split" wrap={false}>
              <Text as="span" size="sm">{label}</Text>
              <Layout pattern="cluster" gap="2xs" wrap={false}>
                {#each keys as key, index (index)}<Code variant="key">{key}</Code>{/each}
              </Layout>
            </Layout>
          {/each}
        </Layout>
      </Section>
    {/each}
    <form method="post" action={appearanceRoute.href()}>
      <input type="hidden" name="return" value={location.pathname + location.search} />
      <Layout pattern="split">
        <Text as="span" size="sm" weight="semibold">{m.shortcutsSingleKeys()}</Text>
        <SegmentedControl
          mode="submit"
          label={m.shortcutsSingleKeys()}
          name="shortcuts"
          value={enabled ? "on" : "off"}
          items={[
            { value: "on", label: m.shortcutsOn() },
            { value: "off", label: m.shortcutsOff() },
          ]}
        />
      </Layout>
    </form>
  </Layout>
</Dialog>
