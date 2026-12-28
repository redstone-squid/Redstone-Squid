# Squid UI DevTools

**I selected a file. Why did Remove disappear?** Use this question to
check the design of both inspectors. The sketches show the intended
reading order. The [preview walkthrough](../bot-screens.md#build-and-preview-a-screen)
uses a working fixture.

## One selection, two ways in

In Discord, **Inspect UI** on a message opens that message directly.
`/dev ui` opens a list of live messages. In the browser, open a scenario or
use **Open file** for a recording or export. Keep the message, component
or control, and step selected while switching views. Show the path above
the details.

| View | Question it answers | Show first |
| --- | --- | --- |
| Summary | What did the reader receive? | Last delivery, age and any problem |
| State | What changed here? | Changed fields, then dependencies and controls |
| Layout | Why does it look this way? | Selected form, limiting constraint and other choices |
| Activity | What triggered this? | Interaction, handler, updates and delivery in order |
| Performance | Where did the time go? | Time to usable content, message writes and slowest work |

Scope each view to the selection. Let the reader widen Activity to the
whole message or runtime. Keep payloads, identifiers and raw traces in
**Details**. Show a short ID beside duplicate names so the picker and
heading agree.

## Browser

Keep the preview in the middle and the answer to the current question on
the right. The example shows a past step in a local recording.

```text
Files · Seven attachments · English                 [Pick] [Compare] [Replay]
────────────────────────────────────────────────────────────────────────────
Components          Preview · Step 3 of 4           FilesEditorScreen › Remove
                    [Before] [After]                Layout
▾ FilesEditorScreen Files · Page 2 of 2
  ▾ File list       • door-6.png                    Hidden on this page
      Picker        • door-7.png                    The selected file is
    ▾ Actions                                       on page 1.
        Replace     [Choose a file           ▾]
        Remove      [Previous] [2 / 2] [Next]       [Inspect step 2]
────────────────────────────────────────────────────────────────────────────
History    1 Open files    2 Select door-2.png    3 Next    4 Previous
           [Resume here]                                     [Return to live]
```

- **Pick** highlights an element and selects it without running its action.
  Escape exits picking. Selecting a tree row highlights all its visible
  output. A hidden item stays selected with a reason when one is known.
- Start with the author's components and named elements. Expand framework
  details to see the semantic document and Discord output. A collection
  can produce several rows and a picker. Label components and elements
  distinctly. Offer source navigation and a copyable selector when known.
- **Compare** pins a reference frame and aligns it with the same step after
  a reload or scenario change. Mark unmatched steps. Keep the inspector
  focused on the active side. On narrow screens switch between panes and
  between Before and After without losing focus or scroll position.
- **Scenario** groups fixture inputs, locale, text expansion and simulated
  delays or failures. Reset restores the defaults. Save a useful combination
  with its steps so another developer can open it at the same point.

## Discord

Each sketch reads from top to bottom. A menu occupies a row. The overview
shows live work first, omits the inspector itself and puts failures first.
Keep the visible set stable until Refresh. **Runtime** groups sessions,
routes, queues, saved sessions and process-wide diagnostics. With no
messages, replace the picker with “Open a bot screen, then refresh.”

```text
Squid UI · 2 live messages
1 delivery failed

BuildEditScreen · Failed to edit · 8 s ago
FilesEditorScreen · Delivered · 3 s ago
[Inspect a message                         ▾]
[Activity] [Runtime] [Refresh]
```

The context menu skips that list. Put the result above the controls.
In this example, the reader can see why the message looks out of date
before opening a trace.

```text
BuildEditScreen · Live
Edit failed 8 s ago. Readers still see delivery 14.
Last action · Save changes

[Summary                                   ▾]
[Inspect a component                       ▾]
[Refresh] [Export] [Back]
```

Choosing a component narrows the same views. Show direct children on
demand and page them with their picker. Use one Back button, last in the
final row. Restore the previous selection and page. Refresh rereads the
inspector. When permitted, **Redraw message** is a separate action.

```text
FilesEditorScreen / file-detail.remove_file
This control is absent from the current delivery.

[Layout                                    ▾]
[Refresh] [Export] [Back]
```

## Browser history and recovery

Only the local preview records interactive steps. Discord shows the
current delivery and recent operations while the message is live.
An export retains structure, budgets and timing without message content.

| Action | Result |
| --- | --- |
| Inspect a step | Show its captured frame immediately. Run nothing. |
| Replay | Start fresh fixtures and execute the recorded steps. |
| Resume here | Replay through this step and keep the original run for comparison. |
| Return to live | Follow the latest frame without replaying anything. |

Record presses, selections, form submissions, cancellations and child
message navigation by stable key and scope. Never replay a live interaction
ID. Restore the open form after a source reload. Keep unsubmitted edits
separate from recorded submissions. Allow a breakpoint before a step, then
step forward or run the rest.

Stop on a missing, disabled or ambiguous target. Keep the last successful
frame and show the failed step, reason and available controls. Offer
**Edit step**, **Retry** and **Continue manually**. On a crash, preserve the
last delivery and the failed attempt. On closure, mark the capture
**Closed** with its age and disable live operations.

## Readability and trust

- Lead with the outcome, then the evidence, then the next action. Use
  sentence case, short labels and explicit units. Reserve monospace for
  code, keys and exact values. Put long values behind expansion or copy.
- Keep the preview's styling separate from inspector highlights. Use a
  consistent selection accent, visible keyboard focus and text for every
  warning or failure. Support keyboard selection and inspection without hover.
- Distinguish **No changes**, **Not recorded** and **Unavailable**. A render
  can cause zero or several writes. Show the last delivered frame alongside
  a failed attempt. Attribute causes only when the runtime recorded a link.
- Live Discord inspection retains the development and owner checks, operation
  policy and confirmations. Keep sensitive details in private responses.
  Export a bounded, versioned capture with private values withheld by default.
  Imported captures are read-only. Only local fixtures support replay.

## Delivery order

1. Share structured snapshots linking the selected element, component,
   interaction, layout decision and delivery. Keep display text in each client.
2. Add browser history and reload recovery. Reopen a nested draft form,
   cancel it, and verify that replay returns to its parent.
3. Build linked selection in both clients. Replace the old dashboard once
   the live message workflow and authorized operations are covered.
4. Explain layout and reactive changes. Follow the file example across
   pages, then inspect a failed edit and the previous successful delivery.
5. Add configurable fixtures, controlled latency and failures, timing and
   write counts. Finish with portable recordings and side-by-side comparison.

Check the [Discord gallery](../bot-screens.md#build-and-preview-a-screen)
at each step with an empty list, duplicate names, long labels and a full
page. Exercise keyboard navigation and a narrow browser with the same data.
