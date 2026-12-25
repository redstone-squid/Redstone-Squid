<script lang="ts">
  import Monitor from "@lucide/svelte/icons/monitor";
  import Moon from "@lucide/svelte/icons/moon";
  import Sun from "@lucide/svelte/icons/sun";
  import { appearanceRoute } from "@/navigation/site";
  import type { BaselinePreferences } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /**
   * The title convention, saved on the account, and the display settings kept in this browser.
   * Theme and contrast post to `/appearance` like the footer's switch, whose script applies
   * them in place; the language is a link to this page in that language.
   */
  type Props = {
    baselines: BaselinePreferences;
    theme: "light" | "dark" | undefined;
    contrast: "more" | "standard" | undefined;
    shortcuts: boolean;
    languages: { label: string; href: string; lang: string; current: boolean }[];
    /** This page's address, to come back to after saving the theme. */
    back: string;
  };
  let { baselines, theme, contrast, shortcuts, languages, back }: Props = $props();

  const catalogueDefault = $derived.by(() => {
    const names = baselines.options
      .filter((option) => baselines.default.includes(option.id))
      .map((option) => option.name)
      .join(", ");
    return names === "" ? m.baselineNone() : names;
  });
  const choices = $derived([
    {
      value: "default",
      label: m.baselineDefault(),
      description: m.settingsBaselineDefaultDescription({ name: catalogueDefault }),
    },
    { value: "0", label: m.baselineNone(), description: m.settingsBaselineNoneDescription() },
  ]);
</script>

<Layout pattern="stack" gap="xl">
  <Section id="titles" title={m.titleBaseline()} description={m.baselineDescription()} surface>
    <form method="post">
      <input type="hidden" name="intent" value="baseline" />
      <Layout pattern="stack" gap="md">
        <ChoiceGroup
          name="baseline"
          label={m.titleBaseline()}
          labelVisibility="hidden"
          options={choices}
          value={baselines.selection === null
            ? "default"
            : baselines.selection.length === 0
              ? "0"
              : undefined}
          search={{ label: m.settingsBaselineSearch(), empty: m.settingsBaselineSearchEmpty() }}
        />
        <FormActions>
          {#snippet primary()}
            <Button type="submit" variant="primary">{m.settingsSave()}</Button>
          {/snippet}
        </FormActions>
      </Layout>
    </form>
  </Section>
  <Section
    id="device"
    title={m.settingsDevice()}
    description={m.settingsDeviceDescription()}
    surface
  >
    <form method="post" action={appearanceRoute.href()} data-appearance-switch>
      <input type="hidden" name="return" value={back} />
      <Layout pattern="stack" gap="md">
        <Layout pattern="split">
          <Text as="span" weight="semibold" size="sm">{m.footerTheme()}</Text>
          <SegmentedControl
            mode="submit"
            label={m.footerTheme()}
            name="theme"
            value={theme ?? "system"}
            items={[
              { value: "system", icon: Monitor, label: m.footerSystem() },
              { value: "light", icon: Sun, label: m.footerThemeLight() },
              { value: "dark", icon: Moon, label: m.footerThemeDark() },
            ]}
          />
        </Layout>
        <Layout pattern="split">
          <Text as="span" weight="semibold" size="sm">{m.footerContrast()}</Text>
          <SegmentedControl
            mode="submit"
            label={m.footerContrast()}
            name="contrast"
            value={contrast ?? "system"}
            items={[
              { value: "system", icon: Monitor, label: m.footerSystem() },
              { value: "more", label: m.footerContrastMore() },
              { value: "standard", label: m.footerContrastStandard() },
            ]}
          />
        </Layout>
        <Layout pattern="split">
          <Text as="span" weight="semibold" size="sm">{m.shortcutsSingleKeys()}</Text>
          <SegmentedControl
            mode="submit"
            label={m.shortcutsSingleKeys()}
            name="shortcuts"
            value={shortcuts ? "on" : "off"}
            items={[
              { value: "on", label: m.shortcutsOn() },
              { value: "off", label: m.shortcutsOff() },
            ]}
          />
        </Layout>
        <Layout pattern="split">
          <Text as="span" weight="semibold" size="sm">{m.navLanguage()}</Text>
          <SegmentedControl label={m.navLanguage()} items={languages} />
        </Layout>
      </Layout>
    </form>
  </Section>
</Layout>
