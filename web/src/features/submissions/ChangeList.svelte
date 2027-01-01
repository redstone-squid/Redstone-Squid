<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import ChangeList from "@/ui/data/ChangeList.svelte";
  import type { changeRows } from "./status";

  /** A submission's changed facts, one per line. */
  type Props = { rows: ReturnType<typeof changeRows> };
  let { rows }: Props = $props();
</script>

<ChangeList
  {rows}
  labels={{ changed: m.submissionDiffChanged(), removed: m.submissionDiffRemoved() }}
/>
