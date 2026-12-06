# Submission form redesign

## Problem

The web draft editor renders the form manifest one-to-one: one card per section, one control per
field, in manifest order. For a web door draft at revision 15 that is 46 fields in 9 cards, and
38 of them say "(optional)". The manifest was written for every client, so the web page inherits
the lowest common denominator: one-per-line textareas, sibling booleans, and questions that only
make sense for imports.

What is wrong, roughly by how much it costs a submitter:

- **Two version questions.** A web submitter must answer "Minecraft version" (the version the file
  was exported from) and "Confirm the build works in" (a release or a server). Both are required,
  both are dropdowns of versions, and the second mixes "1.21.4 (latest Java)", "Works on *Server*
  · 1.21.4" and plain releases. The schematic already records its data version, so the first
  question repeats what the upload knows.
- **No previews.** Uploaded images show a file icon and "Image 1". The schematic has no viewer,
  although the catalogue has `SchematicViewer`. The submitter never sees the build card or page
  they are making. The record preview, the most motivating part, sits below "Before you submit".
- **"(optional)" everywhere.** When 38 of 46 fields are optional the marker is noise, and the eight
  that matter don't stand out.
- **Booleans for precision.** Seven "X is approximate" checkboxes each sit beside the number they
  qualify, doubling the timing section to twelve controls.
- **Proposals as textareas.** "Other restrictions", "Other wiring restrictions", "Other animation
  restrictions", "Other component restrictions" and "Other patterns" are separate one-per-line
  textareas. Showcase tags have no way to propose a new tag, although core has tag proposals
  (`squid/api/v1/tag_proposals.py`).
- **Links as textareas.** Image, video and world download links are three one-per-line textareas.
  Nothing checks a URL until submit, nothing shows what a link is, and the submitter has to sort
  links into kinds the URL usually reveals.
- **Import-only questions.** "Reported volume" and "Dimensions are approximate" exist for builds
  imported from posts that state a size. A web submitter with a schematic should not see them, and
  should not type the build size at all.
- **Reading order.** Name, description and the required credits come after timings, patterns and
  tags. "When it was finished" is free text rather than a date.
- **Visual weight.** Every section is a card, including "Minecraft version" with one dropdown. Two
  full-size drop zones repeat. The credits editor for the usual single creator shows "Person 1"
  with reorder arrows.
- **Copy.** The checklist links field labels out of context ("Confirm the build works in"). The
  record notice asks for "Dimensions", which is no field's label. "Build #2 needs: Completion
  date" talks about another build without saying why the submitter should care.

## Should the manifest define sections?

Yes, but only as meaning, not layout. Discord splits sections into modals of at most five
fields, and the Minecraft and CLI clients have no other source of grouping, so the server must
still say which fields belong together. The page layout is each client's choice, made from how
the manifest says fields relate.

## Revision 16 (done)

Answer shapes stay as they were, except links, so clients that ignore the new keys keep working:

- `detail` marks fields most submitters skip (visible and reset times, reported volume); the web
  puts them under "More details".
- `approximate_field` pairs a measurement with its precision flag; the web shows a checkbox
  under the number.
- `proposals_field` pairs restrictions, patterns and showcase tags with a list of new names; the
  web picker offers "Propose *name*". Typed restriction proposals remain for Discord imports.
  Proposed names reach the build unresolved, including `unknown_showcase_tags`.
- `links`, a `link_list` of `{url, kind}`, replaces the three link fields. The web guesses the
  kind from the address; Discord does the same with `MediaLink.guess`.
- Web drafts are not asked for the exported version; the schematic's version prefills "Works
  in", now labelled as such.

The web marks required fields instead of optional ones and shows the record preview beside the
form.

## Still to do

- **Schematic viewer** in the editor. Draft schematics have no download URL, so this needs an
  API change first.
- **Tag proposal queue.** Proposed showcase names stay unresolved on the build; nothing files
  them as pending tags or resolves them once staff approve one.
- **In-game links.** The Minecraft clients reject `link_list` values; they need a parser.
- **Schematic measurements** are offered as a notice to apply. Filling empty fields directly,
  with an undo, would save a step.
- **Completion date** is still free text.
- **Build card preview** beside the records, once the API can render a card for a draft.

## Decisions

- Server compatibility claims stay in the submit form, as secondary options of "Works in".
- A proposed tag does not block submission. The build publishes with the name unresolved, as
  imported builds do.
