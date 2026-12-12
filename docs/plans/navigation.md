# Navigation through collections and layout

A page number identifies a group of results. Next and Previous follow reading
order, including every rendered part of that group. Enter the previous group
at its last part. A jump enters at the first part. Independent collections
keep independent controls.

## Authoring

Use `sl.pages.numbered(size=15, adjustable=True, maximum=25)` for the
catalogue. Windows follow source links. Automatic pagination uses the source
contract. Never issue a count query to decorate a button. Explicitly requesting
numbered pages requires random access and complete groups.

The session is a reactive navigator. Commands describe a destination in the
current transaction. The renderer receives controls bound to the displayed
revision. Use the nearest navigator from context for descendants, or retain
the session to address a particular collection. Component controls override
inherited controls. An explicit `sl.nav.auto` restores automatic selection.

Show Previous, an interactive position such as 5 / 100, and Next. The position
opens one form with page and optionally size. Interpret a changed page using
the submitted size. A size change alone preserves the first visible item.
Keep size available on a single page. Make footers optional.

## Resolution and delivery

1. Resolve the requested item against the current ordered collection. Use a
   source locator for unloaded keys. Never scan a remote collection.
2. Load the logical page, retaining the item key until the row exists.
3. Resolve that row with the same element references and layout anchors as
   event reveals. Pick the part containing it. Recovery may follow a surviving
   neighbor, but an explicit reveal must never silently select another item.
4. Commit the layout cursor on delivery. A rejected candidate must leave the
   request retryable. A newer action on the same region supersedes older work.

Exercise rollback, missing keys, repeated reveal, failed delivery, cursor-only
sources, resizing, and both directions across a split at a source boundary.
