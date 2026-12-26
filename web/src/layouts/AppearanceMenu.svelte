<script lang="ts">
  import Monitor from "@lucide/svelte/icons/monitor";
  import Moon from "@lucide/svelte/icons/moon";
  import Sun from "@lucide/svelte/icons/sun";
  import SunMoon from "@lucide/svelte/icons/sun-moon";
  import * as m from "@/locales/messages.gen";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Popover from "@/ui/overlays/Popover.svelte";
  import type { Contrast, Theme } from "@/ui/themes";

  /**
   * The theme and contrast choices, behind one small button. Each option is a submit button, so
   * without JavaScript the form posts to `action`, which saves the cookie and redirects to
   * `returnTo`. With `appearance-switch.ts` on the page, it switches in place and the post only
   * saves the choice.
   */
  type Props = {
    action: string;
    returnTo: string;
    theme?: Theme;
    contrast?: Contrast;
  };
  let { action, returnTo, theme, contrast }: Props = $props();
  const groups = $derived([
    {
      name: "theme",
      label: m.footerTheme(),
      current: theme ?? "system",
      options: [
        { value: "system", icon: Monitor, label: m.footerSystem() },
        { value: "light", icon: Sun, label: m.footerThemeLight() },
        { value: "dark", icon: Moon, label: m.footerThemeDark() },
      ],
    },
    {
      name: "contrast",
      label: m.footerContrast(),
      current: contrast ?? "system",
      options: [
        { value: "system", icon: Monitor, label: m.footerSystem() },
        { value: "more", label: m.footerContrastMore() },
        { value: "standard", label: m.footerContrastStandard() },
      ],
    },
  ]);
</script>

<Popover panel="fit" trigger={{ label: m.footerAppearance(), icon: SunMoon, variant: "text" }}>
  <form method="post" {action} class="grid gap-3 p-2" data-appearance-switch>
    <input type="hidden" name="return" value={returnTo} />
    {#each groups as { name, label, current, options } (name)}
      <div class="grid gap-1">
        <span class="text-sm font-semibold" aria-hidden="true">{label}</span>
        <SegmentedControl mode="submit" {label} {name} value={current} items={options} />
      </div>
    {/each}
  </form>
</Popover>
