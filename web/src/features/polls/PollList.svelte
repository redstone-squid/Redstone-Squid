<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { pollRoute } from "@/navigation/polls";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import { pollStatus, type Poll } from "./presentation";

  /** Polls, one row each: the question, when voting ends, and whether the visitor has voted. */
  type Props = { polls: Poll[]; label: string };
  let { polls, label }: Props = $props();
</script>

<List {label}>
  {#each polls as poll (poll.id)}
    {#snippet voted()}<Badge tone="success">{m.pollVoted()}</Badge>{/snippet}
    <ListItem
      title={poll.poll.question}
      href={pollRoute({ id: poll.id }).href()}
      trailing={poll.own_selection ? voted : undefined}
    >
      {#snippet meta()}
        {[
          pollStatus(poll),
          ...(poll.tallies
            ? [
                (poll.poll.multiple_choice ? m.pollPeople : m.pollVotes)({
                  count: poll.tallies.ballots,
                }),
              ]
            : []),
        ].join(" · ")}
      {/snippet}
    </ListItem>
  {/each}
</List>
