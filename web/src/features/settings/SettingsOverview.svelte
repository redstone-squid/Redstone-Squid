<script lang="ts">
  import Card from "@/ui/data/Card.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { SETTINGS_GROUPS, settingsHref } from "./sections";

  /**
   * Every settings page as a card, in its group. `/settings` has no sidebar, so this is how a
   * phone reaches each page.
   */
</script>

<Layout pattern="stack" gap="xl">
  {#each SETTINGS_GROUPS as group (group.heading)}
    <Section title={group.heading()}>
      <Layout as="ul" pattern="grid">
        {#each group.sections as section (section.id)}
          <Card as="li" title={section.label()} href={settingsHref(section)}>
            <Text tone="muted" size="sm">{section.description()}</Text>
          </Card>
        {/each}
      </Layout>
    </Section>
  {/each}
</Layout>
