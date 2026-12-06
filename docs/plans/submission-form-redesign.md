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
still say which fields belong together. What the manifest should stop doing is encode one page
layout: the web page chooses its own columns, collapses and order, from facts the manifest gives:

- **`importance`** per field: `essential`, `common` or `detail`. Clients show essentials first,
  common fields normally, and details behind "More". This replaces "(optional)": required fields
  get a mark instead, since they are the minority.
- **Typed values instead of sibling fields.** A measurement is `{value, approximate}`, so the
  approximate flag belongs to its number. Links are one list of `{url, kind}`. Proposals are
  choice values with a `proposed` flag, not separate fields.
- **`source: "schematic"`** on fields the schematic measures, so clients can fill and lock them
  (with an override) rather than ask.

## Proposal

### Page shape (web)

Two columns on wide screens. The left column is the form; the right column is a sticky live
preview: the build card as the catalogue will show it, then the records it would win, then the
checklist and Submit. On narrow screens the preview follows the form.

Form order:

1. **Schematic and media.** One drop zone that takes both. Images show thumbnails, videos their
   poster, the schematic an embedded `SchematicViewer`. Measurements the schematic yields fill
   their fields at once, with an undo, instead of "Use 5 wide" chips.
2. **The build.** Category essentials (door type and opening; extender direction and length),
   then the main timings. Visible and reset times sit behind "More timings". Each measurement has
   an inline "≈ approximate" toggle.
3. **Name and credits.** Name, credits, description, completion date (month picker).
4. **Classification.** Patterns, restrictions and tags as creatable comboboxes: typing a name
   that does not exist offers "Propose *name*", which staff review. A proposed restriction asks
   for its kind (wiring, animation, component) in the same popover.
5. **Links.** One list. Paste a URL; the kind is detected (YouTube and similar are videos, image
   hosts and extensions are images, Planet Minecraft and archives are world downloads) and can be
   changed. Each row shows the host and, where available, a thumbnail.
6. **Publishing.** "Works in": one choice, defaulting to the schematic's version, with known
   servers as secondary options. Then who can download, licence and the attestation.

Sections without a heading card where one field would sit alone. Build size and reported volume
show only when there is no schematic.

### Manifest revision 16

- Add `importance` and `source` to `FormField`.
- Merge `source_version` into `version_compatibility` for every origin; in-game clients prefill
  it from the version they export from.
- Add value kinds `measured_integer` and `measured_ticks` (`{value, approximate}`) and drop the
  `*_approximate` fields.
- Replace `image_urls`, `video_urls` and `world_download_urls` with `links`, value kind
  `link_list`.
- Replace the `*_proposals` fields with proposals inside `restrictions`, `patterns` and
  `showcase_tags` values. On finalization they become unresolved names on the build and entries
  in the existing tag proposal queue.
- `completion` becomes a partial date.

Pinned drafts keep their revision, so all clients must still read 15. Discord, the CLI and the
Minecraft clients need the new value kinds before 16 becomes current, or a capability gate that
keeps them on 15.

## Phases

1. **Web only, no manifest change.** Mark required fields instead of optional ones; live preview
   column with the build card and records; media thumbnails and schematic viewer; collapse
   secondary timings; hide reported volume and size when a schematic exists; card and copy
   fixes. Each is independently shippable.
2. **Manifest 16 in core** with `answers_from_spec`, `normalize_submission` and prefill updated,
   plus the new value kinds in the API schema.
3. **Clients:** web controls for the new kinds, then Discord, CLI and Minecraft.

## Decisions

- Server compatibility claims stay in the submit form, as secondary options of "Works in".
- A proposed tag does not block submission. The build publishes with the name unresolved, as
  imported builds do, and the proposal goes to the tag proposal queue.
