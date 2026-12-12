# Discord workflow review

To replay a path, run `just ui-gallery tests/unit/bot` and open **Follow a test in render order**.
A press or selection is a user action. A redraw can also come from a live update or a test fixture.
The gallery shows the delivered control labels and the fields in a modal. Discord's mobile menus,
scroll position, native pickers, and the distance between two separate messages need a client walkthrough.

## Where people still have to backtrack

| Goal | Path and obstacle | Suggested change |
| --- | --- | --- |
| Undo two edits in a saved build | Open a saved door → Overall size → save `3x4x5` → save `5x6x7` → Undo → Undo. Staged modal submissions reproduced a conflict on the second Undo with a single editor. | Add a regression for consecutive undo/redo of the same field. Trace how history checks revisions after its own successful undo before changing conflict detection. See [build editor](../../squid/bot/submission/ui/build_edit.py). |
| Recover an older shared or inferred draft | `/build drafts` fetches the latest ten accessible active drafts. Shared and inferred drafts can take that list past ten. Paging the Discord message only covers the fetched entries. | Page the account's accessible drafts through the service. Test with ten newer drafts and an older invitation. See [saved drafts](../../squid/bot/submission/ui/saved_drafts.py) and [the discovery query](../../squid/core/submissions/infrastructure/repository.py). |
| Continue from an inferred candidate | Review → choose the candidate, even when there is only one → choose its kind if missing → Open candidate draft → Open draft. The first Open creates the draft and leaves the user on the candidate screen. | Select a sole candidate on entry and open its editor when creation succeeds. Keep a reopen action if presentation fails. See [candidate review](../../squid/bot/submission/ui/inference.py). |
| Manage a linked identity | Link or refresh in Accounts → switch to Overview → select the identity → hide or unlink it. Overview exposes only the first 25 identities. | Put the identity's management actions together in Accounts and page the selector. Keep the public profile preview in Overview. See [account workspace](../../squid/bot/accounts/workspace.py) and [overview](../../squid/bot/accounts/overview.py). |
| Follow a record discovered in search | Search records → select a result. The ordinary record detail offers Follow, but the search detail omits it. The reader must find the record again via the records browser. | Share the record follow control between both details, retaining scope and identity. See [record browser](../../squid/bot/catalogue/record_browser.py) and [search results](../../squid/bot/catalogue/search/results.py). |
| Verify a server repair | Settings → Diagnostics → repair the channel or role in Discord → return to Diagnostics. Selecting the current tab leaves the old findings in place, so the admin visits Server and then Diagnostics again. | Add **Run checks again** beside the findings and preserve the selected finding if it still exists. See [settings navigation](../../squid/bot/settings/screen.py). |
| Propose a tag as a new member | Tags → Propose → read the account requirement → run `/account` → set up the account → reopen Tags and return to Propose. The existing screen remembers the original account ID. | Start account setup at Propose, refresh the actor on return, and keep that tab selected. See [tag contribution](../../squid/bot/tags_view.py). |
| Correct the kind of a new build | Omit kind in `/build submit` → the editor opens a Door. Someone entering an extender has to restart the command to change that choice. | Offer a kind choice when omitted, or preserve common answers when switching kind in the draft. See [submission intake](../../squid/bot/submission/form.py). |
| Close a live poll | An authorized moderator can press Close poll on its public card and immediately start final recount and closure. An accidental press has no recovery step. | Confirm closure privately with the poll question and scope before scheduling the recount. Keep ordinary voting a single reaction. See [poll controls](../../squid/bot/voting/controls.py). |
| Find an unnamed draft by its creator | Open the saved-drafts list and compare rows. The title fallback reads the legacy creators field. An unnamed draft with current structured credits can appear with only its build kind and edit time. | Read creator names from the draft's pinned form revision and use them in the list. See [draft labels](../../squid/bot/submission/ui/saved_drafts.py). |

## Paths to replay after changing a screen

| Person and task | Sequence to check | Evidence |
| --- | --- | --- |
| New member discovering a command | Open Help → choose a group → choose a subcommand → Back to the group → Back to the directory. | [Help](../../tests/unit/bot/test_help_screen.py) |
| Submitter correcting a draft | Edit a section → search for a tag → enter a query with no matches → clear search → select an option. Check that previous selections survive. Also check Preview, file processing, requested corrections, and the final build ID. | [Draft editor](../../tests/unit/bot/submission/test_draft_editor.py) |
| Editor saving a build | Stage a change → review → modify or undo it before applying. Check the available action when the diff disappears or a vote becomes necessary. | [Build editor](../../tests/unit/bot/submission/test_build_edit.py) |
| Reader following a catalogue result | Search → open a build → act on that build → return to the same results. For records, sort → open a holder → Back to the original page. | [Catalogue navigation](../../tests/unit/bot/catalogue/test_build_browse_state.py) |
| Reader using a schematic | Open build tools → choose a conversion release → return to the conversion form. For video, queue a render, let the interaction expire, and retrieve the finished result. | [Conversion](../../tests/unit/bot/catalogue/test_build_browse_schematic_access.py), [video delivery](../../tests/unit/bot/catalogue/test_schematic_video_delivery.py) |
| Moderator reviewing a case | Open a report group → read the last report and the end of a long note → Back to the same case → decide. For a credit claim, compare listed claimants with the picker after paging and recheck the selected credits before confirming. | [Report inbox](../../tests/unit/bot/catalogue/test_report_inbox.py), [claim review](../../tests/unit/bot/test_claim_review.py) |
| Collaborator acting on an invitation | Open the shared draft from the DM. In Notifications, go to older items → select one → mark it read → return to newer items. | [Notification inbox](../../tests/unit/bot/test_notification_screen.py) |
| Account holder editing their profile | Link with consent or cancel → edit and save a profile → preview the public page. Compare the placement of link, hide, refresh, and unlink. | [Account workspace](../../tests/unit/bot/test_account_panel.py) |
| Poll author and voter | Edit choices → cancel an edit → review → publish → use the posted poll. Check public reaction replacement and anonymous My vote → Withdraw. | [Poll wizard](../../tests/unit/bot/test_poll_wizard_panel.py), [ballots](../../tests/unit/bot/voting/test_my_vote.py) |
| Server administrator | Choose a role or permission → inspect → change assignment. Configure a vote channel, check access, repair it, and rerun diagnostics. For a starboard, create a board, then find its emoji and weight controls. | [Access](../../tests/unit/bot/test_access_screen.py), [settings](../../tests/unit/bot/test_settings_panel.py), [starboard](../../tests/unit/bot/test_starboard_screen.py) |
| Staff handling an operational problem | Open an error → read a later traceback page → Back; recount a vote or mirrored starboard from the message; add a version and find it after refresh. | [Errors](../../tests/unit/bot/test_diagnostics.py), [recount](../../tests/unit/bot/test_recount.py), [versions](../../tests/unit/bot/test_version_screen.py) |

Some tests drive message controls and others exercise handlers, events, or saved states directly.
The evidence column identifies where each path is covered. For a live walkthrough, start with a
shared-draft invitation and a searched build on mobile. Both cross message boundaries where a
gateway-free test cannot establish which controls a person sees without scrolling.
