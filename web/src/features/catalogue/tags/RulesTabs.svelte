<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { patternsRoute, restrictionsRoute, rulesRoute, tagsRoute } from "@/navigation/tags";
  import Tabs from "@/ui/navigation/Tabs.svelte";

  /** Tabs between the rules summary and the tag listings it introduces. */
  type Props = { current: "rules" | "patterns" | "restrictions" | "tags" };
  let { current }: Props = $props();

  const pages = $derived([
    ["rules", m.rulesOverview(), rulesRoute],
    ["patterns", m.tagsPatterns(), patternsRoute],
    ["restrictions", m.tagsRestrictions(), restrictionsRoute],
    ["tags", m.tagsCommunity(), tagsRoute],
  ] as const);
</script>

<Tabs
  label={m.navRules()}
  items={pages.map(([id, label, route]) => ({
    label,
    href: route.href(),
    current: id === current,
  }))}
/>
