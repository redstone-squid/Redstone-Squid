<script lang="ts">
  import * as m from "@/locales/messages-polls.gen";
  import PollList from "@/features/polls/PollList.svelte";
  import PollPage from "@/features/polls/PollPage.svelte";
  import { signInRoute } from "@/navigation/site";
  import { pollScenarios } from "@/workbench/poll-fixtures";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const polls = pollScenarios();
</script>

<Story name="PollList" source="features/polls/PollList.svelte">
  <PollList polls={Object.values(polls)} label={m.pollsTitle()} />
</Story>

<Story name="PollPage" source="features/polls/PollPage.svelte">
  <Variant label={m.storyPollOpen()}><PollPage poll={polls.open} /></Variant>
  <Variant label={m.storyPollSeveral()}><PollPage poll={polls.several} /></Variant>
  <Variant label={m.storyPollSignedOut()}>
    <PollPage poll={polls.hidden} signInHref={signInRoute.href()} />
  </Variant>
  <Variant label={m.storyPollClosed()}><PollPage poll={polls.closed} /></Variant>
</Story>
