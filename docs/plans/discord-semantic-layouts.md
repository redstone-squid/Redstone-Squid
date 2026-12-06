# Migrate Discord bot layouts to Squid UI

Use shared nodes for the bot's card frames, text, media, and controls. Teach
composition to retain a cluster's side-by-side layout intent and add shared
support for dividers and compact paged entries. The Discord adapter owns the
component tree and its limits.

## 1. Use the existing nodes

- Switch native panels in category change, expandable size, starboard, and review
  posts to `sl.section`. Pass `accent=None` for panels that currently have no
  accent, and preserve explicit colours. Keep review state and build details in
  the same section so they share the display budget. Remove the review renderer's
  native-panel branch once its callers all use shared sections.
- Switch plain body text to `sl.paragraph` and headings to `sl.heading`. Keep
  existing truncation, importance, and Markdown behavior. Use `sl.note` for the
  starboard score footer and `sl.action_row(sl.link(...))` for the preview jump
  button. Use `sl.media` for preview attachments with the same ten-item input cap
  and source order. Check that the V2 output still fits as a single gallery.
- Use `sl.paragraph` for copied Discord text and keep the existing
  `discord_markup` conversion at the input boundary. Quoting a Discord message
  should preserve its markup and existing mention handling.

## 2. Expose select placeholders

Add a `placeholder: TextLike | None = None` keyword to `sl.choices()` and
normalize it like other factory text inputs. `Choices`, the shared planner, and
the target controls already carry the placeholder.

Migrate the eight native menus in build feedback, contextual search, showcase
tags, category change, build edit, draft files, draft sections, and credit
matching. Move option defaults into `selection`, preserve choice keys and
descriptions, and read `ChoiceEvent.selected` in handlers. Command menus should
still invoke the handler on repeated picks. In the chunked field picker, keep
the merge with selections outside the visible chunk and allow an empty
submission wherever the native menu did. Keep the existing option caps so the
shared single-choice pager introduces no extra controls.

## 3. Preserve a cluster's layout intent

`sl.cluster()` already describes related children that can sit side by side or
wrap. Use it with ordinary text, actions, and figures. Use `.unbreakable()`
where the children must stay on the same page.

```python
sl.cluster(
    sl.paragraph(summary).truncate(),
    sl.action_row(sl.action("Edit", edit, key="edit")),
).unbreakable()

sl.cluster(
    sl.paragraph(quoted_message).truncate(),
    sl.figure(avatar_url),
).unbreakable()
```

Preserve the cluster as a distinct shared realization. Today it uses the
same flow realization as a stack. Keep child order, adaptations, and
occurrences so target planners can fit the cluster and track published
bindings with the same keys as in ordinary flow.

In V2, prefer a section when a cluster fits as one to three text displays
followed by a single-button action row or a captionless figure. Decide during
composition so the planner can account for the actual section, button or
thumbnail, text, and attachments. Reuse section validation and keep the
existing callback or route binding when the button moves out of its row.
If the text shortens to empty, or the children need a presentation the
section cannot represent, use ordinary flow and preserve the children in
order. Targets without adjacent placement can use that same flow. The
heading thumbnail on `sl.section` continues to serve card headings.

Migrate the message preview, catalogue search summary, and submission editor
rows first. Then migrate the direct sections in notifications, inference,
saved drafts, and message intake with `sl.routed_action`. Preserve the route
IDs used by already-published messages.

## 4. Add a divider and finish paged text

- Add `sl.divider()` as a shared thematic break with the default spacing used by
  the bot. Realize it as the existing visible separator in V2, a divider in
  Slack, and a thematic break in HTML. Use spacing in classic Discord where its
  surface can preserve the break. Give the divider the following group's
  placement so it stays with that group if the planner splits the surrounding
  content.
- Let `sl.code` take `TextLike` and optional `importance`. Resolve text through
  the current localization and use its plain content inside the code block.
  Keep the existing line-aware page breaks. Migrate diagnostics with the
  traceback opening on its last page, localized empty text, and a lower
  importance log tail that truncates from the front. Adjust importance values
  against the fitted screen since the two APIs use different scales.
- Use a shared unbulleted text sequence for claims, backed by the existing
  `TextSequenceRealization` and fragment contract. Give it keyed entries and
  blank lines between entries. Retain the current one-display density on
  Discord, with page breaks between entries and continuation for an oversized
  entry. Keep the `claims` pager and its page/count footer. Reuse the existing
  sequence planning code for the native lines factory if both need the same
  fragmentation behavior.

## Verification

Ship each core change with a target test and one migrated screen, then migrate
the other callers in reviewable groups.

- Use the [bot screen guide](../bot-screens.md) and gallery to compare reading
  order, accents, and control rows. Cover the draft editor at its maximum
  control count, a localized select with defaults, a starboard post with a
  reply and ten attachments, review vote state under display pressure, and
  multi-page claims and diagnostics.
- Check component and display-text budgets for a cluster at the root and
  inside a card. Check a shortened quote with an avatar and an action that
  remains bound only on its visible page. Verify a multi-control cluster stays
  in order and a stack with the same children keeps its vertical layout.
  Verify the fallback on a target without adjacent placement.
- Exercise repeated menu picks, clearing a chunked selection, and a routed
  action from a published message after the migration.
- Repeat the factory audit across `squid/bot`, including direct primitive
  imports. The audited screens should author these layouts with shared nodes.
  Discord command registration, rendering, delivery, and the adapter's native
  factory API remain available.
