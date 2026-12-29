# Discord workflow review

To see the screens exercised by a test, run `just ui-gallery tests/unit/bot` and open **Follow a test in render order**.
A press or selection is a user action. A redraw can also come from a live update or a test fixture.
The gallery shows the delivered control labels and the fields in a modal. Discord's mobile menus,
scroll position, native pickers, and the distance between two separate messages need a client walkthrough.

## Paths to replay after changing a screen

| Person and task | Sequence to check manually | Related tests |
| --- | --- | --- |
| New member discovering a command | Open Help → choose a group → choose a subcommand → Back to the group → Back to the directory. | [Help](../../tests/unit/bot/test_help_screen.py) |
| Submitter correcting a draft | Edit a section → search for a tag → enter a query with no matches → clear search → select an option. Check that previous selections survive. Also check Preview, file processing, requested corrections, and the final build ID. | [Draft editor](../../tests/unit/bot/submission/test_draft_editor.py) |
| Returning collaborator | Open an inbox draft → lose the reviewer role → try to reopen the draft. | [Draft discovery](../../tests/e2e/discord/test_saved_drafts.py) |
| Editor saving a build | Change a door’s size twice → Undo twice → Redo twice → review. Check the available action when the diff disappears or a vote becomes necessary. | [Build editor](../../tests/unit/bot/submission/test_build_edit.py) |
| Reader following a catalogue result | Search → open a build → act on that build → return to the same results. For records, sort → open a holder → Back to the original page. | [Catalogue navigation](../../tests/unit/bot/catalogue/test_build_browse_state.py) |
| Reader using a schematic | Open build tools → choose a conversion release → return to the conversion form. For video, queue a render, let the interaction expire, and retrieve the finished result. | [Conversion](../../tests/unit/bot/catalogue/test_build_browse_schematic_access.py), [video delivery](../../tests/unit/bot/catalogue/test_schematic_video_delivery.py) |
| Moderator reviewing a case | Open a report group → read the last report and the end of a long note → Back to the same case → decide. For a credit claim, compare listed claimants with the picker after paging and recheck the selected credits before confirming. | [Report inbox](../../tests/unit/bot/catalogue/test_report_inbox.py), [claim review](../../tests/unit/bot/test_claim_review.py) |
| Collaborator acting on an invitation | Open the shared draft from the DM. In Notifications, go to older items → select one → mark it read → return to newer items. | [Notification inbox](../../tests/unit/bot/test_notification_screen.py) |
| Account holder editing their profile | Link with consent or cancel → edit and save a profile → preview the public page. Compare the placement of link, hide, refresh, and unlink. | [Account workspace](../../tests/unit/bot/test_account_panel.py) |
| Poll author and voter | Submit choices with a mistake → fix them → post → use the posted poll → close it early. Check public reaction replacement and anonymous My vote → Withdraw. | [Poll command](../../tests/unit/bot/voting/test_poll_command.py), [reactions](../../tests/unit/bot/voting/test_vote_reactions.py) |
| Server administrator | Choose a role or permission → inspect → change assignment. Configure a vote channel, check access, repair it, and rerun diagnostics. For a starboard, create a board, then find its emoji and weight controls. | [Access](../../tests/unit/bot/test_access_screen.py), [settings](../../tests/unit/bot/test_settings_panel.py) |
| Staff handling an operational problem | Open an error → read a later traceback page → Back; recount a vote or mirrored starboard from the message; add a version and find it after refresh. | [Error handling](../../tests/unit/bot/test_errors.py), [recount](../../tests/unit/bot/test_recount.py) |

Start a live walkthrough with a shared-draft invitation and a searched build on mobile.
Both cross message boundaries where only the client shows which controls a person sees without scrolling.
