<script lang="ts">
  import { creatorHref } from "@/features/catalogue/links";
  import type { CreatorSuggestionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /** Pages that may also be about the visitor, each asking whether it is them. */
  let { offers }: { offers: CreatorSuggestionDetail[] } = $props();
</script>

{#each offers as offer (offer.id)}
  {@const page = offer.merge}
  {#if page !== null}
    {@const name = page.name ?? m.creatorUnnamed()}
    <Notice title={m.personOfferTitle({ name })}>
      <p>
        {m.personOfferBuilds({ count: page.build_count })}
        <Link href={creatorHref({ name, creator_id: page.id })}>{name}</Link>
      </p>
      {#if offer.source !== ""}<p class="whitespace-pre-line">{offer.source}</p>{/if}
      {#snippet actions()}
        <form method="post">
          <input type="hidden" name="intent" value="merge-answer" />
          <input type="hidden" name="suggestion" value={offer.id} />
          <Layout pattern="cluster">
            <Button type="submit" size="sm" variant="primary" name="same_person" value="true"
              >{m.personOfferYes()}</Button
            >
            <Button type="submit" size="sm" name="same_person" value="false"
              >{m.personOfferNo()}</Button
            >
          </Layout>
        </form>
      {/snippet}
    </Notice>
  {/if}
{/each}
