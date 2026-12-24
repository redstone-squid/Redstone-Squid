"""The private Discord panel for filling in and submitting a build draft.

A submission draft stores answers keyed by the field IDs of a pinned FormManifest. The
draft panel (DraftEditorScreen) shows the build card those answers make and the records it
would take. Under the card are the files, what is still missing, a button for each part of
the form, and Submit.

- A part whose fields all fit a Discord modal (at most five typed fields) opens the modal
  directly. Others open a separate private message (SectionEditorScreen), with paged selects
  for catalogue fields such as patterns, or a button such as Measure volume.
- Files open in their own message too (FilesEditorScreen), with how the schematic is shared.
- A schematic added here fills in the empty answers it measures once it has been analysed
  (SchematicFill).

All of these messages read one DraftWorkspace, so a change made in any of them redraws the
others. The manifest stores a size as three fields, such as capture_width, capture_height,
and capture_depth; the panel shows and edits each triple as one "5 x 7 x 4" value (see
DimensionGroup).

Every save goes through SubmissionDraftService, which checks access and the draft revision
the user was looking at. Pressing Submit asks SubmissionFinalizationService to create the
build. That request can queue the build, wait for files to finish processing, or record
issues for the submitter to fix; the panel shows which of these happened.
"""
