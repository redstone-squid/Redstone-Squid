<script lang="ts">
  import BadgeCheck from "@lucide/svelte/icons/badge-check";
  import type { PublicHandle } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { handleName, platformLabel } from "@/locales/people";

  /** Where else to find someone. Accounts they signed in with are marked as confirmed. */
  let { handles }: { handles: PublicHandle[] } = $props();
</script>

<Layout as="ul" pattern="stack" gap="2xs">
  {#each handles as handle (`${handle.platform}:${handle.value}:${handle.label ?? ""}`)}
    <li>
      <Text size="sm" class="wrap-break-word"
        ><span class="text-fg-muted">{platformLabel(handle.platform)}</span>
        {#if handle.url != null}<Link
            href={handle.url}
            variant="standalone"
            rel="nofollow ugc noreferrer"
            externalLabel={m.catalogueExternal()}>{handleName(handle)}</Link
          >{:else}{handleName(handle)}{/if}{#if handle.verified}&nbsp;<BadgeCheck
            class="inline size-4 text-success"
            role="img"
            aria-label={m.personVerified()}
          />{/if}</Text
      >
    </li>
  {/each}
</Layout>
