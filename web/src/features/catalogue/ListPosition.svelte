<script lang="ts">
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
   * Links to the items on either side of this one in the listing the visitor opened it from,
   * and back to that listing. The server doesn't know the listing, so the controls stay hidden
   * until `list-position.ts` fills them in.
   */
</script>

<Layout
  as="nav"
  pattern="cluster"
  gap="2xs"
  wrap={false}
  data-list-position
  aria-label={m.listPosition()}
  class="hidden in-data-listed:flex print:hidden"
>
  <Button size="sm" variant="quiet" icon={ArrowLeft} href="/" data-list-back data-hotkey="u"
    >{m.listPositionBack()}</Button
  >
  <IconButton
    size="sm"
    variant="quiet"
    icon={ChevronLeft}
    label={m.listPositionPrevious()}
    href=""
    disabled
    data-list-previous
    data-hotkey="["
  />
  <span
    class="text-sm whitespace-nowrap text-fg-muted tabular-nums"
    data-list-count={m.listPositionCount({ current: "%1", total: "%2" })}
  ></span>
  <IconButton
    size="sm"
    variant="quiet"
    icon={ChevronRight}
    label={m.listPositionNext()}
    href=""
    disabled
    data-list-next
    data-hotkey="]"
  />
</Layout>
