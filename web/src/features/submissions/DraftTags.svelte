<script lang="ts">
  import type { DraftAnswers } from "./draft-answers.svelte";
  import type { DraftField } from "./draft-form";
  import TagsField from "./TagsField.svelte";

  /** The draft's community tags, measurements and new tags, three answers in one picker. */
  type Props = { answers: DraftAnswers; field: DraftField; disabled: boolean };
  let { answers, field, disabled }: Props = $props();

  const measurements = $derived(answers.form.field("measurements"));
  const created = $derived(answers.form.field("new_community_tags"));
  const error = $derived(
    [field, ...answers.form.companions(field)]
      .map((item) => answers.unsaved.get(item.id) ?? answers.error(item))
      .find((message) => message !== undefined),
  );
  const answer = (item: DraftField) => ({
    options: answers.available(item),
    value: answers.value(item),
    onedit: (next: unknown[], when: "idle" | "now") => answers.edit(item, next, when),
    onerror: (message: string | null) => answers.reject(item, message),
  });
</script>

<TagsField
  {error}
  {disabled}
  community={answer(field)}
  measurements={measurements && answer(measurements)}
  created={created && answer(created)}
/>
