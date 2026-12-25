<script lang="ts">
  import type { AccountRef } from "@/generated/types.gen";
  import { formatMessageParts } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import { subjectLink } from "./directory";

  /** Who did something, worded by `message`, with their name linked to their access page. */
  type Props = { person: AccountRef; message: (args: { name: string }) => string };
  let { person, message }: Props = $props();
  const parts = $derived(
    formatMessageParts({ name: person.name ?? m.accessPersonUnknown() }, message),
  );
  const link = $derived(subjectLink(person));
</script>

<Text as="span" size="xs" tone="muted"
  >{#each parts as { name, value }, index (index)}{#if name === null}{value}{:else}<a
        href={link.href}
        data-hover-card={link.hoverCard}>{value}</a
      >{/if}{/each}</Text
>
