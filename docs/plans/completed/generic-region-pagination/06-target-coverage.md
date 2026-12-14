# Target limits and native widgets

The shared planner chooses representations and page breaks. Each
[target package](../target-package-ownership.md) supplies its own rules,
builds the selected scene, and checks the result against its limits.

| Surface | What to account for |
| --- | --- |
| Discord Components V2 | Components, visible text and attachments. A panel cannot contain another native panel. Paginate around a section if its controls need to move with it. |
| Classic Discord | Message text and embed text have separate limits. Loose prose uses message text. A card stays together, including its fields, title, author and footer. Put navigation outside the card. |
| HTML | A document has no global message limit. Authored text budgets still apply. Forms appear inline. |
| Slack messages | Allow for blocks, local text and control limits, and message fallback text. A form trigger opens a modal. |
| Slack Home | Home has its own block limit and no message fallback-text budget. |
| Slack modal | Supply one available top-level form trigger. Its inputs belong to a single submission. There is no region navigation. |

For a character limit on a page, use a target with a shared character
budget. On Slack and classic Discord, use the target’s resource limits.
Slack requires public image URLs and cannot represent disabled buttons or
selects. Keep each interactive control’s identity, label and availability
when changing presentation. Only visible controls get live bindings.

## Alternatives

[`sl.presentations.alternatives`](../../../../packages/squid-ui/src/squid_ui/authoring/presentations.py)
uses `content` as the reference for every choice. The reference itself
may be unsuitable for the target. Each choice must account for its source
items by key, by explicit `corresponds` mappings, or by declaring the
specific changes with `losses`. Structural checks can verify a table’s
row associations. Authors must judge whether rewritten prose is equivalent.

Select a source with `ref` when assembling text from localized fragments.
Shortening must preserve link destinations and keep entity identifiers
whole. A source’s hard budgets still apply inside alternatives. See the
[alternative examples](../../../../packages/squid-ui/tests/composition/test_composition_alternatives.py)
and [rich text pages](../../../../packages/squid-ui/tests/composition/test_composition_rich_pages.py).

## Native extensions

An opaque node declares an `AtomicContract` with costs, shared resources,
capabilities and legal placements. The planner cannot split its payload.
Use `AutomaticComposition` to search custom rules or `FixedComposition` to
check one selection.

On Discord, [`NativeComposition`](../../../../packages/squid-ui-discord/src/squid_ui/ext/discord/planning/native_extensions.py)
also needs the visible text, referenced attachments and an independent
measurement function. A `ComposableExtension` adapter supplies these via
`compose`. Native callbacks stay on the native widget. Use typed control
offers for callbacks dispatched by Squid UI. Other targets need their
own rules or a portable fallback. The [extension tests](../../../../packages/squid-ui/tests/composition/test_composition_native_extensions.py)
show the required declarations.
