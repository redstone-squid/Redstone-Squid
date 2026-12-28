<script lang="ts">
  import type { ExpandableSummary, PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { supportedSizes } from "./door-sizes";

  /** The sizes an expandable door supports. `DoorSizes` also measures it at one of them. */
  type Props = { build: Pick<PublicBuildSummary, "catalogue_name">; scaling: ExpandableSummary };
  let { build, scaling }: Props = $props();
</script>

<Layout pattern="stack" gap="2xs">
  <Text weight="semibold">{m.doorSizes()}</Text>
  <MetaList items={supportedSizes(scaling, build.catalogue_name.opening)} />
</Layout>
