<script lang="ts">
  import type { OpeningRecord } from "@/generated/types.gen";
  import { durationText } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import MetaList from "@/ui/content/MetaList.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import { openingRecordHref } from "./presentation";
  import RecordHolder from "./RecordHolder.svelte";
  import type { RecordScope } from "./records-route";

  /** Who holds a door record at one opening, and that door's volume and opening time there. */
  type Props = { record: OpeningRecord; title: string; recordScope: RecordScope };
  let { record, title, recordScope }: Props = $props();
  const facts = $derived.by(() => {
    const [holder] = record.holders;
    if (holder === undefined) return [];
    const expanding = holder.scaling?.kind === "expandable" ? holder.scaling : null;
    const { volume, opening_time: time } =
      expanding !== null && "at" in expanding && expanding.at != null ? expanding.at : holder;
    return [
      ...(volume == null ? [] : [m.buildBlocks({ count: volume })]),
      ...(time == null ? [] : [m.buildOpensIn({ time: durationText(time) })]),
    ];
  });
</script>

<ListItem {title} href={openingRecordHref(record, recordScope)}>
  <RecordHolder holders={record.holders} />
  <MetaList size="xs" items={facts} />
</ListItem>
