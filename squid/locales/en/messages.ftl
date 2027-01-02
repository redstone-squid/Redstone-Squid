access-all-servers = All servers

access-another-server = Another server

access-apply-role = Apply role assignment

access-assigned-role = Assigned bot role

access-audit-action =
    { $operation ->
        [role_assign] Assigned { $role } to { $target }
        [role_unassign] Removed { $role } from { $target }
        [grant] { $effect } { $pattern } for { $target }
        [revoke] Removed { $pattern } rule for { $target }
        [role_rank] Set { $role } to rank { $rank }
        [role_compose] Added { $included } to { $role }
        [role_decompose] Removed { $included } from { $role }
        [role_create] Created { $role }
        [role_withdraw] Removed { $role }
        [role_delete] Removed { $role }
        [role_include] Included { $pattern } on { $role }
        [role_exclude] Excluded { $pattern } on { $role }
        [role_pattern_remove] Cleared { $pattern } on { $role }
       *[other] { $operation } { $role } { $pattern }
    }

access-audit-change = Change

access-audit-changed-by = Changed by

access-audit-deleted-bot-role = Deleted bot role

access-audit-deleted-discord-role = Deleted Discord role

access-audit-empty = No permission changes are recorded.

access-audit-grant = Grant

access-audit-included-role = A bot role

access-audit-no-reason = None recorded

access-audit-scope = Scope

access-audit-system = System

access-audit-unknown-account = Unknown account

access-audit-unknown-member = Unknown member

access-audit-unknown-rank = Unknown

access-audit-when = When

access-change-forbidden = You are no longer allowed to change access controls.

access-change-subject = Change member or Discord role

access-choose-one-subject = Choose either a member or a Discord role, not both.

access-choose-permission = Change one action

access-choose-role = Assign or remove a bot role

access-custom-pattern = Advanced permission pattern

access-custom-pattern-help = For example, build.*.view matches view permissions across build resources.

access-direct-empty = No directly assigned permissions or bot roles.

access-effective-empty = No allowed actions in your inspection scope.

access-effective-source = { $action } — { $source }

access-effective-title = Effective privileges in { $server } ({ $count })

access-explain-default =
    { $allowed ->
        [yes] Allowed by default.
       *[no] Denied by default.
    }

access-explain-no-role-rule = This Discord role contributes no rule for this action. Choose a member above to check their access.

access-explain-owner = Bot owners have access.

access-explain-rule = { $effect } · Deciding rule: { $pattern } from { $source } ({ $scope }).

access-find = Find a bot action

access-history = Audit log

access-in-all-servers = all servers

access-permission-catalogue-empty = This role grants no actions.

access-permission-list = Find a bot action

access-rank-description = Your management rank is { $rank }.

access-rank-limit = Your management rank is { $rank }. Use a lower rank.

access-rank-status = Your management rank: { $rank }

access-recipient-count = { $name } · { $count } recipients

access-recipient-left = A selected member left the server. Update the recipients and try again.

access-recipient-role-deleted = A selected role was deleted. Update the recipients and try again.

access-recipients = Select members and Discord roles

access-role-actions = Granted actions

access-role-applied =
    { $operation ->
        [assign]
            Assigned { $name } to { $count ->
                [one] 1 recipient
               *[other] { $count } recipients
            }.
       *[unassign]
            Removed { $name } from { $count ->
                [one] 1 recipient
               *[other] { $count } recipients
            }.
    }

access-role-assign = Assign

access-role-delete-warning = Deleting an internal role removes every assignment of it.

access-role-list-empty = No internal roles are visible in this server.

access-role-settings = Settings

access-role-summary =
    { $kind ->
        [built-in] { $name } · rank { $rank } · { $scope } · built-in
       *[custom] { $name } · rank { $rank } · { $scope }
    }

access-role-unavailable = That role is no longer available.

access-roles-tab = Bot roles

access-rule-effect =
    { $value ->
        [allow] Allow
        [deny] Deny
        [forbid] Always deny
       *[other] Unknown effect
    }

access-source-bot-role = Bot role { $identity }

access-source-default = Default

access-source-discord-role = Discord role

access-source-manage-server = Discord Manage Server

access-source-member = Direct member rule

access-source-owner = Bot owner

access-source-via = { $source } through Discord role { $via }

access-subject = Member or role access

access-subject-rule-summary = { $name } · { $effect } · { $where } · by { $author }

access-target = { $subject } in { $server }

access-target-picker = Choose a member or Discord role

access-ui-action-or-bot-role = Action or bot role

access-ui-allow-action = Allow action

access-ui-always-deny-action = Always deny action

access-ui-assign-role = Assign role

access-ui-bot-wide-rules-can-have-different-outcomes-in-each-server = Bot-wide rules can have different outcomes in each server.

access-ui-change = Change

access-ui-deny-action = Deny action

access-ui-for = For

access-ui-none-given = None given

access-ui-reason = Reason

access-ui-remove-role = Remove role

access-ui-remove-rule = Remove rule

access-ui-removing-a-rule-leaves-any-access-from-other-rules-in-place = Removing a rule leaves any access from other rules in place.

access-ui-review-access-change = Review access change

access-ui-select-the-member-or-discord-role-whose-access-you-want-to-manage = Select the member or Discord role whose access you want to manage.

access-ui-that-discord-role-has-been-deleted = That Discord role has been deleted.

access-ui-the-server-or-discord-role-is-no-longer-available = The server or Discord role is no longer available.

access-ui-this-change-applies-in-the-selected-server = This change applies in the selected server.

access-ui-this-member-has-left-the-server = This member has left the server.

access-ui-this-server-is-unavailable = This server is unavailable.

access-ui-where = Where

access-unlinked-account = Unlinked account

access-view-allow = Allow

access-view-assign = Assign

access-view-change-direct-permission-rule = Change direct permission rule

access-view-change-direct-rule = Set or remove this permission

access-view-change-internal-role-assignment = Change internal role assignment

access-view-change-role-assignment = Assign or remove this role

access-view-composed-roles = Also grants these bot roles

access-view-create-internal-role = Create a bot role

access-view-created-internal-role = Created internal role **{ $slug }**.

access-view-default = Default

access-view-delete-and-its-assignments = Delete **{ $slug }** and its assignments?

access-view-delete-internal-role = Delete internal role

access-view-delete-role = Delete role

access-view-deleted-internal-role = Deleted internal role **{ $slug }**.

access-view-deny = Deny

access-view-description = Description

access-view-display-name = Display name

access-view-effect = Effect

access-view-everywhere = Everywhere

access-view-exclude-pattern = Exclude pattern

access-view-excludes = Excludes

access-view-forbid = Always deny, even if another rule allows

access-view-include-pattern = Include pattern

access-view-include-role = Include role

access-view-includes = Includes

access-view-internal-role = Internal role

access-view-internal-role-updated = Internal role updated.

access-view-internal-roles = Manage bot roles

access-view-management-rank = Management rank

access-view-operation = What should change?

access-view-pattern = Pattern

access-view-permission-audit = Audit log

access-view-permission-pattern = Permission pattern

access-view-rank-help = Higher ranks can manage lower ranks. Rank controls who can manage this role.

access-view-reason = Reason

access-view-remove-included-role = Remove included role

access-view-remove-pattern = Remove pattern

access-view-revoke = Remove this rule

access-view-rules-and-assignments = Direct rules and assigned bot roles

access-view-scope = Where this applies

access-view-set-rank = Set rank

access-view-slug-help = Leave empty to generate a unique identifier from the display name.

access-view-slug-override = Advanced: slug override

access-view-this-server = This server

access-view-unassign = Unassign

access-who = Whose access?

access-you = you

account-builds-catalogue = Browse in catalogue

account-builds-changes-requested = Changes requested

account-builds-drafts =
    { $drafts ->
        [one] { $drafts } draft
       *[other] { $drafts } drafts
    }

account-builds-drafts-attention =
    { $attention ->
        [one] { $attention } needs attention
       *[other] { $attention } need attention
    }

account-builds-edit = Edit

account-builds-in-progress = In progress

account-builds-more = { $more } more

account-builds-new-build = New build

account-builds-none-published = None of your builds are published yet.

account-builds-open = Open a build

account-builds-open-drafts = Open drafts

account-builds-published = Published

account-builds-submitted = { $kind } · submitted { $submitted }

account-builds-submitter = Submitted

account-claim-help = If your builds are credited to another name you used, submit a claim. Staff review it before adding the credit to your account.

account-claim-pending = Claim #{ $claim_id } for **{ $name }** is awaiting staff approval.

account-credits-heading = Credited names

account-credits-none = No published build credits you yet.

account-discord-linked = Your Discord account is now linked to **{ $name }**.

account-discord-unlink-warning = This is the Discord account you are using now. The bot will stop recognising you here.

account-hidden-page-credit-note = Your profile is hidden. Your credited names still appear on your builds.

account-history-profile = Edit profile

account-history-profile-draft = Edit profile draft

account-history-unlink = Unlink identity

account-history-visibility = Change identity visibility

account-joined = Joined { $joined }

account-link-heading = Connect Minecraft

account-link-help = Run `/link` in Minecraft on the community server, then enter the code here.

account-linked-identity-remove-warning = Remove { $identity_label }? Any build credit you hold is unaffected.

account-merge-code-warning = Merge code `{ $code }` expires { $expiry }. Keep it private. Anyone with the code can merge this account into theirs.

account-merge-complete = The other account's creator page now redirects to yours.

account-merge-heading = Merge Squid accounts

account-merge-help = Create a code on the account you're moving. Enter it on the account you want to keep to preview the transfer.

account-merge-preview-action = Enter merge code

account-merge-transfer-preview = Move { $aliases } creator names, { $identities } identities, and { $builds } build credits here? This cannot be undone.

account-my-requests = My requests

account-name-changed = Your Minecraft name changed from **{ $old }** to **{ $new }**.

account-name-unchanged = Your Minecraft name is still **{ $name }**. Nothing changed.

account-pending-claim-line = **{ $name }** · Awaiting review · filed { $filed }

account-profile-empty = Add a display name, pronouns, a bio or links with Edit profile.

account-refresh-forbidden = You are no longer allowed to refresh your Minecraft identity.

account-refresh-help = Refresh Minecraft after you change your in-game name or skin.

account-refresh-member-action = Refresh member

account-search-credit-names = Search credited names

account-submit-claim = Submit claim

account-unlink-stale = Nothing was unlinked, because your account or selection changed before you confirmed. Please try again.

account-view-account-option = { $provider } — { $name }

account-view-bio = Bio

account-view-cancel = Cancel

account-view-choose-linked-account = Choose an account to show, hide or unlink

account-view-creator-page = Profile

account-view-creator-profile = Creator profile

account-view-current-discord = Your Discord account

account-view-display-name = Display name

account-view-edit-page = Edit profile

account-view-edit-profile = Edit profile

account-view-edit-your-creator-page = Edit your creator page

account-view-hidden = Hidden from your profile

account-view-hidden-2 = Hidden

account-view-hidden-from-page = Hidden

account-view-https-url = HTTPS URL

account-view-label = Label

account-view-linked-accounts = Linked accounts

account-view-links = { $count } links

account-view-links-2 = Links

account-view-none-yet = _None yet._

account-view-on-profile = On profile

account-view-profile = Profile

account-view-profile-link = Profile link

account-view-pronouns = Pronouns

account-view-public-page = View public page

account-view-save-profile = Save profile

account-view-shown = Public

account-view-shown-on-page = Shown

account-view-shown-publicly = Shown on your profile

account-view-unknown = unknown

account-view-unlink = Unlink account

account-view-value = { $warning } { $consequence }

account-view-verified = { $visibility } · verified { $age }

account-view-your-account = Your account

account-web-settings = Account on the web

account-welcome-link = Run `/link` in Minecraft on the community server, then enter the code here. You can also start with just Discord.

account-workspace-account = Account

account-workspace-accounts = Accounts

account-workspace-builds = Builds

account-workspace-claim-an-older-creator-name = Claim an older creator name

account-workspace-claim-creator-credit = Enter a name manually

account-workspace-create-merge-code = Create merge code

account-workspace-create-with-discord = Use Discord only

account-workspace-creator-name = Creator name

account-workspace-discord-member = Discord member

account-workspace-in-game-link-code = In-game link code

account-workspace-intro = An account gives you a creator profile and lets you claim credit for your builds.

account-workspace-link-minecraft-account = Link Minecraft account

account-workspace-merge-accounts = Merge accounts

account-workspace-merge-code = Merge code

account-workspace-notifications = Notifications

account-workspace-notifications-setup-help = Create an account to access your inbox, follows, and delivery settings.

account-workspace-preview-account-merge = Preview account merge

account-workspace-profile = Profile

account-workspace-refresh-denied-again = You are no longer allowed to refresh another member's identity.

account-workspace-refresh-member-identity = Refresh member identity

account-workspace-refresh-minecraft = Refresh Minecraft

account-workspace-review-people = Review people

account-workspace-review-privacy-notice = Create account

account-workspace-set-up-profile = Set up your account

accounts-account-already-linked = Your account is already linked to a different Minecraft account.

accounts-bedrock-xuids-unsigned = Bedrock XUIDs must be unsigned 64-bit integers, got { $subject }.

accounts-check-uuid-try-again = Check the UUID and try again.

accounts-creator-name-check = Check the spelling against the creator list on a build you worked on.

accounts-creator-name-not-found = Creator name not found

accounts-deletion-blocked = Your account has submissions under review or votes still open.

accounts-deletion-wait-for-review = Wait until those reviews and votes close, then delete your account.

accounts-discord-deleted-user = Deleted Discord accounts cannot have an identity.

accounts-discord-identity-subjects = Discord identity subjects must be positive signed 64-bit integers, got { $subject }.

accounts-domain-consent-privacy-notice = Privacy notice

accounts-domain-profiles-bio = Bio

accounts-domain-profiles-display-name = Display name

accounts-domain-profiles-link-label = Link label

accounts-domain-profiles-link-url = Link URL

accounts-domain-profiles-pronouns = Pronouns

accounts-errors-account-already-linked = Account already linked

accounts-errors-account-not-found = Account not found.

accounts-errors-deletion-blocked = Account deletion blocked

accounts-errors-generate-a-new-code-and-try-again = Generate a new code and try again.

accounts-errors-generate-a-new-merge-code-from-the = Generate a new merge code from the account you want to absorb, then try again.

accounts-errors-identity-not-found = Identity not found

accounts-errors-invalid-merge-code = Invalid merge code

accounts-errors-invalid-verification-code = Invalid verification code

accounts-errors-last-identity = Last identity

accounts-errors-merge-offer-not-found = Merge offer not found

accounts-errors-no-build-credits-a-creator-by-that = No build credits a creator by that name.

accounts-errors-prompt-expired = Prompt expired

accounts-errors-recent-sign-in-required = Sign in again

accounts-errors-too-many-attempts = Too many attempts

accounts-errors-wait-for-the-cooling-off-period-to = Wait for the cooling-off period to pass, then generate a new code in game.

accounts-java-identity-subjects = Java identity subjects must be UUIDs, got { $subject }.

accounts-last-identity-required = You cannot unlink the last identity you can sign in with.

accounts-link-credentials-forbidden = Links may not carry credentials.

accounts-link-identity-before-unlink = Link another identity first, then unlink this one.

accounts-link-invalid-scheme = Links must be https URLs, got { $scheme }.

accounts-link-label-required = Every link needs a label.

accounts-link-minecraft-first = Link a Minecraft account first, then try again.

accounts-link-prompt-expired = The linking prompt expired before you answered it.

accounts-link-restart = Run `/link` in Minecraft for a fresh code, then enter it again.

accounts-link-url-required = Every link needs a URL.

accounts-link-url-too-long = Link URLs may be at most { $limit } characters.

accounts-linked-identity-not-owned = That linked identity does not belong to your account.

accounts-links-include-hostname = Links must include a hostname.

accounts-list-linked-identities = List your linked identities and try again with one of those.

accounts-merge-code-invalid = That merge code is invalid or expired.

accounts-merge-offer-link-again = Link the other account again to get a new offer.

accounts-merge-offer-not-found = This merge offer has expired or was already used.

accounts-merge-proof-required = Both accounts must be authenticated again before they can be merged.

accounts-merge-reauthenticate = Authenticate both accounts again, then retry the merge.

accounts-minecraft-account-not-found = Minecraft account not found.

accounts-minecraft-account-required = You do not have a Minecraft account linked.

accounts-minecraft-account-service = The Minecraft account service is temporarily unavailable.

accounts-no-minecraft-account-linked = No Minecraft account linked

accounts-privacy-notice-outdated = Privacy notice out of date

accounts-privacy-notice-refresh = Re-read the current privacy notice, then accept it again.

accounts-privacy-notice-updated = The privacy notice has changed since this one was shown.

accounts-profile-control-characters = { $field } may not contain control characters.

accounts-profile-field-too-long = { $field } may be at most { $limit } characters, got { $length }.

accounts-profile-link-limit = A profile may have at most { $limit } links, got { $count }.

accounts-recent-account-proof-required = Recent account proof required

accounts-recent-sign-in-required = Sign in again to confirm it is you before changing this account.

accounts-retry-soon = Try again in a few minutes.

accounts-sign-in-again-then-retry = Sign out, sign in again, then retry.

accounts-unlink-before-link = Unlink the current account before linking a new one.

accounts-verification-attempts-exceeded = Too many incorrect verification codes.

accounts-verification-code-invalid = The verification code is invalid or expired.

add-no-target = Nothing open in this channel takes additions. Open a draft or build editor first.

admin-archive-bad-link = Give a link to a message in this server.

admin-archive-delete-hint = If you are the author, you may delete this message by reacting with ❌.

admin-archive-done = Message archived.

admin-archive-original-remains = The message was copied, but I could not delete the original. Delete it yourself to finish the move: { $url }

admin-archive-see-file = See message.txt

admin-archive-unreadable = You or I cannot read that message.

admin-sync-needs-server = `{ $spec }` changes one server's commands. Run it in that server.

admin-synced-commands =
    { $scope ->
        [guild] Synced { $count } commands to the current guild.
       *[global] Synced { $count } commands globally.
    }

admin-synced-the-tree-to = Synced the tree to { $synced }/{ $total }.

api-errors-http-error = HTTP error

api-errors-internal-server-error = Internal server error

api-errors-invalid-request = Invalid request

api-errors-service-unavailable = Service unavailable

api-internal-server-error-occurred = An internal server error occurred.

api-request-validation-failed = The request did not pass validation.

api-service-unavailable = A required service is temporarily unavailable. Please try again later.

artifacts-artifact-keys-non = Artifact keys must be non-empty relative paths without traversal.

artifacts-artifact-sources-regular = Artifact sources must be regular files.

artifacts-artifact-transfer-budgets = Artifact transfer budgets must be positive.

artifacts-artifactstore-requires-object = S3ArtifactStore requires an S3 object-storage configuration.

attachment-review-changed = This build changed. Reopen attachment review.

attachment-review-complete = All attachments on this build have been reviewed.

attachment-review-end-review = End of the attachment queue. Open { $review } to start again.

attachment-review-exclude = Exclude from this build

attachment-review-form = Exclude attachment

attachment-review-heading = Attachment review · #{ $build_id } { $label }

attachment-review-last-decision = Last decision · { $decision }

attachment-review-next-build = Next build

attachment-review-next-item = Next attachment

attachment-review-no-other = No other approved build from these messages has this attachment awaiting review.

attachment-review-open = Review attachments

attachment-review-original-missing = The verified original is unavailable. Check the source messages.

attachment-review-original-too-large = This original is too large to send on Discord. Open its source message.

attachment-review-other = Other candidate

attachment-review-permission = Build edit permission is required.

attachment-review-preview = Preview original

attachment-review-reason = Why does this file belong elsewhere?

attachment-review-reopen = Reopen last decision

attachment-review-source = Source { $message_id }

attachment-review-unavailable = This build is unavailable for attachment review.

auth-key-pepper-required = API key pepper must not be empty.

bot-consent-value =
    { "*" }*{ $username }**
    `{ $uuid }`

bot-notifications-view-base-title = Record criterion

bot-notifications-view-build-kind = Build kind

bot-notifications-view-creator = Creator

bot-notifications-view-discord-dms = Discord DMs

bot-notifications-view-exact-tag-value = Exact tag value

bot-notifications-view-follow-creator = Follow creator

bot-notifications-view-follow-matching-records = Follow matching records

bot-notifications-view-follow-record = Follow record

bot-notifications-view-following = Following

bot-notifications-view-mark-selected-read = Mark selected read

bot-notifications-view-mark-selected-unread = Mark selected unread

bot-notifications-view-read = Read

bot-notifications-view-record = Record

bot-notifications-view-record-filter = Record filter

bot-notifications-view-unfollow-selected = Unfollow selected

bot-notifications-view-unread = Unread

bot-notifications-view-version-scope = Version scope

bot-notifications-view-web-inbox = Web inbox

bot-profile-render-build =
    { $count ->
        [one] { "*" }*{ $name }** — { $count } build
       *[other] { "*" }*{ $name }** — { $count } builds
    }

bot-profile-render-creator-credit = Creator credit

bot-profile-render-discord = Discord

bot-profile-render-elsewhere = Elsewhere

bot-profile-render-github = GitHub

bot-profile-render-links = Links

bot-profile-render-minecraft-bedrock = Minecraft (Bedrock)

bot-profile-render-minecraft-java = Minecraft (Java)

bot-profile-render-pronouns = Pronouns

bot-profile-render-value = { $provider } — { $name }

bot-profile-render-value-2 = { $provider } — { $subject }

bot-profile-render-website = Website

bot-profile-render-youtube = YouTube

bot-rate-limited = Too many requests. Try again in { $wait } seconds.

bot-recount-give-a-link-to-a-message-in = Give a link to a message in this server.

bot-recount-i-cannot-read-that-message = I cannot read that message.

bot-recount-starboard-reactions-recounted = Starboard reactions recounted.

bot-recount-that-vote-is-already-being-recounted = A recount is already in progress.

bot-recount-that-vote-is-already-closed = Voting is closed.

bot-recount-votes-recounted = Votes recounted.

bot-settings-role-multiplier = { $role } — { NUMBER($multiplier, useGrouping: 0, maximumSignificantDigits: 6) }x

bot-settings-view-bot-language = Bot language

bot-settings-view-build-edit-reviews = Build edit reviews

bot-settings-view-build-reviews = Build reviews

bot-settings-view-builds-awaiting-review = Builds awaiting review

bot-settings-view-change-as-many-as-you-like-an = Change as many as you like; an emptied picker clears that setting.

bot-settings-view-changed = Changed { $setting_label }

bot-settings-view-changed-the-bot-language = Changed the bot language

bot-settings-view-choose-a-role = Choose a role

bot-settings-view-confirmed-builds = Approved builds

bot-settings-view-deleted-role = _Deleted role_ ({ $role_id })

bot-settings-view-edit-emojis = Edit emojis

bot-settings-view-emojis = Emojis

bot-settings-view-fastest-record-builds = Fastest-record builds

bot-settings-view-first-of-a-kind-builds = First-of-a-kind builds

bot-settings-view-follow-discord = Follow Discord

bot-settings-view-none = _None_

bot-settings-view-not-found = _Not found_ ({ $channel_id })

bot-settings-view-not-set = _Not set_

bot-settings-view-polls = Polls

bot-settings-view-reset = Reset

bot-settings-view-role-multipliers = Role multipliers

bot-settings-view-server-settings = Server settings

bot-settings-view-smallest-record-builds = Smallest-record builds

bot-settings-view-that-role-has-been-deleted = That role has been deleted.

bot-settings-view-that-role-selection-is-invalid = That role selection is invalid.

bot-settings-view-vote-weight-for = Vote weight for { $role_name }

bot-settings-view-voting = Voting

bot-settings-view-voting-2 = Voting — { $kind_label }

bot-starboard-render-no-text-content = *(no text content)*

bot-starboard-render-original-message = Original message

bot-starboard-screen-create-starboard = Create starboard

bot-starboard-screen-delete = Delete

bot-starboard-screen-delete-starboard = Delete starboard

bot-starboard-screen-emoji = Emoji

bot-starboard-screen-emojis = Emojis

bot-starboard-screen-multiplier = Multiplier

bot-starboard-screen-name = Name

bot-starboard-screen-role-weights = Role weights

bot-starboard-screen-starboards = Starboards

bot-submission-build-browse-approve = Approve

bot-submission-build-browse-build-catalogue = Build catalogue

bot-submission-build-browse-build-id = Build ID

bot-submission-build-browse-cancel = Cancel

bot-submission-build-browse-conversion-report = Conversion report: { $loss_summary }

bot-submission-build-browse-convert-schematic = Other format or version

bot-submission-build-browse-download-result = Download result

bot-submission-build-browse-download-schematic = Download

bot-submission-build-browse-edit = Edit

bot-submission-build-browse-open-build = Open build

bot-submission-build-browse-open-by-id = Open by ID

bot-submission-build-browse-output-format = Output format

bot-submission-build-browse-reject = Reject

bot-submission-build-browse-render-schematic = Preview image

bot-submission-build-browse-schematic-info = Details

bot-submission-records-build-kind = Build kind

bot-submission-records-evidence-gaps = Missing evidence

bot-submission-records-lookup-record-category = Lookup record category

bot-submission-records-rebuild-records = Rebuild all records

bot-submission-records-record-evidence-gaps = Records missing evidence

bot-submission-records-record-title-diagnostics = Unrecognised record titles

bot-submission-records-records = Record tools

bot-submission-records-title-issues = Unrecognised titles

bot-submission-schematics-data-version = **Data version**: { $version }

bot-submission-schematics-declared-author = **Declared author**: { $author }

bot-submission-schematics-no-preview = **No preview**: { $reason }

bot-submission-schematics-signs = **Signs**: { $text }

bot-submission-search-open-this-build-directly = Open this build directly.

bot-submission-search-view-build-base-title =
    { "*" }*Build**
    { $build_title } ({ $build_id })
    { "*" }*Record criterion**
    { $criterion } · { $version_scope }

bot-submission-search-view-creator = Creator

bot-submission-search-view-kind =
    { "*" }*Kind**
    { $kind }

bot-submission-search-view-metrics =
    { $fields }
    { "*" }*Metrics**
    { $metrics }

bot-submission-search-view-pattern = Pattern

bot-submission-search-view-restriction = Restriction

bot-submission-search-view-retry = Retry

bot-submission-search-view-search-results = Search results

bot-submission-search-view-showcase-tag = Community tag

bot-submission-search-view-status =
    { "*" }*Status**
    { $status }

bot-submission-search-view-tag = Tag

bot-submission-search-view-tags =
    { $fields }
    { "*" }*Tags**
    { $tags }

bot-submission-search-view-value =
    { $description }
    { $fields }

bot-submission-search-view-version = Version

bot-submission-search-view-view-build = Expand

bot-submission-submit-check-build-size = Check the build dimensions

bot-submission-submit-check-door-size = Check the door size

bot-submission-submit-door-skydoor-or-trapdoor = Door, skydoor, or trapdoor.

bot-submission-submit-nothing-to-recalculate = Nothing to recalculate

bot-submission-submit-the-whole-build-e-g-x-x = Build dimensions as width x height x depth, e.g. `5x7x4`.

bot-submission-ui-opening-cannot-edit-this-build = Cannot edit this build

bot-submission-ui-views-apply-changes = Apply changes

bot-submission-ui-views-back = Back

bot-submission-ui-views-cancel = Cancel

bot-submission-ui-views-edit-build = Edit build

bot-submission-ui-views-no-changes-to-review-yet = No changes to review yet.

bot-submission-ui-views-reload-latest = Reload latest

bot-submission-ui-views-review-changes = Review changes

bot-tags-view-add-alias = Add alias

bot-tags-view-aliases = Also called

bot-tags-view-archive = Archive

bot-tags-view-broader = Broader tags

bot-tags-view-builds = Builds

bot-tags-view-display-name = Display name

bot-tags-view-empty = No tags of this kind are published yet.

bot-tags-view-group-other = Other

bot-tags-view-new-alias = New alias

bot-tags-view-patterns = Patterns

bot-tags-view-propose-showcase-tag = Request measurement

bot-tags-view-propose-tag = Request measurement

bot-tags-view-proposed = Proposed { $when }

bot-tags-view-proposed-by = Proposed by { $proposer } { $when }

bot-tags-view-query-field = Query field

bot-tags-view-query-field-help = Used in search expressions. Leave empty to derive it from the name.

bot-tags-view-query-field-override = Advanced: query field

bot-tags-view-restrictions = Restrictions

bot-tags-view-row = **{ $name }** · { $count ->
        [0] no builds
        [one] 1 build
       *[other] { $count } builds
    }

bot-tags-view-search = Search

bot-tags-view-show-builds = Show builds

bot-tags-view-showcase = Community tags

bot-tags-view-tag-is-awaiting-staff-approval = Measurement #{ $tag_id } is awaiting staff approval.

bot-tags-view-value = Value

bot-tags-view-value-boolean = Yes or no

bot-tags-view-value-numeric = A number

bot-tags-view-value-text = Text

bot-tags-view-value-type = Value type

bot-ui-add = Add

bot-ui-and-more = …and { $count } more.

bot-ui-apply = Apply

bot-ui-back = Back

bot-ui-cancel = Cancel

bot-ui-close = Close

bot-ui-confirm = Confirm

bot-ui-continue-session = Continue Session

bot-ui-download = Download

bot-ui-edit = Edit

bot-ui-finish = Finish

bot-ui-home = Home

bot-ui-image = Image

bot-ui-live-updates-paused-press-any-control-to = Live updates paused — press any control to resume.

bot-ui-move-down = Move down

bot-ui-move-up = Move up

bot-ui-next = Next

bot-ui-no-results = No results

bot-ui-not-answered-yet = Not answered yet

bot-ui-off = Off

bot-ui-on = On

bot-ui-page-of = Page { $page } of { $pages }

bot-ui-previous = Previous

bot-ui-remove = Remove

bot-ui-review = Review

bot-ui-save = Save

bot-ui-search = Search

bot-ui-select-conversations = Select conversations

bot-ui-select-item = Choose an item

bot-ui-select-users = Select people

bot-ui-selected = Selected

bot-ui-sent-by-direct-message = Sent by direct message.

bot-ui-split-page-part = Page too big to fit · part { $part } of { $parts }

bot-ui-spoiler = Spoiler

bot-ui-this-reply-is-too-private-for-a = This reply is too private for a channel, and your direct messages are closed. Run the command in a direct message, or allow direct messages and retry.

bot-ui-this-session-has-ended = This session has ended.

bot-ui-this-session-is-about-to-expire = This session is about to expire.

bot-ui-try-again-in-seconds =
    { NUMBER($whole) ->
        [one] Try again in { NUMBER($whole) } second.
       *[other] Try again in { NUMBER($whole) } seconds.
    }

bot-ui-unavailable = Unavailable

bot-ui-unsaved-changes = Unsaved changes

bot-ui-working = Working…

bot-ui-you-can-t-do-that-right-now = You can't do that right now.

bot-ui-you-chose = You chose { $label }.

bot-verify-doesn-t-have-a-creator-page = { $user } doesn't have a creator page.

bot-verify-hidden-creator-page = Hidden creator page

bot-verify-that-creator-page-could-not-be-found = That creator page could not be found.

bot-version-tracking-bedrock = Bedrock

bot-version-tracking-edition = Edition

bot-version-tracking-java = Java

bot-version-tracking-version-added-successfully = Version added successfully: { $version }

bot-voting-actors-that-vote-is-already-closed = Voting is closed.

bot-voting-controls-close-poll = Close poll

bot-voting-controls-poll-closed = Poll closed.

bot-voting-poll-wizard-question = Question

bot-voting-vote-you-may-no-longer-publish-a-poll = You can no longer post polls to all servers.

browse-query-all-builds = All builds

browse-query-all-records = All records

browse-query-summary = { $query } · { $sort }

build-attachment-type-rejected = `{ $filename }` is not a file type this command accepts.

build-attachment-types-help = Attach an image, a video, or a Minecraft schematic file.

build-browse-all-builds = Builds

build-browse-record-tools = Record tools

build-browse-records = Records

build-browse-web = Browse on web

build-browser-close-search = Done

build-browser-edit-search = Edit search

build-card-compatibility = Compatibility

build-card-configuration = Configuration { $index }

build-card-creators-short = { $first } and { $others } others

build-card-credits = Credits

build-card-directional-fixes = **Directional** with known fixes for each direction.

build-card-duplicate-identical = byte-identical file

build-card-duplicate-near = near structural match

build-card-duplicate-source = from { $filenames_text }

build-card-duplicate-structural-match = same structure, moved or rotated

build-card-evidence-omitted = …and { $count } more

build-card-extra-source = and { $extra } more

build-card-field-attachment-issues = Attachment issues

build-card-field-command = Command

build-card-field-completion = Date Of Completion

build-card-field-configuration-volumes = Configuration volumes

build-card-field-coordinates = Coordinates

build-card-field-creators = Creators

build-card-field-dimensions = Build dimensions

build-card-field-door-sizes = Door sizes

build-card-field-duplicate = Possible duplicate

build-card-field-images = Images

build-card-field-movements = Movement

build-card-field-opening-formulas = Door size formula

build-card-field-reported-dimensions = Reported dimensions

build-card-field-sample-dimensions = Sample dimensions

build-card-field-sample-volume = Sample volume

build-card-field-schematic = Schematic

build-card-field-server = Server

build-card-field-sponsor = Sponsoring Server

build-card-field-sponsor-site = Sponsor Website

build-card-field-submitted-schematics = Submitted schematic links

build-card-field-tile = One tile

build-card-field-versions = Versions

build-card-field-videos = Videos

build-card-field-volume = Volume

build-card-field-volume-discrepancy = Volume discrepancy

build-card-field-world-download = World Download

build-card-id = Submission ID: { $build_id }

build-card-links = { $count } links

build-card-links-first = { $count } links — first: { $first }

build-card-locational-fixes = **Locational** with known fixes for each location.

build-card-paper-server = Public Paper server

build-card-predecessor = Based on #{ $predecessor_id } · { $iteration_note }

build-card-preview = Preview · not submitted yet

build-card-resources = Resources

build-card-review-warnings = Review warnings

build-card-schematic-view-only = View only

build-card-size-performance = Size & performance

build-card-tags = Tags

build-card-updated = Updated { $updated }

build-card-view-web = Open on web

build-category-choose = Choose the new build kind

build-category-closing-ticks = Closing time (game ticks)

build-category-confirm = Change build kind

build-category-conflict = This build changed. Open the build kind editor again to review the latest build.

build-category-current = Current build kind: { $current }

build-category-destination = New build kind: { $destination }

build-category-door-timings = Door timings

build-category-edit-details = Edit new details

build-category-edit-timings = Edit door timings

build-category-extension-ticks = Extension (game ticks)

build-category-heading = Change build kind for build #{ $build_id }

build-category-history = Change build kind

build-category-new-details = New build kind details

build-category-opening-ticks = Opening time (game ticks)

build-category-preserved = The build ID, credits, links, overall dimensions, and tags carry over. Facts specific to the old build kind stay in edit history.

build-category-retraction-ticks = Retraction (game ticks)

build-category-saved = Build kind changed.

build-category-visible-closing-ticks = Visible closing time (game ticks)

build-category-visible-opening-ticks = Visible opening time (game ticks)

build-community-tags = Community tags

build-compatibility-fails = Does not work

build-compatibility-works = Works

build-creators-heading = Creators of { $title }

build-credit-choice = Explore creators

build-credit-open-page = Open creator page

build-credit-portfolio = Explore this credited name

build-credit-search-name = Builds credited to this name

build-drafts-build-log = Build-log posts

build-drafts-detected = **Builds found in your build-log posts**

build-drafts-edited = Edited { $updated }

build-drafts-empty = You have no drafts in progress. Start one with { $submit }.

build-drafts-inbox-empty = No drafts are waiting for staff correction.

build-drafts-list = Saved drafts

build-drafts-open = Open

build-drafts-review = Review

build-drafts-state-creating = Creating the build

build-drafts-state-editing = In progress

build-drafts-state-needs-changes = Needs changes

build-drafts-state-waiting = Waiting for files

build-drafts-uncategorized = **Build-log post with a build that needs a build kind**

build-drafts-unread = **Build-log post that couldn't be read yet**

build-duration-game-ticks = { NUMBER($ticks) } gt

build-duration-seconds = { NUMBER($seconds, maximumFractionDigits: 2) } s

build-edit-add-target = Build #{ $build_id }

build-edit-change-version = Change { $edition } version

build-edit-comment = Public edit comment (optional)

build-edit-editions = Editions

build-edit-field-approximate = { $base } is approximate

build-edit-field-category = Build kind

build-edit-field-closing = Closing time

build-edit-field-credits = Credits

build-edit-field-description = Description

build-edit-field-dimensions = Build dimensions

build-edit-field-display-name = Name

build-edit-field-door-dimensions = Door size

build-edit-field-expansion = Other sizes

build-edit-field-files = Files

build-edit-field-links = Links

build-edit-field-media = Images and videos

build-edit-field-opening = Opening time

build-edit-field-reported-volume = Volume

build-edit-field-tile = One tile

build-edit-field-verified = Details checked

build-edit-field-versions = Versions

build-edit-field-visible-closing = Visible closing time

build-edit-field-visible-opening = Visible opening time

build-edit-files-added = { NUMBER($added) } added

build-edit-files-launches = steps to start it changed

build-edit-files-removed = { NUMBER($removed) } removed

build-edit-files-sharing = schematic sharing changed

build-edit-form-command = Command to get there

build-edit-form-coordinates = Coordinates

build-edit-form-links-location = Links and location

build-edit-form-server = Server address

build-edit-history-discard = Discard changes

build-edit-history-fields = Edit build fields

build-edit-history-save = Save build changes

build-edit-links-account = **Links credit**: { $credit } → { $account }

build-edit-record-eligible = Eligible for records

build-edit-record-eligible-help = Clear this for joke builds. Staff review changes to eligibility.

build-edit-review-queued = Submitted for review as vote #{ $vote_id }.

build-edit-submit-for-review = Submit for review

build-edit-verify-details = I've verified all the build details

build-edit-verify-details-help = Once this edit is applied, 🤖 will disappear from the title.

build-edit-versions-help = Such as 1.21+ or 1.16-1.20.4. Blank means the newest at submission.

build-edit-versions-label = Versions it works in

build-edit-volume = { $value } blocks

build-edit-vote-title = Proposed edit

build-editor-build-deleted = That build no longer exists.

build-editor-category-changed = This build's kind changed. Open a new editor.

build-editor-change-kind = Change kind

build-editor-concurrent-change = This build changed while you were editing. Reload the latest version. Your changes stay, except to fields that someone else changed.

build-editor-discard = Discard changes

build-editor-edit-access-required = Only the build's submitter or a trusted staff member can edit it.

build-editor-edit-access-required-views = Only the build's submitter or a trusted staff member can edit it.

build-editor-edit-tags = Edit tags

build-editor-expired = This editor expired. Unsaved changes were discarded.

build-editor-expired-kept = This editor expired. Your unsaved changes are kept for a week, and come back when you edit this build again.

build-editor-expired-unchanged = This editor expired.

build-editor-open-new-editor = Open new editor

build-editor-restore-failed = Your unsaved changes no longer fit this build, so they were dropped.

build-editor-restored = Your unsaved changes are back. Review them to save.

build-editor-restored-some = Your unsaved changes are back, except for fields that changed since: { $names }.

build-editor-review-hint = Review the changed values below.

build-editor-saved = Changes saved.

build-editor-staging-hint = Changes appear on the card above. Review them to save.

build-editor-stale-form = These answers changed while the form was open. Open it again.

build-editor-ticks-placeholder = 30gt, 15rt, or 1.5s

build-id-not-visible = No visible build has that ID.

build-import-needs-verification = 🤖 A language model imported these build details. Verification is pending.

build-input-extender-orientation = Choose Horizontal, Up, or Down.

build-input-time-invalid = Enter a time such as 30gt, 15rt, or 1.5s.

build-input-time-unit = Add a unit: gt for game ticks, rt for redstone ticks, or s for seconds.

build-lineage-action = Iterations

build-list-empty = No builds are available.

build-measurements = Measurements

build-new-community-tags = Create community tags

build-post-creators = Creators

build-post-report = Report

build-post-versions = Works in

build-recalculation-candidate = Recalculation candidate { $number }: review and choose its target build.

build-recalculation-empty = No build candidates were inferred. Existing builds were preserved.

build-recalculation-review = Review changes

build-records-action = Records

build-report-category = Which build kind does it belong to?

build-report-heading = Report { $title }

build-report-incorrect-data = Incorrect data

build-report-incorrect-data-title = Report incorrect data

build-report-intro = What is wrong with this build? To say whether it works in a Minecraft release, use Versions instead.

build-report-invalid = Not a real build

build-report-invalid-title = Report a build that isn't real

build-report-note = Anything moderators should know?

build-report-sent = Thanks. Moderators will look at your report.

build-report-what-is-wrong = What is wrong?

build-report-what-is-wrong-help = For example: the door is 3x3, not 2x2.

build-report-wrong-category = Wrong build kind

build-report-wrong-category-title = Report the wrong build kind

build-review-approve-effect = The build becomes visible in the public catalogue.

build-review-approve-title = Approve build #{ $build_id }?

build-review-ask-changes = Ask for changes

build-review-changes-asked = Asked the author for changes.

build-review-compare = Compare before merging

build-review-discuss = Discuss

build-review-duplicate = Other build ID

build-review-merge = Merge duplicate

build-review-message = Message to the author

build-review-reasons = Reasons

build-review-reject = Reject build

build-review-remove = Remove from the public catalogue?

build-review-simulated-closing = Simulated closing time: { $closing }

build-review-simulated-opening = Simulated opening time: { $opening }

build-review-state-updated = Build review state updated.

build-review-superseded = The build changed after this review started, so the vote was closed.

build-review-take-down = Take down

build-review-timing-disputed = This differs from the submitted timing. The simulation can be wrong, so check the build in game.

build-save-action = Save

build-schematic-missing = This build has no schematic attached.

build-schematic-not-public = This schematic is not publicly available.

build-schematic-tools-hide = Hide schematic

build-schematic-tools-show = Schematic

build-schematic-view-only = This schematic can be viewed in 3D on the website, but not downloaded.

build-search-build-unavailable = That build is no longer available.

build-search-load-failed = Could not load search results.

build-search-loading = Loading search results…

build-search-matching-mode-help = Use keyword matching or smart meaning-based matching.

build-search-no-results = No results match this query.

build-search-query-help = Search text and filters, e.g. `width:5`.

build-search-sort-help = Order results by a field, ascending or descending.

build-search-target-types-help = What to look through: records, builds, patterns, restrictions, or all.

build-similar-action = Similar builds

build-source-link = Original Discord message

build-source-open = Preview original

build-source-preview = Original message preview

build-source-unavailable = The original Discord message is unavailable or you do not have access to it.

build-split-action = Split into new draft

build-variation-action = Submit a variation

build-versions-add = Add a result

build-versions-add-title = Add a result

build-versions-added = Saved.

build-versions-added-pending = Thanks! Your result shows once a maintainer or moderator confirms it.

build-versions-cancel = Cancel

build-versions-choose = Confirm or reject results for a release

build-versions-confirm-fails = It does not work

build-versions-confirm-works = It works

build-versions-decide = What is true for { $version }? Results that agree are confirmed and the rest are rejected.

build-versions-fails = Does not work in: { $fails }

build-versions-heading = Versions of { $title }

build-versions-none = No release is confirmed yet.

build-versions-reject = Reject all

build-versions-release = Minecraft release

build-versions-release-help = For example 1.21.4, or Bedrock 1.21.50.

build-versions-result = Does the build work there?

build-versions-settled = Updated { $version }.

build-versions-tally-fails =
    { $fails ->
        [one] { $version }: { $fails } member says it does not work
       *[other] { $version }: { $fails } members say it does not work
    }

build-versions-tally-split = { $version }: works ({ $works }), does not work ({ $fails })

build-versions-tally-works =
    { $works ->
        [one] { $version }: { $works } member says it works
       *[other] { $version }: { $works } members say it works
    }

build-versions-waiting = Waiting for confirmation

build-versions-works = Works in: { $works }

build-volume-discrepancy = Dimensions imply { $calculated } blocks. Submitted volume is { $submitted } blocks.

builds-alias-restriction = That alias is already on this restriction.

builds-alias-used = That alias is already used by another restriction.

builds-attribute-immutable = Attribute `{ $name }` is immutable!

builds-build-data-invalid = The build data is invalid.

builds-build-instantiated-directly = Build cannot be instantiated directly; construct a category subclass or use from_spec.

builds-check-id-action = Check the build ID and try again.

builds-edit-in-progress = This build is currently being edited by someone else.

builds-errors-alias-already-added = Alias already added

builds-errors-alias-in-use = Alias in use

builds-errors-build-busy = Build busy

builds-errors-build-not-found = Build not found.

builds-errors-build-revision-mismatch = Build revision mismatch

builds-errors-not-published = This build is no longer published.

builds-errors-not-published-title = Build not published

builds-errors-wait-for-the-other-edit-to-finish = Wait for the other edit to finish and try again.

builds-not-dataclass = { $class_name } is not a dataclass

builds-revision-conflict = The build changed after it was read.

builds-revision-conflict-action = Fetch the latest build, merge the changes, and try again.

builds-tag-edition-conflict = Remove { $tags } or change the Minecraft edition before saving.

builds-unofficial-tag-invalid = Choose an approved tag of the same kind.

case-forum-approved = **{ $author }** approved the submission

case-forum-changes = **{ $author }** asked for changes

case-forum-edited = **{ $author }** edited the submission

case-forum-intro = Messages typed here are notes for staff. Use Reply to write to the submitter.

case-forum-note = **{ $author }** left a note

case-forum-off = The case forum is not set up.

case-forum-open = Discuss it in { $link }

case-forum-outside = You are not in the home server, so discuss it on the website: { $link }

case-forum-reasons = **Reasons:** { $reasons }

case-forum-rejected = **{ $author }** rejected the submission

case-forum-reopened = **{ $author }** reopened the review

case-forum-reply = **{ $author }** replied to the submitter

case-forum-reply-signed = **{ $author }** replied to the submitter, signed as Staff

case-forum-resubmitted = The build was edited and is back in review

case-forum-someone = Someone

case-forum-squid = Squid

case-forum-staff = Staff

case-forum-staff-only = Only staff discuss cases here. Maintainers can reply from their case messages or the website.

case-forum-tag-author = Waiting on author

case-forum-tag-decided = Decided

case-forum-tag-staff = Waiting on staff

case-forum-wrote = **{ $author }** wrote to staff

case-reply = Reply

case-reply-body = Message

case-reply-invalid = Write a message of up to 2000 characters.

case-reply-sent = Sent.

case-reply-sign = Sign as

case-reply-sign-name = My name

case-reply-sign-staff = Staff, hiding my name from the submitter

case-reply-staff-title = Reply to the submitter

case-reply-title = Reply

case-reply-to-submitter = Reply to submitter

case-staff-all-in = Everyone who may discuss cases is in the home server.

case-staff-outside =
    These staff are not in the home server, so they cannot see the case forum. Invite them, or they can use the website.
    { $names }

case-staff-role-reason = Follows who may discuss cases

catalogue-command-private = Only show the results to you, using your title preference.

catalogue-command-private-name = private

catalogue-opening-complex = complex size

catalogue-opening-configurations = { $count } configurations

catalogue-piston-extender-length = Piston extender length must be positive.

catalogue-save-search = Save search

catalogue-saved-filter-clear = Clear filter

catalogue-saved-filter-empty = Nothing matches this filter.

catalogue-saved-filters = Saved filters

catalogue-search-alert = Saved. You'll hear about new matches.

catalogue-search-help = Search help

catalogue-search-help-close = Close help

catalogue-search-muted = Saved. Turn on alerts in { $notifications }.

catalogue-term-2-way-diagonal = 2-way Diagonal

catalogue-term-2-way-horizontal = 2-way Horizontal

catalogue-term-2-way-vertical = 2-way Vertical

catalogue-term-4-way-horizontal = 4-way Horizontal

catalogue-term-bedrock = Bedrock

catalogue-term-clean = Clean

catalogue-term-contained = Contained

catalogue-term-contained-honey = Contained Honey

catalogue-term-contained-slime = Contained Slime

catalogue-term-diagonal = Diagonal

catalogue-term-downward = Downward

catalogue-term-full-checkerboard = Full Checkerboard

catalogue-term-full-deluxe = Full Deluxe

catalogue-term-full-stargate = Full Stargate

catalogue-term-full-symmetrical = Full Symmetrical

catalogue-term-full-sync = Full Sync

catalogue-term-glass = Glass

catalogue-term-hidden-sand = Hidden Sand

catalogue-term-hipster = Hipster

catalogue-term-horizontal = Horizontal

catalogue-term-inverted-funnel = Inverted Funnel

catalogue-term-no-honey = No Honey

catalogue-term-only-wiring-honey = Only Wiring Honey

catalogue-term-only-wiring-slime = Only Wiring Slime

catalogue-term-reversed-pitch = Reversed Pitch

catalogue-term-scissor = Scissor

catalogue-term-semi-hipster = Semi Hipster

catalogue-term-semi-sync = Semi Sync

catalogue-term-shutter = Shutter

catalogue-term-skydoor = Skydoor

catalogue-term-spiral = Spiral

catalogue-term-super-sync = Super Sync

catalogue-term-symmetrical = Symmetrical

catalogue-term-trapdoor = Trapdoor

catalogue-term-unknown-direction = Unknown Direction

catalogue-term-up-to-date = Up To Date

catalogue-term-upward = Upward

catalogue-term-variable = Variable

catalogue-term-vertical-bar = Vertical Bar

catalogue-term-vertical-glass-stripe = Vertical Glass Stripe

catalogue-term-vertical-pitch = Vertical Pitch

catalogue-term-weatherproof = Weatherproof

catalogue-title-even = { $parameter } even

catalogue-title-formal = { $wiring } { $animated } { $size } { $expansion } { $orientation_prefix } { $length } { $pattern } { $noun }

catalogue-title-high = { $number } high

catalogue-title-included = incl. { $listed }

catalogue-title-join = { $left } { $right }

catalogue-title-line = { $criterion } { $edition } { $components } { $category } { $notes }

catalogue-title-list-join = { $left }, { $right }

catalogue-title-notes = ({ $misc })

catalogue-title-token-blank = A title token cannot be blank.

catalogue-title-wide = { $number } wide

cli-auth-account-approve-cli = This account cannot approve the CLI enrollment.

cli-auth-cli-authorization-limits = CLI authorization limits must be positive.

cli-auth-cli-authorization-pepper = CLI authorization pepper must contain at least 32 bytes.

cli-auth-cli-device-label = CLI device label must contain 1 to 80 characters.

cli-auth-cli-device-unavailable = The CLI device is unavailable.

cli-auth-cli-enrollment-awaiting = The CLI enrollment is awaiting browser approval.

cli-auth-cli-enrollment-exchanged = The CLI enrollment was already exchanged.

cli-auth-cli-enrollment-expired = The CLI enrollment has expired.

cli-auth-cli-enrollment-invalid = The CLI enrollment is invalid.

cli-auth-cli-session-challenge = The CLI session challenge has expired.

cli-auth-cli-session-invalid = The CLI session is invalid.

cli-auth-persisted-cli-session = Persisted CLI session does not belong to its device.

cli-auth-session-challenge-invalid = The CLI session challenge is invalid.

cli-auth-signed-cli-proof = Signed CLI proof component is too long.

cli-auth-too-many-cli = Too many CLI authorization requests are active.

cli-cli-device-proof-invalid = The CLI device proof is invalid.

collection-duplicate-entry = This item is already in the collection.

collection-entry-limit = A collection can hold up to 500 entries.

collection-limit = You can have up to 200 collections.

command-access-help = Inspect and manage access controls

command-access-name = access

command-access-role-help = Discord role whose access to inspect. Choose either a member or a role.

command-access-role-name = role

command-access-user-help = Start with this member selected.

command-access-user-name = user

command-account-help = Edit your creator profile, link Minecraft, and claim build credits

command-account-name = account

command-add-help = Add something to the screen you have open, such as a pattern to a draft.

command-add-name = add

command-add-target-help = Which open screen to add to. Leave empty for the latest.

command-add-target-name = to

command-add-value-help = What to add. Pick a suggestion or type a name.

command-add-value-name = value

command-archive-delete-original-help = Delete the original after copying it (default: True)

command-archive-delete-original-name = delete_original

command-archive-help = Move a message into this channel

command-archive-message-option-help = Link to the message to archive

command-archive-message-option-name = message

command-archive-name = archive

command-bug-help = Report a bug with the bot. Your message will be public.

command-bug-message-help = Describe the bug

command-bug-message-name = message

command-bug-name = bug

command-build-browse-build-id-name = id

command-build-browse-help = Browse builds and the records they hold.

command-build-collection = collection

command-build-collection-help = Collection link or ID

command-build-saved-help = Open bookmarks or a collection

command-build-submit-build-size-name = build_dimensions

command-build-submit-category-name = kind

command-build-submit-choice-door-type-door = Door

command-build-submit-choice-door-type-skydoor = Skydoor

command-build-submit-choice-door-type-trapdoor = Trapdoor

command-build-submit-creators-name = creators

command-build-submit-description-name = description

command-build-submit-door-size-name = opening_size

command-build-submit-door-type-name = orientation

command-build-submit-file-2-name = file_2

command-build-submit-file-3-name = file_3

command-build-submit-file-4-name = file_4

command-build-submit-file-name = file

command-build-submit-help = Submit a build. Every option is optional; fill in the rest in the form that opens.

command-build-submit-name-name = name

command-build-submit-patterns-name = patterns

command-build-submit-restrictions-name = restrictions

command-build-submit-versions-name = versions

command-builds-name = builds

command-compare-build-help = The build to compare with. Pick one or type its name.

command-compare-build-name = build

command-compare-help = Compare the build whose records you have open with another build.

command-compare-name = compare

command-compare-target-help = Which open records to compare in. Leave empty for the latest.

command-compare-target-name = in

command-connection-help = Inspect the bot's gateway connection and recent reconnects.

command-connection-name = connection

command-creator-help = Show a creator's public page

command-creator-name = creator

command-creator-name-help = A credited name, or a Discord mention or user ID

command-creator-name-name = name

command-creator-page-context = Creator Page

command-daily-help = See today's featured build

command-daily-name = daily

command-dev-help = Development-only operational diagnostics.

command-dev-inspect-name = Inspect UI

command-dev-name = dev

command-dev-ui-help = Open the unified operational dashboard.

command-dev-ui-name = ui

command-errors-help = Browse private error reports, optionally opening one reference.

command-errors-name = errors

command-errors-reference-help = The error reference, full ID, or ID prefix to open

command-errors-reference-name = reference

command-fastest-help = Browse fastest records and the builds that hold them

command-fastest-name = fastest

command-fastest-query-help = Search text or filters, e.g. observerless 3x3.

command-help-command-name = command

command-help-help = Show a grouped command directory or focused command details.

command-help-name = help

command-merge-duplicate = duplicate

command-merge-duplicate-help = Build ID to withdraw

command-merge-help = Compare published builds before merging a duplicate

command-merge-keep = keep

command-merge-keep-help = Build ID to keep

command-merge-name = merge

command-message-actions = Squid actions

command-notifications-name = notifications

command-open-address-help = A screen or build name, or an address such as /builds/123.

command-open-address-name = address

command-open-help = Open a screen, such as your drafts or a build by name.

command-open-name = open

command-poll-help = Create a poll.

command-poll-name = poll

command-poll-review-help = Review polls with incomplete vote counts.

command-poll-review-name = poll-review

command-polls-help = Browse scheduled, open and recent polls.

command-polls-name = polls

command-random-help = Pick a random approved build

command-random-name = random

command-random-query = Limit the draw with search filters

command-recalculate-build-name = Scan Build Message

command-records-browse-help = Browse records and the builds that hold them

command-records-name = records

command-records-query-name = query

command-recount-context = Recount reactions

command-recount-help = Count the reactions on a vote or starboard message again.

command-recount-message-help = Link to a vote card, a starboard post, or the message it shows

command-recount-message-name = message

command-recount-name = recount

command-redstoner-help = Inspect and deploy Redstoner automation

command-redstoner-name = redstoner

command-review-help = Review submissions, reports, cleanup and tags

command-review-name = review

command-runtime-settings-help = View or change global runtime settings

command-runtime-settings-name = runtime-settings

command-runtime-settings-revision-help = Optional revision from the settings snapshot to prevent overwriting newer changes.

command-runtime-settings-revision-name = revision

command-runtime-settings-setting-help = Choose a setting by name. Omit to list settings and current values.

command-runtime-settings-setting-name = setting

command-runtime-settings-value-help = New JSON value, such as true or 0.25. Omit to inspect the setting.

command-runtime-settings-value-name = value

command-saved-name = saved

command-search-choice-mode-keyword = keyword

command-search-choice-mode-smart = smart

command-search-choice-scope-builds = builds

command-search-choice-scope-everything = everything

command-search-choice-scope-patterns = patterns

command-search-choice-scope-records = records

command-search-choice-scope-restrictions = restrictions

command-search-help = Search builds, records, and tags

command-search-mode-name = mode

command-search-name = search

command-search-query-name = query

command-search-scope-name = scope

command-search-sort-name = sort

command-server-settings-help = Configure this server

command-server-settings-name = server-settings

command-settings-help = Choose your language, catalogue titles, and notifications

command-settings-name = settings

command-smallest-help = Browse smallest records and the builds that hold them

command-smallest-name = smallest

command-smallest-query-help = Search text or filters, e.g. observerless 3x3.

command-starboard-help = Configure this server's starboards

command-starboard-name = starboard

command-stars-help = See this server's top starred messages, or a random one

command-stars-name = stars

command-submit-name = submit

command-suggestion-help = Suggest improvements to the bot. Your message will be public.

command-suggestion-message-help = Describe your suggestion

command-suggestion-message-name = message

command-suggestion-name = suggestion

command-tags-help = Browse, propose, and moderate build tags

command-tags-name = tags

community-clarify = Edit definition

community-create = Create tag

community-name = Tag name

community-remove = Remove tag

community-usage = When should this tag be used?

compare-no-target = Open a build's records first, then compare it with another build.

connection-counts = Since startup: { $identifies } identifies, { $resumes } resumes, { $disconnects } disconnects.

connection-events = Recent events

connection-heading = Discord connection

connection-latency = Heartbeat latency (ms)

connection-ready = Ready

consent-agree-and-link = Link Minecraft account

consent-agreement-details = Linking stores your Discord user ID, Minecraft UUID and current Minecraft username so builds credited to that player can be associated with your account.

consent-build-credit = Build credit

consent-cancel = Cancel

consent-consent-recorded = Privacy notice version

consent-discord-account = Discord account

consent-link-to-your-discord-account = Link { $username } to your Discord account

consent-linked-credits = { $builds } credited to **{ $username }** will be credited to your account.

consent-minecraft-account = Minecraft account

consent-no-linked-credits = No published builds are credited to **{ $username }**'s Minecraft account. You can claim builds that only mention a name after linking.

consent-notice-versioning = Notice { $version }, timed at the moment you agree.

consent-privacy-notice = Privacy notice

consent-prompt-already-open = Finish the account confirmation you already have open.

consent-value-2 = { $user_mention } (`{ $user_id }`)

context-follow-creator = Follow creator

context-follow-record = Follow record

context-follow-saved = Following. Manage your follows in { $notifications }.

conversation-awaiting-staff = Wait for staff to reply before sending another message.

conversation-awaiting-staff-title = Waiting for staff

conversation-empty = Write a message first.

conversation-too-long = Keep messages to { $MESSAGE_LIMIT } characters.

core-account-required-action = A linked account is required for this action.

core-configuration-invalid = Application configuration is invalid.

core-dependency-failed = An infrastructure dependency failed.

core-errors-an-application-error-occurred = An application error occurred.

core-errors-an-internal-application-error-occurred = An internal application error occurred.

core-errors-application-error = Application error

core-errors-forbidden = Forbidden

core-errors-internal-error = Internal error

core-errors-invalid-value = Invalid value

core-errors-operation-conflict = Operation conflict

core-errors-page-cursor-invalid = Page link out of date

core-errors-request-failed = Request failed

core-errors-resource-not-found = Resource not found

core-errors-revision-conflict = Item changed

core-errors-service-unavailable = Service unavailable

core-errors-too-many-requests = Too many requests

core-errors-unauthorized = Unauthorized.

core-errors-unauthorized-2 = Unauthorized

core-errors-you-do-not-have-permission-to-perform = You do not have permission to perform this action.

core-guild-required-action = This action must be performed in the server it belongs to.

core-operation-conflict = The operation conflicts with the current state.

core-operation-failed = The requested operation could not be completed.

core-owner-required-action = Only the owner can perform this action.

core-page-cursor-invalid = This page link is out of date.

core-page-cursor-invalid-action = Go back to the first page.

core-persisted-data-inconsistent = Persisted data is inconsistent with application expectations.

core-persistence-operation-failed = A persistence operation failed.

core-rate-limited = Too many requests. Please try again later.

core-requested-resource-not-found = The requested resource was not found.

core-required-service-temporarily = A required service is temporarily unavailable.

core-retry-later = Please try again later.

core-revision-conflict = This item changed elsewhere. Reload it before trying again.

core-state-invalid-operation = Application state is invalid for this operation.

core-supplied-value-invalid = The supplied value is invalid.

creator-name-portfolio = Explore a credited name

creator-page-build-count =
    { $count ->
        [one] { $count } build
       *[other] { $count } builds
    }

creator-page-builds = Builds

creator-page-fallback-name = Creator

creator-page-unclaimed = No account here.

creator-portfolio = Portfolio

creators-already-same = These already lead to the same person.

creators-both-claimed = Both have accounts. The owner can merge them in account settings.

creators-claimed = Only this person can change their page.

creators-credit-owned = A selected { $name } credit belongs to someone else. Confirm to move it.

creators-credit-owned-by = A selected { $name } credit belongs to { $holder }. Confirm to move it.

creators-credits-changed = The selected credits changed since this was suggested.

creators-empty-suggestion = Say what should change.

creators-field-name = Name

creators-field-source = How you know

creators-handle-discord-id = This Discord ID identifies no one.

creators-handle-platform = Choose which platform this is from.

creators-handle-removed = This account or link cannot be added.

creators-handle-taken = { $value } already belongs to { $holder }. Merge the two pages instead.

creators-handle-username = This is not a valid username there.

creators-handle-uuid = This is not a Minecraft UUID.

creators-merge-alone = Suggest a merge on its own.

creators-new-name-required = A new person needs a name.

creators-not-found = Creator not found.

creators-not-found-title = Creator not found

creators-nothing-changes = This is already what the page says.

creators-owner-answer-pending = The owner can answer until { $date }.

creators-select-credits = Select credits from this suggestion.

creators-source-required = Say how you know.

creators-suggestion-not-found = This suggestion is gone or already settled.

creators-too-many-handles = Suggest at most 10 accounts or links at once.

creators-too-many-suggestions = You have too many suggestions in review.

credit-profiles = Creators credited under this name

credits-add = Add credit

credits-add-common = Common design

credits-add-discord = Choose Discord user

credits-add-name = Add name or Minecraft player

credits-add-reference = Add identity reference

credits-add-unknown = Creator unknown

credits-discord-user = Discord user

credits-edit = Edit credit

credits-kind = Name type

credits-kind-bedrock = Minecraft Bedrock

credits-kind-common = Common design

credits-kind-discord = Discord

credits-kind-java = Minecraft Java

credits-kind-name = Name

credits-kind-unknown = Unknown creator

credits-match-name = Credited name

credits-match-profile = Public profile · { $account_id }

credits-name = Display name

credits-no-profile = No public account matched that search.

credits-nominate = Credit a public account (optional)

credits-player-name = Name or username

credits-profile = Profile

credits-profile-clear = Clear profile

credits-profile-keep = Keep profile

credits-profile-query = Search by name or public account ID

credits-proposed-account = Proposed profile: { $profile_id }

credits-reference = Identity reference

credits-reference-bedrock = Minecraft Bedrock XUID

credits-reference-discord = Discord user ID

credits-reference-discord-name = Discord username

credits-reference-help = Paste the ID or username for the identity type you chose.

credits-reference-java = Minecraft Java UUID

credits-reference-type = Identity type

credits-remove = Remove credit

credits-role = Contribution

credits-select = Select a name or public profile

daily-empty = No approved builds yet.

diagnostics-abandoned-job-note = This job was abandoned; nothing will retry it.

diagnostics-attachment-page-hint = { $section } — page { $page } of { $pages }

diagnostics-clear-forbidden = You are no longer allowed to clear error reports.

diagnostics-controls-not-owner = These error controls belong to someone else.

diagnostics-delete-warning = This permanently deletes reports that have not expired yet.

diagnostics-error-report-not-found = Error report not found

diagnostics-error-report-retention = Error report retention must be at least one hour.

diagnostics-no-recent-errors = Nothing has failed within the retention window.

diagnostics-no-stored-error = No stored error matches that reference.

diagnostics-path-privacy-warning = An error report names internal paths, so it is never posted in a channel.

diagnostics-report-list-stale = The report list has changed. Refresh when you are ready.

diagnostics-shared-reference-note = { $count } reports match this reference; this is the newest.

diagnostics-update-check-failed = Could not check for updates. You can still refresh reports.

diagnostics-view-ambiguous = Ambiguous

diagnostics-view-clear-all = Clear all

diagnostics-view-clear-every-error-report = Clear every error report?

diagnostics-view-control = Control

diagnostics-view-delete-reports = Delete reports

diagnostics-view-deleted-stored-error-reports = Deleted { $count } stored error reports.

diagnostics-view-earlier = Earlier

diagnostics-view-error = Error { $identifier }

diagnostics-view-errors-cleared = Errors cleared

diagnostics-view-exception = Exception

diagnostics-view-failed-at = Failed at

diagnostics-view-later = Later

diagnostics-view-loading-error-reports = Loading error reports.

diagnostics-view-log-tail = Log tail

diagnostics-view-message = Message

diagnostics-view-no-traceback-was-recorded = No traceback was recorded.

diagnostics-view-recent-errors = Recent errors

diagnostics-view-refresh-reports = Refresh reports

diagnostics-view-release = Release

diagnostics-view-traceback = Traceback

diagnostics-view-trigger = Trigger

diagnostics-view-when = When

diagnostics-view-work-lost = Work lost

diagnostics-view-work-lost-only = Work lost only

discord-indexing-description = Automatic indexing adds your builds from all participating Discord channels to the catalogue and copies their attachments. Turning it off stops future indexing. Builds already in the catalogue stay there.

discord-indexing-heading = Automatically index my Discord builds

discord-indexing-manage = Manage automatic indexing

draft-add-target = Draft { $name }

draft-add-target-untitled = Your build draft

draft-category-cancel = Cancel

draft-category-confirm = Change build kind

draft-category-heading = Build kind

draft-category-lost = These answers will be deleted: { $lost }.

draft-check-bounds = Schematic X x Y x Z · { $dimensions } · { $count } non-air blocks

draft-check-conflict = Check restrictions · { $claim } conflicts with { $other }.

draft-check-date = Add a source for the completion date.

draft-check-duplicates = Possible duplicate · compare the schematic with { $matches }.

draft-check-failed = Schematic checks unavailable.

draft-check-size = Build dimensions differ. Check the selection and axis order.

draft-check-versions = Check versions · { $component } needs Java { $release } or later.

draft-check-volume = Smallest records need an exact size or volume.

draft-editor-add-files = Add files

draft-editor-add-hint = Use { $add } for { $names }.

draft-editor-bedrock-file = Bedrock files may show some blocks in the wrong state. Upload a .litematic or .schem if you have one.

draft-editor-build-size = Build dimensions

draft-editor-category = Change build kind

draft-editor-choose-field = Choose { $label }…

draft-editor-choose-file = Choose a file to manage…

draft-editor-choose-part = Choose what to edit…

draft-editor-collaborator = You can edit this draft. The owner submits it.

draft-editor-done = Done

draft-editor-edit = Edit

draft-editor-edit-build = Edit build

draft-editor-edit-sharing = Edit sharing

draft-editor-editors = Editors

draft-editor-expired = This panel has closed. Your answers are saved.

draft-editor-file-download-failed = The file could not be downloaded. Replace or remove it.

draft-editor-file-failed = Upload failed. Replace or remove it.

draft-editor-file-failed-final = Upload failed

draft-editor-file-kind-image = Image

draft-editor-file-kind-schematic = Schematic

draft-editor-file-kind-unknown = Unsupported file type

draft-editor-file-kind-video = Video

draft-editor-file-not-added = Not added yet. Choose it under Files and sharing to use it.

draft-editor-file-not-used = Not used

draft-editor-file-uploading = Uploading…

draft-editor-files-empty = *No files yet. Add your schematic and any images or videos.*

draft-editor-files-failed = { $failed } of the files could not be added. They are listed under Files so you can replace or remove them.

draft-editor-files-heading = Files

draft-editor-files-label = Schematic, images, or videos

draft-editor-files-none = *No files.*

draft-editor-files-title = **Files**

draft-editor-issue-media-processing = Your images or videos are still being processed.

draft-editor-issue-media-rejected = A file could not be used. Replace or remove it under **Files**.

draft-editor-issue-permission = You no longer have permission to submit this draft.

draft-editor-issue-retry-exhausted = Creating the build failed several times. Try submitting again or ask staff for help if it keeps failing.

draft-editor-issue-schematic-primary = You added several schematics. Choose the main one under **Files**.

draft-editor-issue-schematic-processing = Your schematic is still being processed.

draft-editor-issue-schematic-rejected = Your schematic could not be read. Replace it under **Files**.

draft-editor-issue-schematic-required = Add a schematic under **Files**.

draft-editor-issue-sponsor = The Minecraft server credited for this build is no longer available for credit. Turn off server credit to continue.

draft-editor-issue-target-rejected = The build could not be created from these answers. Review the answers before resubmitting.

draft-editor-kept = Saved as you go.

draft-editor-kept-until-account = Saved as you go. Reopen it from { $account } until { $expires }.

draft-editor-load-failed = Could not load your draft.

draft-editor-main-schematic = Use as main schematic

draft-editor-main-schematic-help = Choose which schematic to use for this build's preview and schematic tools. Select that file below, then choose Use as main schematic.

draft-editor-movement = One per line, as X Y Z: 0 0 1 in 10gt, push 12, pinhole 18

draft-editor-no = No

draft-editor-not-set = *Not set*

draft-editor-one-per-line = One per line

draft-editor-opening-size = Opening size

draft-editor-other-fields = Other fields

draft-editor-owner-submits = Ready. Only the draft's owner can submit it.

draft-editor-picker-other-pages = Choices on other pages are kept.

draft-editor-preview-failed = The preview could not be drawn.

draft-editor-preview-loading = Drawing the preview…

draft-editor-preview-stale = Could not refresh the preview. Showing the previous card.

draft-editor-problem-above-maximum = Too large

draft-editor-problem-below-minimum = Too small

draft-editor-problem-required = Required

draft-editor-problem-required-value = Must be confirmed

draft-editor-problem-too-few-items = Needs more entries

draft-editor-problem-too-long = Too long

draft-editor-problem-too-many-items = Too many entries

draft-editor-problem-too-short = Too short

draft-editor-problem-unknown-field = No longer part of the form

draft-editor-problem-unknown-option = No longer available, choose again

draft-editor-problem-wrong-type = Not a valid value, enter it again

draft-editor-ready = Ready to submit.

draft-editor-refresh = Refresh

draft-editor-remove-file = Remove

draft-editor-reopen = Reopen draft

draft-editor-replace-file = Replace

draft-editor-replace-title = Replace file

draft-editor-replacement-failed = The replacement could not be added. Try again or remove it.

draft-editor-replacement-label = New file

draft-editor-required = *Required*

draft-editor-retry = Submit again after resolving the problems above.

draft-editor-retry-owner = Ask the owner to resubmit after the problems above are resolved.

draft-editor-section-empty = *Empty*

draft-editor-section-gone = This section is no longer part of the form.

draft-editor-size-format = Enter the size as width x height x depth, such as 5x7x4. Use ? for a value you don't know.

draft-editor-size-help = Width x height x depth in blocks. Use ? for a value you don't know.

draft-editor-status-creating = Creating your build. This usually takes under a minute; this message updates when it is done.

draft-editor-status-done = Your build was saved as **#{ $build_id }** and is now pending review. You can still edit it while it waits.

draft-editor-status-done-unknown = Your build was saved and is now pending review.

draft-editor-status-expired = This draft expired before it was submitted. Start a new one with { $submit }; your answers are listed below for reference.

draft-editor-status-needs-changes = **Your draft needs changes.** Review the problems below before resubmitting.

draft-editor-status-waiting = **Submitted. Waiting for your files to finish processing.** The submission continues on its own once they are ready. Editing answers or files will require resubmission.

draft-editor-still-needed = **Still needed:** { $fields }

draft-editor-submit = Submit draft

draft-editor-tag-edition-conflict = Remove the incompatible tag or change the Minecraft edition.

draft-editor-tile-opening-size = Door size of one tile

draft-editor-tile-size = Build size of one tile

draft-editor-title-creating = ## Submitting your build · { $category }

draft-editor-title-done = ## Build submitted · { $category }

draft-editor-title-editing = ## Build draft · { $category }

draft-editor-title-expired = ## Draft expired · { $category }

draft-editor-unused-options = Some values from the command could not be used: { $fields }. Fill them in below.

draft-editor-use-file = Use this file

draft-editor-waiting-hint = This message updates when your files are ready.

draft-editor-web = Continue draft on web

draft-editor-yes = Yes

draft-editors-heading = Editors

draft-editors-help = Editors can change answers and files. Only the owner, { $owner }, can submit or discard the draft. Editors lose access once it is submitted.

draft-editors-invite = Invite a Discord user to edit…

draft-editors-leave = Leave draft

draft-editors-left = You left this draft. You can dismiss this message.

draft-editors-none = Nobody else can edit this draft yet.

draft-editors-remove = Remove

draft-hallway-candidate = { $axis } axis, { $sizes }. { $seal }. { $count } unresolved blocks. { $arrangements }

draft-hallway-download = Hallway candidates and block coordinates

draft-hallway-frameless = No frame found, so check this size and enter it yourself

draft-hallway-passage = An air path remains

draft-hallway-review = Check the possible patterns below. Only shared patterns can be filled.

draft-hallway-seal-unknown = Seal uncertain

draft-hallway-sealed = Sealed

draft-history-add-files = Add submission files

draft-history-answers = Edit submission answers

draft-history-primary = Choose primary schematic

draft-history-remove-file = Remove submission file

draft-history-replace-file = Replace submission file

draft-inference-action = Infer from schematic

draft-inference-choose-source = Add a schematic under Files and choose the main schematic first.

draft-inference-no-values = No new answers could be inferred from this schematic.

draft-inference-not-ready = The schematic is not ready for inference. Check its status under Files, then try again after processing finishes.

draft-inference-review = Filled empty answers from your schematic. Review them, and check that the schematic includes the whole build.

draft-options-clear = Clear search

draft-options-empty = No matching choices. Clear the search to see all choices.

draft-options-name = Name contains

draft-options-remove-server = Remove server

draft-options-search = Search choices

draft-options-unavailable = No choices are available.

draft-preview-records = Record details

draft-reading-schematic = Reading your schematic to fill in empty answers…

draft-recovery-community = Open community Discord

draft-recovery-confirm = Permanently delete the answers and files in { $name }?

draft-recovery-delete = Delete draft

draft-recovery-delete-failed = Could not delete this draft. Try again or get help.

draft-recovery-deleted = Draft deleted.

draft-recovery-failed = Could not open { $name }.

draft-recovery-final = This cannot be undone.

draft-recovery-help = Get help

draft-recovery-list = My drafts

draft-recovery-published = Your published build will stay in the catalogue.

draft-recovery-request = I need help with { $name } on Discord. Draft ID: { $identifier }

draft-recovery-retry = Try again

edit-history-conflict = This edit changed elsewhere or is no longer permitted.

edit-history-describe = { $verb } “{ $label }”

edit-history-failed = The edit could not be reversed.

edit-history-stale = The available edits changed. Please try again.

edit-history-uncertain = The saved result needs checking. Refresh before editing again.

editor-add-field-gone = { $target } no longer asks for { $label }.

editor-add-new-name = { $name } (new name in { $field_label })

editor-add-not-a-choice = { $label } isn't a choice for { $target }.

editor-add-present = { $target } already has { $label }.

editor-add-unavailable = { $target } isn't open for editing right now.

editor-added = Added { $label } to { $target }.

editor-detail-closed = Done. You can dismiss this message.

editor-detail-locked = These answers can no longer be edited here.

editor-section-about = Name and credits

editor-section-files = Files and sharing

editor-section-spec = Size, timing and version

editor-section-tags = Tags

edits-commit-uncertain = The change may not have been saved. Check the values and try again.

edits-concurrent-write = Another edit committed first. Reload this item before trying again.

edits-final = This operation cannot be undone.

edits-invalid-revision = This revision does not match the item being edited.

edits-operation-expired = This edit has expired. Reload the item before editing again.

edits-operation-reused = This operation identifier was already used for another edit.

edits-refresh = Refresh saved values

edits-revision-required = Send the ETag you read in the If-Match header.

entrance-opening = Entrance opening

errors-command-already-running = Command already running

errors-command-on-cooldown = Command on cooldown

errors-command-unavailable = Command unavailable

errors-context-forbidden = You cannot use this command here.

errors-context-unavailable = This command cannot be used in a private message.

errors-invalid-arguments-hint = Check the command arguments and try again.

errors-invalid-command-input = Invalid command input

errors-missing-permission = Missing permission

errors-one-of-the-command-options-is-invalid = One of the command options is invalid.

errors-operation-in-progress = Wait for the current operation to finish and try again.

errors-owner-only = Owner only

errors-owner-only-hint = Only the bot owner can use this command.

errors-permission-required = You do not have permission to use this command.

errors-permission-withheld = Permission withheld

errors-server-only = Server only

errors-something-went-wrong = Something went wrong

errors-try-again-in-seconds = Try again in { NUMBER($seconds, minimumFractionDigits: 1, maximumFractionDigits: 1) } seconds.

errors-unexpected-reference = An unexpected error occurred. Reference: `{ $error_id }`

events-claim-limit-out-of-range = claim limit must be between 1 and 100

events-consumer-non-empty = consumer must be a non-empty name

events-max-attempts-positive = max_attempts must be positive

expandable-size-depth = Opening depth

expandable-size-height = Opening height

expandable-size-width = Opening width

expansion-add-parameter = Add parameter

expansion-add-variant = Add variant

expansion-adjustable = Adjustable

expansion-axis-depth = Depth

expansion-axis-fixed = fixed at { $value }

expansion-axis-formula-note = This size follows a formula. Saving here replaces it.

expansion-axis-height = Height

expansion-axis-kind = This size is

expansion-axis-same = same as the schematic

expansion-axis-varies = differs by variant

expansion-axis-width = Width

expansion-build-depth = Build depth formula

expansion-build-height = Build height formula

expansion-build-size = Build size

expansion-build-width = Build width formula

expansion-clear = Build at one size only

expansion-condition = Only when

expansion-condition-help = For example: w >= 3 and w % 2 == 1

expansion-diagnostic = { $place }: Squid can't calculate with this, so it's kept as written.

expansion-edit = Edit other sizes

expansion-edit-parameter = Edit a parameter…

expansion-fixed = Fixed

expansion-formulas = Formulas

expansion-heading = Other sizes

expansion-largest = Largest size (blocks)

expansion-largest-help = Leave blank if unknown, or write: no limit

expansion-largest-invalid = Write a number of blocks, no limit, or leave it blank.

expansion-more-diagnostics = …and { $hidden } more

expansion-no-formulas = No formulas yet.

expansion-no-sizes = Source notes only

expansion-none = No sizes given yet

expansion-one-tile = One tile: { $summary }

expansion-opening-depth = Opening depth formula

expansion-opening-height = Opening height formula

expansion-opening-width = Opening width formula

expansion-other-parameters = Other parameters

expansion-other-sizes = Other sizes: { $summary }

expansion-parameter-largest = Largest value

expansion-parameter-meaning = What it measures

expansion-parameter-minimum = Smallest value

expansion-parameter-name = Name

expansion-parameter-name-invalid = Use a name such as n or w2, as in formulas.

expansion-parameter-name-taken = Another parameter has this name.

expansion-parameter-steps = Steps

expansion-parameter-steps-help = Repeating steps, such as 1 or 1, 2. Blank if unknown.

expansion-parameter-steps-invalid = Write steps as whole numbers, such as 1 or 1, 2.

expansion-path-opening = opening

expansion-path-parameter = Parameter { $number }

expansion-path-variant = Variant { $number } { $field }

expansion-pick-variant = Variant to edit

expansion-range-finite = { $start } to { $maximum }

expansion-range-step = in steps of { $step }

expansion-range-unbounded = { $start } and up

expansion-range-unknown = from { $start }

expansion-remove-variant = Remove variant

expansion-sample-outside = Doesn't cover the size in your schematic. Check the ranges.

expansion-sample-supported = Covers the size in your schematic.

expansion-sample-unmapped = Give an opening width and height so Squid knows which sizes this covers.

expansion-sample-unresolved = Squid can't tell whether this covers the size in your schematic.

expansion-size = Size and volume

expansion-source = From the original post

expansion-start = Size, or smallest size (blocks)

expansion-start-help = Leave blank if the source doesn't say.

expansion-step = Grows in steps of (blocks)

expansion-step-help = Leave blank if the source doesn't say.

expansion-timing-invalid = Can't read this timing: { $line }

expansion-timings = Timings

expansion-timings-help = One per line, such as `opening: 2w+3 gt`. Kinds: opening, opening visible, opening reset, closing, closing visible, closing reset. Units: gt, rt or s.

expansion-title = Titles show: { $title }

expansion-variant = Variant { $number }

expansion-variant-count = { $count } variants

expansion-variant-name = Variant name

expansion-volume = Volume formula

expansion-volume-help = Only if it isn't width x height x depth.

feedback-channel-unavailable = Feedback is unavailable: this channel is inaccessible.

feedback-context-dm = Submitted in a direct message.

feedback-context-personal = Sent by { $user } through a personal install.

feedback-context-server =
    Server: { $server }
    { $url }

feedback-owner-dm-failed = Your feedback was posted, but I couldn't DM the bot owner. Please contact them directly.

feedback-owner-missing = Feedback is unavailable: no bot owner is configured.

feedback-owner-unreachable = I couldn't reach the bot owner. Please contact them directly.

feedback-report =
    { $kind ->
        [bug] Bug report: { $message }
       *[suggestion] Suggestion: { $message }
    }

feedback-sent-to-owner = Sent to the bot owner. Thanks!

give-redstoner-could-not-find-the-redstoner = Could not find the redstoner role.

give-redstoner-deploy-role-controls = Deploy role controls

give-redstoner-gave-the-redstoner-role = Gave { $member } the redstoner role.

give-redstoner-in = { $reason } in { $url }

give-redstoner-redstoner-automation = Redstoner automation

give-redstoner-redstoner-role-controls = Redstoner role controls deployed.

give-redstoner-role = Role

give-redstoner-server = Server

give-redstoner-source-channel = Source channel

give-redstoner-value = { $role_mention }

give-redstoner-value-2 = { $source_channel_mention }

guided-search-add-filter = Add filter

guided-search-cancel-batch = Cancel adding filters

guided-search-change-field = Choose another field

guided-search-check-presence = Check presence

guided-search-edit-query = Type a query

guided-search-edit-text = Edit keywords

guided-search-field-placeholder = Choose fields to filter by

guided-search-field-presence = Field presence

guided-search-filter-heading = Filter by { $name }

guided-search-filter-progress = Filter by { $name } ({ $step } of { $total })

guided-search-is-not-set = Is not set

guided-search-is-set = Is set

guided-search-keywords = Keywords

guided-search-negated = Exclude matches

guided-search-no = No

guided-search-query-label = Words and filters, e.g. door width<=5

guided-search-query-title = Search query

guided-search-range-placeholder = 5, <=5, >=3 or 3..7

guided-search-remove-clause = Remove

guided-search-reset = Reset

guided-search-search-filter = Search fields

guided-search-search-options = Search sort orders

guided-search-search-values = Search { $name }

guided-search-selected-field = Set { $name } filter

guided-search-sort = Sort by

guided-search-sort-placeholder = Choose a sort order

guided-search-sorting = Sort

guided-search-use-all = Match all of these values

guided-search-use-any = Match any of these values

guided-search-value-placeholder = Choose { $name }

guided-search-yes = Yes

help-command-not-found = Command not found

help-command-unavailable = No command named `{ $needle }` is available.

help-documentation = Documentation

help-invite = Invite

help-no-commands-are-available = No commands are available.

help-no-details-provided = No details provided

help-redstone-squid-help = Redstone Squid help

help-regulations = Regulations

help-source = Source

help-the-command-to-get-help-for = The command to get help for.

idempotency-active-idempotency-encryption = The active idempotency encryption key is absent from the keyring.

idempotency-domain-idempotency-key-conflict = Idempotency key conflict

idempotency-idempotency-encryption-keys = Idempotency encryption keys must be exactly 32 bytes.

idempotency-idempotency-key-used = The idempotency key was already used for a different request.

idempotency-idempotency-retention = Idempotency retention must be at least one hour.

idempotency-request-idempotency-key = A request with this idempotency key is still in progress.

idempotency-request-in-progress = Idempotent request in progress

impersonation-closed = Session closed.

impersonation-command-build = build

impersonation-command-build-help = Open a build editor in a debugging session

impersonation-command-draft = draft

impersonation-command-draft-help = Open a draft in a debugging session

impersonation-command-inspect = inspect

impersonation-command-inspect-help = Inspect a debugging session

impersonation-command-run = run

impersonation-command-run-help = Run a slash command as the selected member

impersonation-command-start = start

impersonation-command-start-help = Start a debugging session for a guild member

impersonation-command-stop = stop

impersonation-command-stop-help = End a debugging session

impersonation-details = Target account { $target_id }. Session end { $ends }.

impersonation-file-help = Attachment to pass to the command

impersonation-group-description = Manage account debugging sessions

impersonation-group-name = impersonate

impersonation-option-build = build

impersonation-option-build-help = Build ID

impersonation-option-command = command

impersonation-option-command-help = Command and options, e.g. search query="piston door"

impersonation-option-draft = draft

impersonation-option-draft-help = Submission draft UUID

impersonation-option-member = member

impersonation-option-member-help = Member whose Squid account to use

impersonation-option-reason = reason

impersonation-option-reason-help = Reason for debugging this account

impersonation-option-session = session

impersonation-option-session-help = Debugging session UUID

impersonation-started = Debugging session { $session_id } is open for 15 minutes.

inference-candidate = Candidate { $number }: { $category }

inference-candidate-uncategorized = Candidate { $number }: choose a build kind

inference-candidates-expired = This recovery has expired. Use { $submit } to add the build yourself.

inference-candidates-heading = Inferred candidates

inference-candidates-hint = Choose a candidate. Missing facts and file assignments require review.

inference-candidates-none = No builds were found in this post. Use { $submit } to add one yourself.

inference-candidates-open = Open candidate draft

inference-candidates-open-draft = Open draft

inference-candidates-recovered = Retained inference recovered. Open a candidate to continue.

inference-candidates-retry = Retry retained inference

inference-candidates-review-finished = Marked reviewed. These candidates leave the staff inbox and expire in a week.

inference-candidates-reviewed = Mark reviewed

inference-candidates-saved = Draft saved. Review its facts and supplied files there.

inference-candidates-unread = This build-log post couldn't be read yet. Retry to read it again as you posted it.

library-add = Add to { $name }

library-bookmark = Bookmark

library-changed = Your account changed. Reopen Saved builds.

library-code = Collection ID · { $collection_id }

library-collection-empty = Nothing saved here yet.

library-collections = Collections

library-empty = No builds saved here yet.

library-entry-unavailable = No longer available

library-invalid = Enter a collection link or ID.

library-kind-creator = Creator

library-kind-record = Record

library-kind-tag = Tag

library-link = Anyone with the link

library-loading = Loading collection…

library-new = New collection

library-no-collections = You have no collections yet.

library-open-creator = Creator page

library-private = Only me

library-query-gone = That search is no longer saved. Run it again with { $search }.

library-remove = Remove from { $name }

library-save = Save build #{ $build_id }

library-saved = Bookmarks

library-searches = Saved searches

library-share = Share link

library-sharing = Who can open it?

library-tag-builds = Browse builds

library-title = Name

library-unsave = Remove bookmark

lineage-confirm = Confirm source as creator

lineage-confirmed = A creator of this variation confirmed the source.

lineage-empty = No published relatives yet.

lineage-explore = Explore lineage

lineage-offline = Source confirmation is unavailable.

lineage-open = Open build

lineage-source = Based on

lineage-title = Design lineage · #{ $identifier }

lineage-unconfirmed = Awaiting confirmation from a creator of this variation.

lineage-variations = Variations

lookup-bounded = Up to 25 matches are shown. Search by name to narrow the results.

lookup-cancel = Cancel

media-artifact-dimensions-either = Media artifact dimensions must either both be present or both be absent.

media-attachment-exceeds-processing = The attachment exceeds one or more processing limits.

media-attachment-upload-identifier = The attachment upload identifier is already in use.

media-check-attachment-type = Check the attachment type and upload it again.

media-choose-fewer-smaller = Choose fewer, smaller, or less resource-intensive attachments and try again.

media-claimed-media-job = Claimed media job metadata is invalid.

media-draft-attachment-not-found = Draft attachment not found.

media-draft-attachment-processing = Draft attachment processing is temporarily unavailable.

media-draft-attachment-upload = The draft attachment upload request is invalid.

media-errors-attachment-not-found = Attachment not found

media-errors-attachment-processing-unavailable = Attachment processing unavailable

media-errors-attachment-upload-conflict = Attachment upload conflict

media-errors-draft-changed = Draft changed

media-errors-draft-media-locked = Draft media locked

media-errors-draft-not-found = Draft not found

media-errors-export-the-file-again-and-retry-or = Export the file again and retry, or remove it from the submission.

media-errors-export-the-file-again-in-a-common = Export the file again in a common image or video format and retry.

media-errors-invalid-attachment-upload = Invalid attachment upload

media-errors-media-processing-failed = Media processing failed.

media-errors-reload-the-draft-and-choose-one-of = Reload the draft and choose one of its current attachments.

media-errors-reload-the-draft-before-trying-again = Reload the draft before trying again.

media-every-media-limit = Every media limit must be positive.

media-file-processing-failed = The media file cannot be normalized.

media-image-not-accept = Image processing does not accept a poster path.

media-job-claim-expired = The media job claim is no longer valid.

media-keep-attachment-locally = Keep the attachment locally and try uploading it again later.

media-media-artifact-byte = Media artifact byte size must be positive.

media-media-artifact-cleanup = Media artifact cleanup limit must be between 1 and { $maximum }.

media-media-artifact-dimensions = Media artifact dimensions must be positive.

media-media-attempts-positive = Media processing attempts must be positive.

media-media-batch-totals = Media batch totals cannot be negative.

media-media-changed-submission = Media cannot be changed while this submission draft is locked.

media-media-content-types = Media content types must be 1-255 printable characters without surrounding whitespace.

media-media-dimensions-positive = Media dimensions must be positive.

media-media-draft-upload = Media draft upload authorization is invalid.

media-media-duration-negative = Media duration cannot be negative.

media-media-frame-count = Media frame count cannot be negative.

media-media-frame-rate = Media frame rate must be non-negative with a positive denominator.

media-media-job-claim = Media job claim limit must be between 1 and { $maximum }.

media-media-job-heartbeat = Media job heartbeat interval must be positive.

media-media-object-keys = Media object keys must be non-empty relative paths without traversal.

media-media-processing-temporarily = Media processing is temporarily unavailable.

media-media-queue-processor = Media queue and processor limits must match.

media-media-sha-lowercase = Media SHA-256 values must be lowercase hexadecimal.

media-media-source-byte = Media source byte size must be positive.

media-media-source-cleanup = Media source cleanup limit must be between 1 and { $maximum }.

media-media-source-normalized = Media source, normalized output, and poster paths must be distinct.

media-media-upload-changed = Media upload changed while it was being staged.

media-media-upload-draft = Media upload and draft identifiers cannot be nil UUIDs.

media-media-upload-exceeds = Media upload exceeds the { $limit }-byte source limit.

media-media-upload-exists = Media upload { $upload_id } already exists with different metadata.

media-media-upload-identifiers = Media upload identifiers cannot be nil UUIDs.

media-media-uploads-empty = Media uploads cannot be empty.

media-media-uploads-staged = Media uploads must be staged as regular files.

media-normalized-artifact-dimensions = Normalized artifact dimensions and size are invalid.

media-normalized-artifact-sha = Normalized artifact SHA-256 must be lowercase hexadecimal.

media-normalized-images-png = Processed images must use a supported raster format.

media-normalized-media-object = A normalized media object is being cleaned up.

media-normalized-media-source = Normalized media source size cannot be negative.

media-normalized-object-unconfirmed = Object storage did not confirm a normalized media artifact.

media-normalized-video-poster = A normalized video must have a poster artifact.

media-normalized-videos-poster = Only normalized videos have a poster artifact.

media-queued-raw-media = The queued raw media object is inconsistent with its metadata.

media-reload-draft-upload = Reload the draft and upload the attachment again.

media-reload-uploading-attachment = Reload your drafts before uploading the attachment again.

media-report-actions-duplicate = Normalization report actions cannot contain duplicates.

media-reports-not-pixel = Normalization reports do not have pixel dimensions.

media-retry-upload-attachment = Retry the upload with a new attachment identifier.

media-submission-draft-changed = The submission draft changed while its attachment was uploading.

media-submission-draft-not-found = Submission draft not found.

media-video-format-unsupported = Processed videos must contain a supported video and JPEG thumbnail.

media-video-requires-poster = Video processing requires a poster destination.

media-visual-media-artifacts = Visual media artifacts require pixel dimensions.

message-actions-edit-build = Edit { $name }

message-actions-none = There's nothing you can do with this message. Try a poll, a build post or a starboard message.

message-actions-title = Squid actions

message-actions-view-build = View { $name }

messages-tracked-message-not-found = Tracked message not found.

minecraft-auth-account-approve-requested = This account cannot approve the requested Java identity.

minecraft-auth-challenge-awaiting-approval = The authorization challenge is awaiting approval.

minecraft-auth-challenge-exchanged = The authorization challenge was already exchanged.

minecraft-auth-challenge-expired = The authorization challenge has expired.

minecraft-auth-challenge-invalid = The authorization challenge is invalid.

minecraft-auth-fabric-pkce-proof = The Fabric PKCE proof is invalid.

minecraft-auth-installation-label-length = Installation label must contain 1 to 80 characters.

minecraft-auth-minecraft-authorization-limits = Minecraft authorization limits must be positive.

minecraft-auth-minecraft-authorization-pepper = Minecraft authorization pepper must not be empty.

minecraft-auth-minecraft-player-token = The Minecraft player token is invalid.

minecraft-auth-paper-installation-credential = The Paper installation credential is invalid.

minecraft-auth-paper-installation-unavailable = The Paper installation is unavailable.

minecraft-auth-public-sponsor-opt-in-required = Sponsor opt-in requires an enabled public server profile.

minecraft-auth-published-paper-server = A published Paper server must have its public profile enabled.

minecraft-auth-server-profile-length = Server profile { $label } must contain 1 to { $maximum } characters.

minecraft-auth-too-many-authorization = Too many authorization challenges are active.

moderation-approved-pair = Choose two different published builds in the same category.

moderation-cancel = Cancel

moderation-cancelled = Merge cancelled.

moderation-compare = Compare #{ $other }

moderation-confirm = Merge into #{ $keep }

moderation-drafts = Drafts to correct

moderation-duplicate-open = Open #{ $duplicate }

moderation-edit = Edit

moderation-empty = Nothing to review here.

moderation-inspect = Open #{ $keep }

moderation-keep = Keep #{ $keep }

moderation-limits = Unknown size limits

moderation-match = Possible match with { $ids }

moderation-media-fix = Fix attachments

moderation-merged = Merged #{ $duplicate } into #{ $keep }.

moderation-missing = One of these builds no longer exists.

moderation-open = Review

moderation-opening = No usable opening formula

moderation-pair = Compare builds

moderation-refresh = Refresh

moderation-remove = Withdraw #{ $duplicate }

moderation-size = Unknown volume

moderation-swap = Swap builds

moderation-tile = Unknown tile size

moderation-view = Open build

moderation-volume = { $reported } blocks reported, { $calculated } from dimensions

moderation-warning = Copies credits to #{ $keep }, including creator edit access. Files and history stay on each build.

moderation-web = Answer on web

navigation-build-unavailable = That build is unavailable.

navigation-draft-unavailable = That draft is unavailable.

navigation-invalid-address = Nothing matches that. Try a build name, /builds, or /account.

navigation-tab-unavailable = That account tab is unavailable.

navigation-tag-unavailable = That tag is unavailable.

notification-choose-creator = Choose a creator

notification-choose-record = Choose a record

notification-choose-tag = Choose filter tag

notification-clear-tag = Clear filter tag

notification-follow = Follow

notification-history-follow = Follow

notification-history-preferences = Change notification preferences

notification-history-read = Change read state

notification-history-unfollow = Unfollow

notification-tag-false = False

notification-tag-true = True

notification-tag-unavailable = That tag is no longer available. Choose another tag.

notifications-build = A build

notifications-build-number = Build #{ $build_id }

notifications-case-changes = Staff asked for changes to { $build }.

notifications-case-edit-approved = Edit approved: { $build }

notifications-case-edit-rejected = Edit rejected: { $build }

notifications-case-reasons = **Reasons:** { $reasons }

notifications-case-reply = **{ $author }** wrote about { $build }.

notifications-case-reply-button = Reply

notifications-case-reply-staff = Staff wrote about { $build }.

notifications-case-reply-submitter = The submitter wrote about { $build }.

notifications-channel-preferences = Open your inbox, follows, and delivery preferences

notifications-confirmed-summary = Approved: { $build }

notifications-creator-summary = New build by a creator you follow: { $build }

notifications-delivery-claim-limit = delivery claim limit must be between 1 and 100

notifications-delivery-heading = Where notifications arrive

notifications-delivery-help = Choose your delivery channels. Changes save immediately.

notifications-denied-summary = Rejected: { $build }

notifications-dm-delivery-suspended = Discord rejected a DM, so DMs are suspended until you re-enable them.

notifications-domain-invalid-tag-predicate = invalid tag predicate

notifications-domain-unsupported = unsupported { $name }: { $value }

notifications-draft-shared = You were invited to edit a build draft.

notifications-draft-shared-titled = You were invited to edit the build draft **{ $title }**.

notifications-exact-predicate-value-required = exact predicates require a value

notifications-filter-tag-value = { $name }: { $value }

notifications-filter-tagged = Tagged { $name }

notifications-filter-unknown-tag = Tag #{ $tag_id }

notifications-following-empty = Nothing followed yet. Add your first follow below.

notifications-following-heading = Your follows

notifications-following-help = Follow creators or records to hear about new builds and records.

notifications-frontier-attributed = Holder credit updated · { $performance }

notifications-frontier-displaced = Displaced { $displaced }

notifications-frontier-improved = New frontier point · { $performance }

notifications-frontier-performance = { $volume } blocks · { $speed }

notifications-frontier-restored = Now on the frontier · { $performance }

notifications-frontier-unknown-timing = { $volume } blocks · Timing unknown

notifications-frontier-unknown-volume = Volume unknown · { $speed }

notifications-inbox-empty = Your inbox is empty

notifications-inbox-empty-help = Follow creators or records in Following to get updates.

notifications-inbox-heading = Recent notifications

notifications-inbox-help = Select a notification to see details and open its build, or select several to change their read state.

notifications-invalid-exact-tag-value = invalid exact tag value

notifications-list-nonempty-strings = { $name } must be a list of non-empty strings

notifications-manage-hint = Manage with { $notifications }

notifications-match = Matches a saved search: { $build }

notifications-more-points = …and { $extra } more frontier points.

notifications-open-build = Open build

notifications-open-draft-button = Open draft

notifications-opening = Door opening

notifications-opening-examples = Try 3x3, 3-5x3 or square.

notifications-page-size = page_size must be between 1 and 100

notifications-persisted-record-filter = persisted record filter violates the notification contract

notifications-persisted-tag-predicate = persisted tag predicate violates the notification contract

notifications-presence-predicates-include = presence predicates cannot include a value

notifications-record-detail = • { $title }

notifications-record-event-others = { $event }: { $record } and others

notifications-record-filter-door-sizes = door sizes can only be combined with doors

notifications-record-filter-predicate-limit = a record filter must contain at least one predicate

notifications-record-filter-required = Choose at least one record filter.

notifications-record-filter-single-predicate = record filters may contain only one predicate per tag

notifications-record-gained = New record

notifications-record-held-by = Held by { $holder }

notifications-record-transition = { $alias } moved from { $previous } to { $current } · Records changed: { $count }

notifications-record-updated = Record updated

notifications-records-gained = New records

notifications-records-retired = No eligible builds left

notifications-records-updated = Records updated

notifications-retention-days-positive = retention_days must be positive

notifications-review-summary = Awaiting review: { $build }

notifications-saved-search = Saved search

notifications-suggestion-approved = Your suggestion about { $name } · { $approved } of { $total } approved

notifications-suggestion-rejected = Your suggestion about { $name } was declined.

notifications-summary = { $unread } unread · { $following } follows

notifications-tab-delivery = Delivery

notifications-tab-inbox = Inbox

notifications-tag-id-positive = tag_id must be positive

notifications-tag-predicate-operator = tag predicate operator must be 'present' or 'exact'

notifications-tag-predicates-objects = tag predicates must be objects

notifications-tags-list = tags must be a list

notifications-view-on-site = View on the website

open-account = Your account

open-builds = Browse builds

open-drafts = Your drafts

open-server-settings = Server settings

open-settings = Your settings

people-approve = Approve

people-approve-staff = Approve, show accounts only to staff

people-approved = Approved { $approved } of { $total } changes for **{ $name }**.

people-evidence = Their linked accounts

people-handle-match = { $owner } also has this

people-merge = Same person as

people-name = Name

people-owner-answer = Waiting for the page's owner until

people-reassign = Reassign credits

people-reassign-note = The selected credits move to this person.

people-reassign-title = Reassign credits

people-reject = Reject

people-rejected = Rejected the suggestion about **{ $name }**.

people-remove = Remove

people-review-empty = Nothing to review.

people-review-forbidden = You can no longer review these.

people-review-heading = Suggestions about creators

people-review-history = Past decisions

people-source = How they know

people-suggested = { $author } — suggested { $age }

people-suggestion = #{ $suggestion_id } — { $name }

people-suggestion-entry =
    { "*" }*{ $heading }**
    { $detail }

people-unnamed = Unnamed page

permission-add-reactions = Add Reactions

permission-channel-missing = { $place }: missing { $missing }.

permission-channel-ready = { $place }: required posting permissions are present.

permission-channel-unavailable = Access could not be checked. Confirm that the channel still exists and the bot can access it.

permission-channel-unset = No channel configured.

permission-diagnostics-heading = Discord permissions

permission-diagnostics-snapshot = Source-channel access and individual member hierarchy may impose additional restrictions.

permission-embed-links = Embed Links

permission-manage-messages = Manage Messages

permission-posting-channel = { $key } posting

permission-read-history = Read Message History

permission-redstoner-role = Redstoner role assignment

permission-revoked = You are no longer allowed to do this.

permission-role-hierarchy = Move the bot's highest role above the configured Redstoner role.

permission-role-manage = Missing Manage Roles.

permission-role-managed = Discord manages this role; the bot cannot assign it.

permission-role-ready = The bot can assign the configured role to members below its highest role.

permission-role-unavailable = The configured role or bot membership is unavailable.

permission-send-messages = Send Messages (or Send Messages in Threads)

permission-starboard = Starboard: { $name }

permission-thread-closed = { $place }: the thread is archived or locked.

permission-view-channel = View Channel

permissions-action-requirement = This action requires { $node }, but { $detail }.

permissions-add-alias-restriction = Add an alias for a restriction.

permissions-approve-creator-suggestion = Edit unclaimed creators and approve suggestions about them.

permissions-approve-pending-build = Approve pending build submissions.

permissions-approve-tag-proposal = Approve a tag proposal.

permissions-archive-channel-messages = Archive a channel's messages.

permissions-archive-tag = Archive a tag.

permissions-browse-permission = Browse the permission catalogue and your own permissions.

permissions-built-role = Built-in role

permissions-change-server-bot = Change this server's bot settings.

permissions-change-server-voting = Change this server's voting emojis and role weights.

permissions-change-starboard-configuration = Change a starboard's configuration.

permissions-change-starboard-per = Change a starboard's per-role vote weights.

permissions-change-which-emojis = Change which emojis count towards a starboard.

permissions-change-wide-settings = Change application-wide runtime settings.

permissions-changed-since-preview = Permissions changed meanwhile. Review the change again.

permissions-clear-user-public = Clear another user's public profile.

permissions-close-network-poll = Close or review a network poll you did not create.

permissions-close-server-poll = Close or review a server poll you did not create.

permissions-correct-minecraft-version = Correct a registered Minecraft version.

permissions-create-edit-global = Create and edit global permission roles.

permissions-create-edit-server = Create and edit this server's permission roles.

permissions-create-poll = Create a poll.

permissions-create-poll-carded = Create a poll carded in every server's vote channel.

permissions-create-starboard = Create a starboard.

permissions-credential-scope = This action requires { $node }, but your credential does not include that permission.

permissions-delete-every-stored = Delete every stored error report.

permissions-delete-minecraft-version = Delete an unused Minecraft version.

permissions-delete-starboard-recorded = Delete a starboard and its recorded stars.

permissions-deny-reason = an explicit deny rule blocks that permission

permissions-discord-membership-information = Discord membership information is temporarily unavailable.

permissions-discuss-submissions = Read staff notes on submissions and write to their authors as staff.

permissions-download-convert-schematics = Download or convert non-public schematics you did not upload.

permissions-edit-profile-visibility = Edit your own profile, visibility, linked identities, and merges.

permissions-edit-unsubmitted-builds = Edit builds you did not submit.

permissions-epoch-watcher-built = This watcher was built without a wake listener.

permissions-forbid-reason = an explicit forbid rule blocks that permission

permissions-grant-reason = your current permissions do not grant it

permissions-grant-revoke-permissions = Grant or revoke permissions anywhere, including global ones.

permissions-grant-revoke-server = Grant or revoke this server's permissions.

permissions-impersonate-account = Act as another account during a debugging session.

permissions-inspect-explain-user = Inspect and explain another user's permissions.

permissions-inspect-nonpublic-schematics = Inspect and render schematics that are not publicly downloadable, without receiving the file.

permissions-inspect-record-gaps = Inspect record gaps, lookups and title issues.

permissions-invalid-permission-pattern = Invalid permission pattern

permissions-list-creator-suggestions = List pending suggestions about creators.

permissions-list-pending-tag = List pending tag proposals.

permissions-measure-schematic-timing = Measure a schematic's timing.

permissions-not-valid-permission = That is not a valid permission pattern.

permissions-outside-authority = Outside your authority

permissions-post-manage-redstoner = Post and manage the Redstoner self-assign panel.

permissions-re-read-linked = Re-read your linked Minecraft name after a rename.

permissions-re-read-user = Re-read another user's linked Minecraft name.

permissions-read-account-notifications = Read your own account and notifications.

permissions-read-permission-audit = Read the permission audit log.

permissions-read-stored-error = Read a stored error report by the reference its user was shown.

permissions-rebuild-record-table = Rebuild the record table from scratch.

permissions-reclassify-build = Change a saved build's kind.

permissions-recompute-build-derived = Recompute a build's derived attributes.

permissions-recount-network-poll = Inspect and retry an incomplete final count of a network poll.

permissions-recount-starboard-reactions = Recount a starboard's reactions.

permissions-register-minecraft-version = Register a new Minecraft version.

permissions-reject-creator-suggestion = Reject suggestions about creators.

permissions-reject-pending-build = Reject pending build submissions.

permissions-reject-tag-proposal = Reject a tag proposal.

permissions-relay-account-verification = Relay account verification on another user's behalf.

permissions-report-list = Read reports against builds.

permissions-report-resolve = Resolve reports against builds.

permissions-report-submit = Report a published build.

permissions-require-all = This action requires all of these permissions:

permissions-require-any = This action requires at least one of these permissions:

permissions-resynchronise-redstoner-role = Resynchronise Redstoner role membership.

permissions-review-poll-recount = Inspect and retry an incomplete final poll count.

permissions-role-not-yours = Role is not yours to manage

permissions-run-raw-database = Run raw database and error-handling diagnostics against the live bot.

permissions-scope-reason = your credential excludes that permission

permissions-submit-build-review = Submit a build for review.

permissions-synchronise-command-tree = Synchronise the application command tree with Discord.

permissions-view-published-builds = View published builds.

permissions-view-server-bot = View this server's bot settings.

permissions-view-server-starboards = View this server's starboards.

permissions-view-unreviewed-builds = View builds that have not been reviewed yet.

permissions-view-wide-settings = View application-wide runtime settings.

permissions-vote-build-reviews = Vote on build submissions and edits. Checked in the network's home server.

permissions-vote-polls = Vote in polls.

personal-display = Display

personal-indexing = Indexing

personal-indexing-off = Off

personal-indexing-on = On

personal-language = Language for private replies

personal-settings = Personal settings

personal-time-zone = Time zone

personal-time-zone-change = Change time zone

personal-time-zone-city = City

personal-time-zone-current = Times you type are read as { $zone } time.

personal-time-zone-help = A large city in your time zone, such as Berlin. Clear to use UTC.

personal-time-zone-title = Time zone

personal-time-zone-unset = Not set. Times you type are read as UTC.

personal-title-custom = Custom selection

personal-title-default = Use catalogue default

personal-title-full = Show all restrictions

personal-title-omitted = By default, titles omit { $names }. This choice applies to private searches.

personal-title-ordinary = The catalogue currently shows all restrictions. This choice applies to private searches.

personal-titles = Catalogue titles

poll-account-switched = Your linked account changed. Run { $command } again.

poll-announce-button = Result announcement

poll-announce-channel = Post the result in

poll-announce-channel-help = Leave empty to not post it. The poll itself always shows it.

poll-announce-dm = Send me the result by DM

poll-announce-note-both = The result will be posted in { $channel } and sent to you by DM.

poll-announce-note-channel = The result will be posted in { $channel }.

poll-announce-note-dm = Only you will be sent the result, by DM.

poll-announce-note-none = The result won't be announced.

poll-announce-title = When the poll closes

poll-announce-unavailable = You can't post in the channel chosen for the result. Choose another.

poll-cancel-consequence = Voting stops and no results will be published. You can't undo this.

poll-cancel-question = Cancel this poll?

poll-cancel-unavailable = No matching scheduled poll you can cancel.

poll-cancelled-schedule = Cancelled scheduled poll #{ $cancel }.

poll-channel-permissions = I need the following permissions to run this poll: { $missing }.

poll-choice-emoji-inaccessible = I can't access { $shown }. Choose another emoji.

poll-choice-emoji-needed = Add an emoji to “{ $line }”, e.g. “🔴 Red”.

poll-choice-emoji-repeated = Each choice needs a unique emoji. { $shown } is used twice.

poll-choice-text-needed = Add a label after { $shown }.

poll-choices-count = Enter 2 to 10 choices. You entered { $count }.

poll-choices-empty = Empty choice. Check for an extra comma.

poll-choices-quote = Unmatched quotation mark. Remove it or enter one choice per line.

poll-close-consequence = Voting stops immediately. Results appear once the votes are counted. You can't undo this.

poll-close-question = Close this poll early?

poll-command-choices = 2 to 10 comma-separated choices, e.g. 🔴 Red, 🔵 Blue. Default: Yes, No.

poll-command-choices-name = choices

poll-command-denied = You can't create polls in this server.

poll-command-description = Additional details below the question. Default: none.

poll-command-description-name = description

poll-command-duration = How long voting stays open, e.g. 30m, 2h15m or 2 days. Default: 24h.

poll-command-duration-name = duration

poll-command-edit = Open a scheduled poll by ID from /polls in its original channel. Ignores other options.

poll-command-edit-name = edit

poll-command-multiple = Allow voters to select multiple choices. Default: no.

poll-command-multiple-name = multiple

poll-command-network-denied = You can't post polls to all servers.

poll-command-preview = Preview before posting. Default: yes.

poll-command-preview-name = preview

poll-command-question = The poll question. Leave blank to use the editor.

poll-command-question-name = question

poll-command-result-channel = Where to announce the result when voting closes. Default: where the poll is.

poll-command-result-channel-name = result-channel

poll-command-result-dm = Also send you the result by DM. Default: no.

poll-command-result-dm-name = result-dm

poll-command-results = Who can see votes and when. Default: live, anonymous.

poll-command-results-name = results

poll-command-start-name = starts

poll-command-start-time = Open in 2h or tomorrow 18:00 GMT+3. Uses your saved zone or UTC. Omit to open now.

poll-command-where = Where to post. Default: this channel.

poll-command-where-name = where

poll-command-winners = Number of winners. More than one allows multiple selections. Default: 1.

poll-command-winners-name = winners

poll-compose-edit = Edit

poll-compose-final = Choices can't be changed after posting.

poll-compose-multiple = Allow multiple

poll-compose-network = Posts to all servers.

poll-compose-post = Post poll

poll-compose-title = New poll

poll-compose-weights = Vote weights

poll-compose-winners = Number of winners

poll-compose-write = Write poll

poll-duration-format = Enter a duration such as `30m`, `2h15m` or `2 days`.

poll-edit-missing = Open your own scheduled poll in its original channel.

poll-failed = Failed to open

poll-final-count-pending = Voting closed. Counting votes…

poll-form-choices = Choices, one per line

poll-form-choices-example =
    🔴 Red
    🔵 Blue

poll-form-description = Description

poll-form-description-help = Supports Discord formatting.

poll-form-duration = Duration

poll-form-duration-help = 1 minute to 30 days, e.g. 30m, 2h15m or 2 days.

poll-form-optional-emoji = Enter 2 to 10 choices. Emojis are optional.

poll-form-partial-emoji = Enter 2 to 10 choices. Use a leading emoji on line { $first } and beyond.

poll-form-required-emoji = Enter 2 to 10 choices. Start each line with an emoji.

poll-form-results = Results

poll-form-title = New poll

poll-length-shortened = The description will be truncated. Shorten the poll to show it in full.

poll-length-too-long = Poll too long. Shorten the question, description or choices.

poll-list-closes = Closes { $when }

poll-list-empty = No open or recent polls. Create one with { $command }.

poll-list-ended = Closed { $when }

poll-list-open = Open

poll-list-recent = Recently closed

poll-list-server-required = Use this command in a server.

poll-list-title = Polls

poll-list-voted = ✅ Voted

poll-manage-cancelled = Poll cancelled.

poll-manage-changed = This poll has changed. Review it and try again.

poll-manage-close = Close poll

poll-manage-duration = Close in

poll-manage-duration-help = Enter a duration from now, e.g. 30m or 2h. Leave blank to keep the current deadline.

poll-manage-edit = Edit

poll-manage-edit-title = Edit poll

poll-manage-keep = Keep voting open

poll-manage-question-help = Changes are marked as edited.

poll-manage-title = Manage poll

poll-opens = Opens { $when }

poll-posted = Posting poll in { $channel }…

poll-results-hidden = Results after closing · Anonymous votes

poll-results-live-anonymous = Live results · Anonymous votes

poll-results-live-names = Live results · Public votes

poll-review-card-gone = Deleted message

poll-review-changed = This poll has changed or you no longer have permission to review it.

poll-review-counted = All votes counted. Results published for **{ $question }**.

poll-review-denied = Only staff can review polls.

poll-review-empty = No polls awaiting review.

poll-review-ended = Closed { $ended }

poll-review-interrupted = Counting was interrupted. Some votes may be missing.

poll-review-more-cards = and { $more } more

poll-review-no-votes = No votes counted.

poll-review-one = Review poll

poll-review-publish = Publish results

poll-review-publish-help = Only counted votes will be included. You can't undo this.

poll-review-publish-title = Publish incomplete results?

poll-review-published = Results published for **{ $question }**.

poll-review-reason = Reason

poll-review-reopen = Reopen voting

poll-review-reopen-help = Existing votes will be kept.

poll-review-reopen-title = Reopen voting

poll-review-reopened = Voting reopened for **{ $question }**.

poll-review-retry = Retry count

poll-review-server-required = Use this command in the poll's server.

poll-review-so-far = Votes counted

poll-review-still-unreadable = The count is still incomplete.

poll-review-title = Polls awaiting review

poll-review-void = Cancel poll

poll-review-void-help = No results will be published. You can't undo this.

poll-review-void-title = Cancel this poll?

poll-review-voided = Cancelled **{ $question }**.

poll-review-why = Some poll messages were deleted or are inaccessible.

poll-schedule-stale = This schedule has changed or already opened.

poll-scheduled = Scheduled for { $when } in { $channel }. Manage it in { $command }.

poll-setup-duration-out-of-range = Voting must last between 1 minute and 30 days.

poll-start-button = Schedule

poll-start-label = Start time

poll-start-past = Choose a start time in the future.

poll-start-preview = Opens { $when }

poll-start-time-hint = In 2h or tomorrow 18:00 GMT+3. Defaults to { $zone }. Clear to post now.

poll-start-title = When should voting open?

poll-upcoming = Scheduled

poll-upcoming-hint = Use /poll edit in the original channel to change yours, or /polls cancel with the ID.

poll-voters-continued = { $choice } (continued)

poll-voters-none = No votes to show.

poll-voters-title = Who voted

poll-voters-unnamed =
    { $unnamed ->
        [one] 1 unnamed voter
       *[other] { $unnamed } unnamed voters
    }

poll-weight-form-help = Leave blank to remove this weight.

poll-weight-form-multiplier = Multiplier

poll-weight-form-title = Vote weights

poll-where-channel = This channel

poll-where-every-server = This channel and every server's vote channel

poll-winner-limit = With { $count } choices, you can have at most { $maximum }.

poll-winner-total =
    { $count ->
        [one] 1 winner
       *[other] { $count } winners
    }

polls-cancel = Cancel a scheduled poll by ID.

polls-cancel-name = cancel

portfolio-best = Personal bests

portfolio-build = Open a build

portfolio-collaborator = Open a collaborator

portfolio-credit-bests = Best under this name

portfolio-credit-title = Credited as { $credit }

portfolio-current = Current records

portfolio-former = Former records

portfolio-history = Open record history

portfolio-own = Your portfolio

portfolio-people = Collaborators

portfolio-until = Until { $end }

random-empty = No approved builds match that search.

reactions-role-multiplier-finite = Role multiplier must be finite and greater than zero.

reason-build = Only a duplicate names another build.

reason-category = Wrong category

reason-category-guidance = Move the build to the category and restrictions it belongs in.

reason-community-vote = Community vote

reason-community-vote-guidance = Voters did not approve this build.

reason-conduct = Breaks community rules

reason-conduct-guidance = Read the community rules before submitting again.

reason-details = Wrong details

reason-details-guidance = Correct or complete the build's details.

reason-duplicate = Duplicate

reason-duplicate-guidance = This build is already in the catalogue, and its credits were kept.

reason-fields = That reason cannot point at those fields.

reason-incomplete = Incomplete details

reason-incomplete-guidance = Fill in the details listed so reviewers can check the build.

reason-measurement = Measurements need checking

reason-measurement-guidance = Measure the listed values again in game and correct them.

reason-media = Unreadable media

reason-media-guidance = Upload the images or videos again in a supported format.

reason-missing-evidence = Missing evidence

reason-missing-evidence-guidance = Add a video, a schematic or a source link that shows the build working.

reason-no-response = No response

reason-no-response-guidance = The requested changes were not made in time. You can submit the build again.

reason-not-a-build = Not a working build

reason-not-a-build-guidance = Only submit builds that exist and work.

reason-other = Other

reason-other-guidance = See the reviewer's message.

reason-other-message = Explain the reason in a message.

reason-required = Give at least one reason.

reason-rules = Not allowed

reason-rules-guidance = Read the rules before you submit again.

reason-unavailable = That reason cannot be given here.

recalculation-applied = Applied to build #{ $build_id }, revision { $revision }.

recalculation-approve = Approve changes

recalculation-choose-target = Choose a target build to review the changes.

recalculation-heading = Review recalculation

recalculation-no-target = No existing build is linked to this message.

recalculation-renew = Renew review

recalculation-renewed = Review the refreshed diff before approving.

recalculation-reviewed = Build #{ $build_id }, reviewed revision { $revision }.

recalculation-target = Build #{ $target }

record-browse-changed = Changed { $changed_at }

record-browse-empty = No published records are available.

record-browse-no-holders = No build holds this record yet.

record-browse-open-holder = Open build #{ $build_id }

record-browse-pending = Newer inputs are waiting to be checked.

record-browse-title = Records

record-browser-all = All criteria

record-frontier-beaten-by = Beaten by

record-frontier-displaced = Knocks off

record-frontier-faster = Next faster

record-frontier-fastest = Fastest on the frontier

record-frontier-fills-gap = Fills a gap. No build leaves the frontier.

record-frontier-matched = Same point

record-frontier-new = New point: { $own }

record-frontier-smaller = Next smaller

record-frontier-smallest = Smallest on the frontier

record-frontier-unknown-timing = { $fact } unknown

record-frontier-unknown-volume = Unknown volume

record-frontier-unmeasured = { $name }: { $fact } unknown. If it is { $limit } or less, this build may not belong on the frontier.

record-history-action = Record history

record-history-current = Current holders

record-history-empty = No holder history is available.

record-history-hidden = No public build is available for this period.

record-history-since = Since { $start }

record-history-unavailable = This record is unavailable.

record-holder-merge = Merge duplicate of #{ $build_id }

record-holder-take-down = Take down #{ $build_id }

record-impact-action = Check record impact

record-impact-failed = Could not compare records.

record-impact-heading = If approved

record-impact-loading = Comparing records…

record-impact-none = It wouldn't take any record.

record-impact-refreshing = Updating comparison…

record-impact-unavailable = This build is no longer pending.

record-impact-unchanged = This edit doesn't change any record.

record-impact-vote-unavailable = This review is closed or unavailable.

record-more-holders = { $remaining } more holders

record-result-back = Back

record-result-behind = Behind

record-result-choose-another = Choose a different build.

record-result-coholders = { $candidate } / Current holders

record-result-compare = Compare builds

record-result-compare-holder = Compare with #{ $build_id }

record-result-compare-other = Compare by ID

record-result-compare-target = Build #{ $build_id } records

record-result-comparing = Comparing with #{ $other_id }.

record-result-enters = Enters

record-result-holder = Holder { $name }

record-result-holder-choice = Choose a holder

record-result-holds = Holds

record-result-later = Tied, completed later

record-result-left = Leaves category

record-result-missing = Missing { $fields }

record-result-none = No matching record category.

record-result-proposed = Proposed

record-result-shares = Shares

record-result-size = Size

record-result-undecided = Undecided

record-rule-fastest = Fastest worst-case timing; earliest completion breaks a tie.

record-rule-fastest-flight = Highest speed, then lowest volume, then earliest completion.

record-rule-fastest-smallest = Lowest volume, then fastest timing, then earliest completion.

record-rule-first = Earliest known completion date.

record-rule-frontier = The frontier shows the best speed-size trade-offs, including the smallest and fastest endpoints when their other measurement is unknown.

record-rule-smallest = Lowest volume; earliest completion breaks a tie.

record-rule-smallest-fastest = Fastest timing, then lowest volume, then earliest completion.

record-rule-smallest-flight = Lowest volume, then highest speed, then earliest completion.

record-search-query-help = Name, keywords, or filters, e.g. kind:door criterion:smallest.

record-span-between = { $start } to { $end }

record-span-from = { $size } and up

record-span-high = { $size } high

record-span-more =
    { $remaining ->
        [one] { $remaining } more range
       *[other] { $remaining } more ranges
    }

record-span-no-holder = No public record-holding build

record-span-none = { $sizes }: no known door

record-span-open = Open on the website

record-span-range = { $sizes }: { $winner }

record-span-some = Some sizes

record-span-square = { $size } square

record-span-volume = , { $volume } blocks

record-span-volume-between = , { $minimum } to { $maximum } blocks

record-span-volume-from = , { $minimum } blocks and up

record-span-wide = { $size } wide

records-apply-restrictions = Apply to existing category

records-candidate-no-typed = Candidate { $build_id } has no typed category facts.

records-category-not-found-title = Record category not found

records-category-purpose = Choose restrictions, then apply them to an existing category or enter a new door size.

records-category-saved = Category saved. Records will update shortly.

records-choose-definition = Recompute a category

records-choose-restriction = Add restriction

records-confirm-restrictions = Apply restrictions

records-diagnostic-record-id = Record #{ $record_id }

records-diagnostics-failed = Could not load these diagnostics.

records-diagnostics-loading = Loading record diagnostics.

records-door-pattern-ids = Enter door pattern IDs as whole numbers.

records-errors-record-not-found = Record not found.

records-exact-category = Look up exact category

records-exact-heading = Category without a record

records-extender-patterns = Enter either pattern IDs or extender type names.

records-fixed-volume-positive = Fixed volume must be positive.

records-flight-no-size = Leave size and patterns blank for flying machines.

records-form-door = Door

records-form-downward = Downward extender

records-form-entrance = Entrance

records-form-flight = { $direction } flying machine

records-form-horizontal = Horizontal extender

records-form-skydoor = Skydoor

records-form-trapdoor = Trapdoor

records-form-upward = Upward extender

records-form-utility = Utility

records-gap-needs = Needs { $needs } on these builds:

records-gap-open-build = Open build #{ $build_id }

records-gap-summary = { $title } · needs { $needs }

records-gaps-purpose = Missing values could change who holds these records. Add them to the builds, then recompute.

records-invalid-length = Enter the positive extension length in blocks.

records-invalid-opening = Enter a positive opening such as 3x3 or 3x3x2.

records-kind-orientation = Build kind and orientation

records-maintenance-purpose = Recalculate records after fixing builds or record rules. Current-version records follow the latest catalogued release for each edition.

records-maintenance-tools = Recompute

records-metric-blocks = { NUMBER($value) } blocks

records-metric-blocks-per-tile = { NUMBER($value) } blocks per tile

records-metric-date = { DATETIME($moment, dateStyle: "medium") }

records-metric-speed = { NUMBER($value, maximumFractionDigits: 2) } b/s

records-need-pattern = Enter the pattern IDs for this category.

records-no-confirmed-build = No approved build satisfies the requested record category.

records-no-evidence-gaps = Every active record has the evidence it needs.

records-no-maintenance-actions = No maintenance actions are available.

records-no-titles-need-review = Every active record title uses known terms.

records-opening-or-length = Opening size or extender length

records-parameterized-record-restriction = Parameterized record restriction is missing a category value.

records-patterns = Pattern IDs or extender type names

records-recompute-category = Recompute category

records-recompute-queued = Queued the record for recomputation.

records-record-not-found-title = Record not found

records-refresh-done = Recomputed records.

records-remove-restriction = Remove { $label }

records-timing-variant-minimum-items = A timing variant must contain at least its primary timing method.

records-title-holders-forbidden = Only a record with holders can have tied builds or gaps.

records-titles-purpose = These record titles contain unrecognized tags. Correct the build tags, then recompute the records.

records-utility-no-size = Leave size blank for utilities.

recount-already-running = A recount is already in progress.

recount-message-has-no-starboard = No starboard counts reactions on that message.

recount-server-rate-limited = Try again in { $whole } seconds.

recount-votes-already-current = Recount complete. The totals are unchanged.

recount-votes-by-button = Button votes are recorded automatically.

recount-votes-incomplete = Some votes couldn't be verified. Try again later.

redstoner-control-bot-only = This is only available in the bot's home server.

redstoner-deploy-forbidden = You are no longer allowed to deploy Redstoner controls.

redstoner-panel-remove = I'm not a redstoner

redstoner-panel-title = Redstoner role controls

redstoner-role-earned = Hi { $member }, you received the { $role } role after reaching 15 upvotes in { $url }.

redstoner-role-not-held = You do not have the redstoner role.

redstoner-role-restored = { $member } — just kidding, here is your role back.

redstoner-role-self-removed = { $owner }, { $member } has removed their own redstoner role.

report-inbox-anonymous-reporter = someone anonymous

report-inbox-better-build =
    { $count ->
        [one] Another build should hold this, reported once
       *[other] Another build should hold this, reported { $count } times
    }

report-inbox-build = { $title }

report-inbox-change-category = Change build kind

report-inbox-dismiss = Dismiss

report-inbox-empty = No reports are waiting.

report-inbox-fixed = Mark fixed

report-inbox-holder = Held by { $holder }

report-inbox-incorrect-data =
    { $count ->
        [one] Incorrect data, reported once
       *[other] Incorrect data, reported { $count } times
    }

report-inbox-invalid =
    { $count ->
        [one] Not a real build, reported once
       *[other] Not a real build, reported { $count } times
    }

report-inbox-line = No details — { $reporter }, { $when }

report-inbox-line-category = **{ $category }** — { $reporter }, { $when }

report-inbox-line-category-note = **{ $category }**: { $note } — { $reporter }, { $when }

report-inbox-line-note = { $note } — { $reporter }, { $when }

report-inbox-more = …and { $hidden } more.

report-inbox-open-build = Open build

report-inbox-open-record = Open record

report-inbox-read-reports = Read full reports

report-inbox-record = { $title }

report-inbox-record-subtitle = { $subtitle }

report-inbox-take-down = Take down

report-inbox-take-down-reason = Reason for its maintainers

report-inbox-take-down-title = Take this build down

report-inbox-taken-down = Taken down. Its maintainers were told, and its reports are closed.

report-inbox-unknown-reporter = a member without Discord

report-inbox-wrong-category =
    { $count ->
        [one] Wrong build kind, reported once
       *[other] Wrong build kind, reported { $count } times
    }

reports-better-build-required = Say which build should hold this record.

reports-category-required = Choose the correct build kind.

reports-human-check-failed = Show that you're a person, or sign in to report.

reports-note-length = Keep the note under 2000 characters.

reports-note-required = Say what is wrong so it can be fixed.

review-corrections = Build-log edits

review-edit = Edit

review-new-build = New build

review-open-edit = Review on web

review-tab-cleanup = Cleanup

review-tab-files = Files

review-tab-member-reports = Member reports

review-tab-names = One-off tags

review-tab-people = People

review-tab-questions = Questions

review-tab-reports = Reports

review-tab-submissions = Submissions

review-tab-tags = Tags

review-versions = Version disputes

review-waits-decision = Waiting for a decision

review-waits-reply = Waiting for a reply

review-waits-unapplied = Passed, but never applied

review-waits-vote = Vote open

runtime-settings-account-required = Create your account with { $account_command } before changing runtime settings.

runtime-settings-choose = Choose a setting to change.

runtime-settings-current = Current value: { $baseline } (revision { $current_revision })

runtime-settings-invalid = Invalid setting: { $exc }

runtime-settings-no-baseline = [] · No baseline

runtime-settings-revision-positive = Revision must be positive.

runtime-settings-saved = Saved { $setting }: { $saved } (revision { $new_revision })

runtime-settings-schema =
    { $setting }: { $current } (revision { $current_revision })
    JSON value schema (default is an example):
    { $schema_json }

runtime-settings-unknown = Unknown runtime setting. Run runtime-settings to list available names.

saved-filter-limit = You can have up to 50 saved filters.

saved-filter-name-taken = You already have a saved filter with this name.

schematic-block-count-disclaimer = Read by { $analyzer }. Block count is not the Door Rules cumulative volume.

schematic-build-measured-size =
    ### Schematic for build { $id }
    { "*" }*Measured size**: { $size } (bounding volume { $volume })
    { "*" }*Non-air blocks**: { $blocks }
    { "*" }*Distinct block states**: { $states }

schematic-caption-size = { $size } blocks

schematic-conversion-maintenance = Conversion maintenance

schematic-convert-bedrock = Converting to or from Bedrock can put some blocks in the wrong state. Check the levers, repeaters, pistons and chests.

schematic-convert-format-help = litematic for Litematica; schem for WorldEdit; mcstructure for Bedrock.

schematic-convert-original = Keep original version

schematic-convert-release = Choose conversion release

schematic-convert-selected = Conversion release: { $label }

schematic-download-label = Download schematic

schematic-simulated-closing = **Simulated closing time**: { $closing }

schematic-simulated-control = **Control used**: { $x }, { $y }, { $z }

schematic-simulated-opening = **Simulated opening time**: { $opening }

schematic-video-action = Render video

schematic-video-crashed = The rendering process stopped unexpectedly. Ask an administrator to check the worker logs using this video number.

schematic-video-expired = The stored video has expired. Request a new render.

schematic-video-failure-detail = Video #{ $job_id }: { $reason }

schematic-video-internal-failure = Rendering failed. Ask an administrator to check the worker logs using this video number.

schematic-video-invalid-failure = The renderer could not process this schematic. Ask an administrator to check the worker logs using this video number.

schematic-video-no-input = No usable simulation input was selected. Specify a lever or button position, or keep the build static.

schematic-video-pending = The video is still rendering.

schematic-video-queued = Video #{ $job_id } queued. I'll attach it here when it is ready.

schematic-video-ready = Your schematic video is ready.

schematic-video-refresh = Check video

schematic-video-timeout = Rendering exceeded its time limit. Try a shorter clip or a smaller schematic.

schematic-video-too-large = This video exceeds Discord's attachment limit. Download it while signed in: { $url }

schematic-video-too-large-failure = The schematic or output exceeded the rendering limits. Try a smaller schematic or shorter clip.

schematic-video-unavailable = Video rendering is unavailable on the worker. Ask an administrator to check the video helper and FFmpeg installation.

schematic-world-format-help = Minecraft world-format number, such as 3953; this is not a database version ID.

schematic-world-format-version = World-format data version

schematics-all-rights-reserved = All rights reserved

schematics-build-no-primary = This build has no primary schematic to preview.

schematics-build-schematic-previewed = This build's schematic cannot be previewed.

schematics-claim-limit = Render claim limit must be between 1 and 32.

schematics-crop-schematic-build = Crop the schematic to the build itself and try again.

schematics-door-not-timed = Squid could not time the door with this control.

schematics-door-not-timed-action = Try another lever or button.

schematics-errors-add-an-io-input-sign-or-use = Add an @io.* input sign, or use a schematic with an interactable input.

schematics-errors-schematic-not-found = Schematic not found.

schematics-file-not-readable = The file is not a readable Minecraft schematic.

schematics-input-coordinate-gave = The input coordinate you gave is not a lever or button in this schematic.

schematics-license-credit = Anyone can use it, with credit (CC BY 4.0)

schematics-license-no-credit = Anyone can use it, no credit needed (CC0 1.0)

schematics-license-non-commercial = Non-commercial use only, with credit (CC BY-NC 4.0)

schematics-license-reserved = View and download only (All rights reserved)

schematics-max-attempts-positive = Render max_attempts must be positive.

schematics-pick-coordinates-listed = Pick one of the coordinates listed below.

schematics-pixels = Render { $axis } must be between { $minimum } and { $maximum } pixels.

schematics-public-schematic-downloads = public schematic downloads require a license and rights attestation

schematics-resource-pack-bytes = Resource-pack bytes do not match their SHA-256 digest.

schematics-resource-pack-data = Resource-pack data must be immutable bytes.

schematics-resource-packs-use = Resource packs must use { $media_type }.

schematics-rgba-channels-finite = RGBA channels must be finite numbers between 0 and 1.

schematics-rgba-channels-numbers = RGBA channels must be numbers.

schematics-rgba-four-channels-required = RGBA colours require exactly four channels.

schematics-run-command = Run the command again with one of the coordinates listed below.

schematics-schematic-engine-failed = The schematic engine failed while reading this file.

schematics-schematic-file-crashed = This schematic file already crashed the engine on this instance.

schematics-schematic-job-claim = Schematic job claim limit must be between 1 and 32.

schematics-schematic-job-cleanup = Schematic job cleanup limit must be between 1 and 500.

schematics-schematic-job-retry = Schematic job retry and retention settings must be positive.

schematics-schematic-no-input = This schematic has no input annotation and no lever or button to actuate.

schematics-schematic-not-enabled = Schematic previews are not enabled on this instance.

schematics-schematic-operation-took = The schematic operation took too long and was cancelled.

schematics-schematic-several-possible = This schematic has several possible inputs, so choosing one for you would be unsafe.

schematics-schematic-too-large = This schematic is too large to preview.

schematics-schematic-too-many = This schematic has too many blocks to preview.

schematics-schematic-unavailable = Schematic rendering is unavailable.

schematics-stored-schematic-file = The stored schematic file is missing, so it cannot be previewed.

schematics-support-unavailable = Schematic support is not available on this instance.

schematics-too-large-limit = The schematic is too large: { $measure } is { $actual }, limit is { $limit }.

schematics-too-large-process = The schematic is too large to process.

schematics-upload-litematic-schem = Upload a .litematic, .schem, .schematic, .nbt, or .mcstructure file.

schematics-zoom-positive = Render zoom must be positive.

screen-command-cancel = Cancel

screen-command-gone = That screen closed. Run the command again.

screen-command-no-matches = Nothing matches { $value }.

screen-command-pick = Select a match

search-align-increments = { $field_name } must align to increments of { $step }

search-baseline-help = Search ignores your title preference. Leave “incl. { $opposite }” out of the name you type. Add `{ $query }` for { $name }, or `NOT { $query }` for the others.

search-boolean-minimum-operands = Boolean expressions require at least two operands

search-build-load-failed = Could not load this build.

search-close-match = close spelling

search-duplicate-search-field = duplicate search field or alias: { $name }

search-embeddings-configured-embedding = The configured embedding provider did not return a vector.

search-embeddings-embedding-claim = Embedding claim limit must be between 1 and 32.

search-embeddings-embedding-max = Embedding max_attempts must be positive.

search-example-combined = Combined record titles

search-example-compact = Compact doors

search-example-dates = Completion date range

search-example-exclude = Exclude a restriction

search-example-fastest-tall-doors = All-time fastest doors at least 3 blocks tall

search-example-long-extenders = Current smallest extenders reaching at least 4 blocks

search-example-tags = Narrow builds with either tag

search-expects-boolean = { $field_name } expects a boolean

search-expects-iso-date = { $field_name } expects an ISO-8601 date or timestamp

search-expects-number = { $field_name } expects a number

search-field-expects-choice = { $field_name } expects one of { $choices }.

search-filter-contains = { $name } has “{ $shown }”

search-filter-equals = { $name } is { $shown }

search-filter-is-not-set = { $name } is not set

search-filter-is-set = { $name } is set

search-filter-keywords = Keywords: { $words }

search-filter-not = Not: { $inner }

search-filter-range = { $name } { $lower } to { $upper }

search-grouped-build-details = Build details

search-grouped-loading-build = Loading build…

search-grouped-records = Records

search-grouped-result-count =
    { $total ->
        [one] { $total } result
       *[other] { $total } results
    }

search-grouped-tied-holders = Builds sharing this record

search-match-holder = Record-holding build

search-query-incompatible-scope = This query contains filters that cannot be used in { $scope }.

search-records-indexing = Records are still being indexed.

search-reference-and = - Try a name, size and pattern together. Use `AND` to require both words, as in `glass AND door`. Filters always apply.

search-reference-build-kind = `kind:door` · { $categories }

search-reference-category-features = `orientation:trapdoor`, `type:"full seamless"`, `restriction:observerless`. Quote names with spaces.

search-reference-category-size = `door_width`, `door_height>=3`, and `door_depth` measure the opening in blocks. Use `extender_length>=4` for an extender's reach.

search-reference-credit = `creator:Steve`, `version:"Java 1.20"`

search-reference-dates-utc = `completion_at>=2025-01-01`. Also `created_at` (submitted) and `updated_at`. A date covers that whole day in UTC, so ranges include their last day.

search-reference-empty = - No results? Remove filters one at a time. Filters never reveal hidden builds.

search-reference-example-description = **{ $title }** — `{ $query }`

search-reference-example-reset = Running an example replaces your current query, type buttons and sort.

search-reference-examples = Examples

search-reference-fields = What you can search

search-reference-holder-measurements = `volume<=100 opening_time<=10gt` matches when one holder meets both limits. Times can use `gt` (game ticks), `rt` (redstone ticks) or `s` (seconds).

search-reference-intro = Type words to match titles and descriptions. Add filter lists every field and its known values, or type filters yourself, like `width<=5`.

search-reference-kind = `kind:` { $kinds }

search-reference-label-category-features = Category features

search-reference-label-category-size = Category dimensions

search-reference-label-credit = Creator and version

search-reference-label-dates = Dates

search-reference-label-holder-measurements = Record-holding build measurements

search-reference-label-kind = Kind

search-reference-label-record-type = Record criterion

search-reference-label-size = Size

search-reference-label-tags = Restrictions, patterns and tags

search-reference-label-title = Title words

search-reference-label-version-scope = Version scope

search-reference-not = - `NOT` leaves matches out: `door NOT restriction:observerless`.

search-reference-operators = - Quote phrases: `title:"vault door"`. Compare numbers and dates with `<`, `<=`, `>`, `>=` or a range like `[3 TO 5]`.

search-reference-or = - `OR` matches either side. Group with brackets: `(door OR extender) width<=5`.

search-reference-presence = - Use `volume IS SET` for a known volume or `volume IS NOT SET` for a missing one.

search-reference-record-title = `title:door`

search-reference-record-type = `criterion:` { $criteria }

search-reference-record-types = The Smallest, Fastest and First buttons match records of any selected type, together with your query.

search-reference-size = `width<=5`, `height:[3 TO 5]`, `depth`, `volume`. The whole build in blocks, not the door opening.

search-reference-sort = - Order results with Sort, not in the query.

search-reference-syntax = Combining filters

search-reference-tags = `restriction:observerless`, `pattern:"full seamless"`, `tag:`. Quote names with spaces.

search-reference-version-scope = `version_scope:` { $scopes }

search-search-numbers-finite = Search numbers must be finite

search-search-results-sorted = Search results cannot be sorted by { $field_name }.

search-sort-ascending = { $field }, smallest first

search-sort-default = Default order

search-sort-descending = { $field }, largest first

search-sort-newest = { $field }, newest first

search-sort-oldest = { $field }, oldest first

server-settings-unavailable = Open server settings in a server where Squid is installed.

settings-channel-invalid = That channel selection is invalid.

settings-diagnostics-rerun = Run checks again

settings-discord-unavailable = Discord is unavailable, so names cannot be looked up.

settings-follow-server-language = Following this server's Discord language

settings-poll-weighting-explained = Defaults for new polls. Authors can change them per poll.

settings-review-weighting-explained = Build reviews are weighted by the network's own server, so these multipliers do not apply here.

settings-role-multiplier-help = Multiplier; leave empty to remove this role's weight

settings-tab-diagnostics = Diagnostics

settings-tab-server = Server

settings-vote-multiplier-invalid = Enter a multiplier greater than zero, e.g. 1.5.

settings-voting-reset-question = Remove the emojis and role multipliers set for **{ $kind_label }**?

settings-voting-reset-title = Reset voting

showcase-tags-needs-value-short = Needs a value

showcase-tags-number-help = A number, such as 1.5.

showcase-tags-set-value = Set a tag's value…

showcase-tags-value = Value

showcase-tags-value-missing = *Needs a value*

similar-empty = No similar builds yet.

similar-title = Similar to #{ $build_id }

split-create = Create independent draft

split-details = Copy measurements and credit names into a separate draft. Add evidence and a completion date for the new build. Edit the original separately to remove anything that belongs only to the copy.

split-title = Split build #{ $identifier } · { $label }

starboard-add-emoji = Add emoji

starboard-add-weight = Add role weight

starboard-age-any = Any

starboard-age-at-least = At least { $youngest }

starboard-age-at-most = At most { $oldest }

starboard-age-between = Between { $youngest } and { $oldest }

starboard-channel-permissions-required = I need View Channel, Send Messages, and Read Message History there.

starboard-choose-destination = Where to post

starboard-choose-sources = Only take messages from these channels

starboard-chosen-channels-help = Their threads count too. Messages from these channels are posted even if the channel is private.

starboard-colour = Colour

starboard-delete-confirmation = Delete **{ $board_name }** and stop posting new messages to it?

starboard-delete-final = This cannot be undone. To stop it for a while, turn it off instead.

starboard-destination-must-be-text = That destination is not a text channel in this server.

starboard-each-post = Each post

starboard-edit = Edit

starboard-edit-emoji = Edit emoji

starboard-edit-posts = Edit posts

starboard-edit-rules = Edit rules

starboard-edit-weight = Edit role weight

starboard-emoji-adds = Adds to the score

starboard-emoji-down = takes away from the score

starboard-emoji-effect = What a reaction does

starboard-emoji-help = One emoji, such as 🌟, or a custom one like <:name:id>.

starboard-emoji-subtracts = Takes away from the score

starboard-emoji-up = adds to the score

starboard-emoji-worth = Points per reaction

starboard-every-channel = Every channel

starboard-every-channel-help = Messages from a private channel are only posted if everyone who can read the starboard can read that channel too.

starboard-history-create = Create starboard

starboard-history-edit = Edit starboard

starboard-max-age = Stop counting votes after

starboard-max-age-help = Like 7 days. Leave empty to always count votes.

starboard-message-age = Message age

starboard-min-age = Wait before votes count

starboard-min-age-help = Like 10m or 2 hours. Leave empty to count votes right away.

starboard-minimum-message-age = The minimum message age cannot exceed the maximum.

starboard-multiplier-help = 2 makes each of their reactions count twice.

starboard-name-help = Tells your starboards apart.

starboard-no-channels = None. The chosen channels were deleted.

starboard-no-emojis = No emojis, so no message can reach this starboard.

starboard-no-weights = Everyone's reaction counts the same.

starboard-none-configured = No starboards yet. A starboard reposts messages that get enough reactions, so good ones are easy to find later.

starboard-off = Off. Reactions are not counted and no new messages are posted.

starboard-post-at = Post at

starboard-post-at-help = Points a message needs. Most reactions add 1.

starboard-post-reactions =
    { NUMBER($count) ->
        [one] { NUMBER($count) } reaction
       *[other] { NUMBER($count) } reactions
    }

starboard-post-reply = Replying to [a message]({ $reply_url })

starboard-post-threshold-exceed = The post threshold must exceed the removal threshold.

starboard-posts-to = Posts to

starboard-reads-from = Takes messages from

starboard-remove = Remove

starboard-remove-at = Remove at

starboard-remove-at-help = A posted message is taken down at this many points or fewer.

starboard-rename = Rename

starboard-rename-title = Rename starboard

starboard-role = Role

starboard-row =
    { NUMBER($required, maximumSignificantDigits: 6) ->
        [one] **{ $name }** · posts to { $channel } at { NUMBER($required, maximumSignificantDigits: 6) } point
       *[other] **{ $name }** · posts to { $channel } at { NUMBER($required, maximumSignificantDigits: 6) } points
    }

starboard-row-off = off

starboard-score =
    { NUMBER($required, maximumSignificantDigits: 6) ->
        [one] { NUMBER($required, maximumSignificantDigits: 6) } point
       *[other] { NUMBER($required, maximumSignificantDigits: 6) } points
    }

starboard-score-emoji = Score emoji

starboard-score-emoji-help = Shown next to the score.

starboard-score-or-less =
    { NUMBER($removed, maximumSignificantDigits: 6) ->
        [one] { NUMBER($removed, maximumSignificantDigits: 6) } point or fewer
       *[other] { NUMBER($removed, maximumSignificantDigits: 6) } points or fewer
    }

starboard-starboard-colour-valid = Starboard colour must be a valid RGB value.

starboard-starboard-display-emoji = Starboard display emoji cannot be empty.

starboard-starboard-emoji-empty = Starboard emoji cannot be empty.

starboard-starboard-emoji-multiplier = Starboard emoji multiplier must be finite and greater than zero.

starboard-starboard-emoji-position = Starboard emoji position cannot be negative.

starboard-starboard-emojis-unique = Starboard emojis must be unique.

starboard-starboard-message-ages = Starboard message ages cannot be negative.

starboard-starboard-name-empty = Starboard name cannot be empty.

starboard-starboard-thresholds-finite = Starboard thresholds must be finite.

starboard-switch-attachments = Shows images and files

starboard-switch-bots = Messages from bots count

starboard-switch-deletes = Goes away when the original is deleted

starboard-switch-edits = Updates when the original is edited

starboard-switch-image = Only messages with an image count

starboard-switch-jump = Links to the original message

starboard-switch-ping = Mentions the author

starboard-switch-react-down = Starts with the emojis that take away from it

starboard-switch-react-up = Starts with the emojis that add to the score

starboard-switch-remove-invalid = Reactions that don't count are removed

starboard-switch-reply = Links the message it replies to

starboard-switch-self-vote = Authors can vote for their own messages

starboard-tab-channels = Channels

starboard-tab-posts = Posts

starboard-tab-rules = Rules

starboard-turn-off = Turn off

starboard-turn-on = Turn on

starboard-unknown-role = Deleted role

starboard-use-every-channel = Use every channel

starboard-votes = Votes

starboard-weights-help = Someone with several of these roles uses the highest multiplier.

stars-another = Another one

stars-empty = No messages here yet. React to a good one to help it get here.

stars-hidden-message = Message that can't be shown

stars-no-boards = This server has no starboard you can read here.

stars-nothing-to-draw = There are no messages to pick from yet.

stars-open-post = Starboard post

stars-period-all = All time

stars-period-month = Past month

stars-period-week = Past week

stars-period-year = Past year

stars-random = Random

stars-random-title = Random starred message

stars-title = Top starred messages

stars-unavailable = I can't show this message here, but its starboard post is still up.

submissions-application-forms-build-depth = Build depth

submissions-application-forms-build-height = Build height

submissions-application-forms-build-width = Build width

submissions-application-forms-cc = CC0 1.0

submissions-application-forms-cc-by = CC BY 4.0

submissions-application-forms-closing-time = Closing time

submissions-application-forms-description = Description

submissions-application-forms-display-name = Build name

submissions-application-forms-door = Door

submissions-application-forms-door-orientation = Door type

submissions-application-forms-entrance = Entrance

submissions-application-forms-extender = Extender

submissions-application-forms-extender-movement = Extender size and direction

submissions-application-forms-extension-length = Extension length

submissions-application-forms-extension-time = Extension time

submissions-application-forms-flying-machine = Flying machine

submissions-application-forms-horizontal = Horizontal

submissions-application-forms-known-patterns = Patterns

submissions-application-forms-known-restrictions = Restrictions

submissions-application-forms-mechanism-patterns = Patterns

submissions-application-forms-movement-orientation = Direction

submissions-application-forms-opening-time = Opening time

submissions-application-forms-other = Other

submissions-application-forms-retraction-time = Retraction time

submissions-application-forms-skydoor = Skydoor

submissions-application-forms-trapdoor = Trapdoor

submissions-application-forms-utility = Utility

submissions-application-forms-vertical-downward = Vertical downward

submissions-application-forms-vertical-upward = Vertical upward

submissions-attachment-upload-authority = The draft attachment upload authority is no longer available.

submissions-attention-retention-positive = finalization attention retention must be positive

submissions-base-revision-negative = base_revision cannot be negative

submissions-before-submitting = Before you submit

submissions-category-blank-label = category { $category } has a blank label

submissions-category-duplicates-common = category { $category_code } duplicates common fields: { $fields }

submissions-cc-by-nc = CC BY-NC 4.0

submissions-choice-characters-without = choice values must be 1-120 characters without surrounding whitespace

submissions-choice-labels-blank = choice labels cannot be blank

submissions-choice-options-required = choice field { $field_id } requires options

submissions-choice-value-type = choice value types must be text, numeric, boolean, or absent

submissions-claim-limit = finalization claim limit must be between 1 and { $maximum }

submissions-claimed-finalization-metadata-invalid = claimed submission finalization metadata is invalid

submissions-clear-opening-depth = Entrance depth

submissions-clear-opening-height = Entrance height

submissions-clear-opening-width = Entrance width

submissions-client-instance-id = client_instance_id has an invalid format

submissions-closing-reset-time = Closing reset time

submissions-closing-reset-time-approximate = Closing reset time is approximate

submissions-closing-time-approximate = Closing time is approximate

submissions-completion-date-context = Completion date

submissions-completion-date-help = A year, month or day, such as 2019, 2019-03 or 2019-03-14.

submissions-completion-evidence = Completion evidence

submissions-completion-evidence-help = Such as the video or message it was first shown in.

submissions-completion-note = Earlier note on when it was finished

submissions-completion-note-help = Giving the date above replaces this note.

submissions-credit-minecraft-server = Credit the Minecraft server this submission came from

submissions-credits = Credits

submissions-dimensions-approximate = Dimensions are approximate

submissions-door-depth = Door depth

submissions-door-expansion = Other sizes

submissions-door-expansion-help = For a design that can be built wider, taller or deeper than your schematic.

submissions-door-form = Sizes

submissions-door-form-expandable = Expandable

submissions-door-form-fixed = One size

submissions-door-form-help = An expandable door gets bigger by adding layers. A tileable door is separate copies side by side, each with its own input.

submissions-door-form-tileable = Tileable

submissions-door-height = Door height

submissions-door-tile = One tile

submissions-door-type-opening = Door type and size

submissions-door-width = Door width

submissions-draft-account-required = No linked account was found for this request.

submissions-draft-answers-exceed = The draft answers exceed the retained data limit.

submissions-draft-attachment-upload = Draft attachment upload authority is invalid.

submissions-draft-capacity-positive = draft capacity must be positive

submissions-draft-change-duplicate-field = a draft change may mutate each field at most once

submissions-draft-change-keys = draft change keys must be 8-255 visible ASCII characters

submissions-draft-changes-exceed = draft changes cannot exceed { $limit } operations

submissions-draft-expiry-limit = draft expiry limit must be between 1 and 1000

submissions-draft-json-compatible = draft values must be JSON-compatible

submissions-draft-json-cycle-invalid = draft JSON values cannot contain cycles or shared containers

submissions-draft-json-exceed = draft JSON values exceed the retained byte limit

submissions-draft-json-integers = draft JSON integers are too large

submissions-draft-json-nested = draft JSON values are nested too deeply

submissions-draft-json-numbers = draft JSON numbers must be finite

submissions-draft-json-object = draft JSON object keys must be strings

submissions-draft-operation-required = draft changes require at least one operation

submissions-draft-owner-required = Only the account that owns this draft can perform this action.

submissions-draft-page-size = Draft page size must be between 1 and 50.

submissions-draft-retention-positive = draft retention must be positive

submissions-draft-staff-unconfigured = Staff access to submission drafts is not configured for this service. Contact the service operator.

submissions-earlier-version = Earlier version

submissions-earlier-version-help = The published build this one improves on, if any.

submissions-enter-game-ticks = Include a unit: 30gt, 15rt, or 1.5s.

submissions-exact-source-minecraft = Minecraft version

submissions-extension-reset-time-approximate = Extension reset time is approximate

submissions-extension-time-approximate = Extension time is approximate

submissions-external-links = External links

submissions-field-apply = field { $field_id } must apply to at least one origin

submissions-field-blank-label = field { $field_id } has a blank label

submissions-field-inline-dynamic = field { $field_id } cannot have inline and dynamic options

submissions-field-name-format = { $label } must start with a letter and contain only lowercase letters, digits, or underscores

submissions-field-not-string = validated field { $field_id } is not a string

submissions-field-purpose = field { $field_id } must apply to at least one purpose

submissions-finalization-job-missing = processing draft has no active finalization job

submissions-finalization-result-missing = submitted draft has no retained finalization result

submissions-finalized-build-identity = finalized build identity is invalid

submissions-flight = Movement

submissions-form-revision-protocol = form revision and protocol bounds must be positive and ordered

submissions-i-permission-publish = I have permission to publish this schematic here on these terms.

submissions-invalid-draft-field-id = invalid draft field ID: { $field_id }

submissions-invalid-submission-attention = invalid submission attention field ID: { $field_id }

submissions-iteration-note = What changed since then

submissions-json-contain-too = draft JSON values contain too many nodes

submissions-keys-stable-lowercase = { $label } keys must be stable lowercase identifiers

submissions-keys-unique = { $label } keys must be unique

submissions-links = Links

submissions-links-help = Videos, pictures and world downloads hosted elsewhere.

submissions-min-items-exceed = min_items cannot exceed max_items

submissions-min-length-exceed = min_length cannot exceed max_length

submissions-minecraft-compatibility = Minecraft version

submissions-minimum-exceed-maximum = minimum cannot exceed maximum

submissions-movement-modes = Movements

submissions-movement-modes-help = Every way the machine can keep moving. Attach a schematic, which every flying machine needs, and Squid fills this in if it can fly it.

submissions-name-and-credits = Name and credits

submissions-name-shown = Shown next to the title generated from the build's details.

submissions-negative = { $name } cannot be negative

submissions-normalized-media-upload = normalized media upload identifiers must be unique

submissions-normalized-submission-origin = normalized submission origin is invalid

submissions-normalized-submission-schema = normalized submission schema origin is invalid

submissions-not-string-list = validated field { $field_id } is not a string list

submissions-opening-reset-time = Opening reset time

submissions-opening-reset-time-approximate = Opening reset time is approximate

submissions-opening-time-approximate = Opening time is approximate

submissions-operation-ids-unique = operation IDs must be unique within a draft change

submissions-option-revisions-positive = option revisions must be positive

submissions-optional-default-timing = Timings

submissions-overall-size = Overall size

submissions-owner-account-id = owner_account_id must be positive

submissions-paper-installation-only = Only Paper submissions may retain an installation ID.

submissions-paper-installation-origin-required = Paper drafts require server-derived installation identity.

submissions-paper-may-retain = Only Paper drafts may retain an installation ID.

submissions-propose-animation-restrictions = Other animation restrictions

submissions-propose-component-restrictions = Other component restrictions

submissions-propose-missing-patterns = Other patterns

submissions-propose-missing-restrictions = Other restrictions

submissions-propose-wiring-restrictions = Other wiring restrictions

submissions-public-schematic-license = Schematic license

submissions-public-schematic-rights-required = public schematics require a license and rights attestation

submissions-ready-schematic-assessment = only a ready schematic assessment may expose an artifact ID

submissions-rejected-build-submission = rejected build submission requires at least one issue

submissions-rejected-preparation-requirement = rejected submission preparation requires at least one issue

submissions-repeatable-field-use = repeatable field { $field_id } must use string_list values

submissions-reported-volume = Volume

submissions-reported-volume-approximate = Volume is approximate

submissions-restrictions-tags = Restrictions and tags

submissions-retraction-reset-time-approximate = Retraction reset time is approximate

submissions-retraction-time-approximate = Retraction time is approximate

submissions-retry-retention-limits = finalization retry and retention limits must be positive

submissions-reviewer-schematics-carry = reviewer-only schematics cannot carry a public distribution grant

submissions-schema-id-stable = schema_id must be a stable lowercase identifier

submissions-schema-revision-positive = schema_revision must be positive and revision cannot be negative

submissions-schematic-license-help = All rights reserved: people can view and download it here, but not share or change it.

submissions-schematic-public-download = View and download it

submissions-schematic-public-view = View it in 3D, but not download it

submissions-schematic-reviewer-only = Only see a picture; staff get the file

submissions-schematic-sharing = What people can do with the schematic

submissions-schematic-sharing-help = Viewing in 3D offers no download, but someone determined could still copy the file.

submissions-section-blank-title = section { $section_id } has a blank title

submissions-source-version-help = The version the schematic or world capture was exported from.

submissions-sponsor-installation-match-required = Sponsor attribution requires a matching Paper installation projection.

submissions-staged-attachment-unavailable = The staged attachment is no longer available.

submissions-state-edited = drafts in { $current_status } state cannot be edited

submissions-submission-retain-sponsor = A submission cannot retain a sponsor projection when attribution was not requested.

submissions-suggestions-unofficial = Not in the list? Add them here, one per line. Staff review new ones.

submissions-tested-server = Tested on server

submissions-tile-closing-time = Closing time of one tile

submissions-tile-depth = Build depth of one tile

submissions-tile-height = Build height of one tile

submissions-tile-opening-depth = Door depth of one tile

submissions-tile-opening-height = Door height of one tile

submissions-tile-opening-time = Opening time of one tile

submissions-tile-opening-width = Door width of one tile

submissions-tile-volume = Volume of one tile

submissions-tile-volume-help = Only if it isn't width times height times depth.

submissions-tile-width = Build width of one tile

submissions-timing-convention = Timing convention

submissions-timing-mid = New or mid terms

submissions-timing-newest = Newest terms

submissions-timing-oldest = Oldest terms

submissions-unique = { $label } must be unique

submissions-unknown-submission-category = unknown submission category: { $category }

submissions-unset-operations-carry = unset operations cannot carry a value

submissions-validated-field-not = validated field { $field_id } is not a boolean

submissions-verified-artifact-identifiers = verified artifact identifiers cannot be nil UUIDs

submissions-versions = Minecraft version

submissions-view-only-schematic-rights = view-only schematics require a rights attestation and take no license

submissions-visible-closing-time = Visible closing time

submissions-visible-closing-time-approximate = Visible closing time is approximate

submissions-visible-opening-time = Visible opening time

submissions-visible-opening-time-approximate = Visible opening time is approximate

submit-another-attachment-help = Another schematic, image, or video.

submit-attachment-types-help = Your schematic, an image, or a video.

submit-author-indexing-off = Automatic indexing is off

submit-author-indexing-required = The author of this message ({ $user_mention }) has automatic indexing turned off. They can enable it before this build can be ingested.

submit-build-log-channel-required = Builds are only read out of messages posted in a build log channel.

submit-build-size-format = Write it as width x height x depth, such as `5x7x4`.

submit-category-help = The kind of build to submit.

submit-check-minecraft-version = Check the Minecraft version

submit-choose-known-edition-release = Enter Java, Bedrock, or a release from the catalogue.

submit-comma-separated-examples-help = Restrictions, comma separated, e.g. `seamless, observerless`.

submit-confirmed-version-prompt = Minecraft edition or release, e.g. Bedrock or Java 1.21.4.

submit-credit-reference-prompt = Credits, comma separated: Name, discord:@user, java:IGN, bedrock:Name.

submit-door-dimensions-help = Door size as width x height x depth, e.g. `2x2x1`. Depth is optional.

submit-door-options-only = Door size and orientation can only be supplied for doors.

submit-door-size-format = Write it as width x height x depth, such as `2x2x1` or `2x2`.

submit-inapplicable-options = Options do not apply

submit-kind-heading = What are you submitting?

submit-kind-opened = Draft created. Reopen it from the Builds tab of { $account }.

submit-name-help = An optional name for the build.

submit-pattern-options-only = Patterns can only be supplied for doors and extenders.

submit-pattern-type-examples-help = Patterns, comma separated, e.g. `full lamp, funnel`.

submit-staff-notes-prompt = A short description of the build.

subscription-query-length = Use a search between 1 and 400 characters.

suggestions-duplicate-suggestion-source = duplicate suggestion source: { $source_id }

suggestions-enumerated = { $source_id } cannot be enumerated

suggestions-invalid-suggestion-source = invalid suggestion source id: { $source_id }

suggestions-no-such-suggestion = No such suggestion source.

suggestions-person-builds =
    { $count ->
        [one] { $count } build
       *[other] { $count } builds
    }

suggestions-required-node-set = { $source_id }: required_node must be set exactly when visibility is requires_node

suggestions-unknown-suggestion-source = Unknown suggestion source

sync-claim-limit-between = claim limit must be between 1 and 100

sync-max-attempts-positive = max_attempts must be positive

tag-review-about =
    { $kind ->
        [restriction] Restriction
        [pattern] Pattern
       *[showcase] Community tag
    } · { $count ->
        [0] no builds
        [one] 1 build
       *[other] { $count } builds
    }

tag-review-approve = Approve as a new tag

tag-review-approved = Approved **{ $name }**.

tag-review-choose = Change to another tag…

tag-review-confirm-approve = Add **{ $name }** to the public tags?

tag-review-confirm-remove =
    { NUMBER($count) ->
        [0] Reject the proposed tag **{ $name }**?
        [one] Remove **{ $name }** from { NUMBER($count) } build?
       *[other] Remove **{ $name }** from { NUMBER($count) } builds?
    }

tag-review-empty = No tag names are waiting.

tag-review-failed = { $outcome } These builds could not change, such as for an edition conflict: { $builds }

tag-review-final = This cannot be undone here.

tag-review-help = Changing the name to a tag gives its builds that tag instead. Each build gets an edit in its history.

tag-review-mapped = Changed **{ $name }** to **{ $tag }**.

tag-review-open-build = Open #{ $build_id }

tag-review-pick = Choose the official tag

tag-review-pick-confirm = Change to this tag

tag-review-reject = Reject

tag-review-remove = Remove from builds

tag-review-remove-confirm = Remove

tag-review-remove-title = Remove tag name

tag-review-removed = Removed **{ $name }**.

tag-review-suggestion = Change to { $tag }

tags-alias-already-exists = That alias is already on this restriction.

tags-all-editions = All editions

tags-archive-confirm = Archive **{ $tag_name }**?

tags-archive-title = Archive tag

tags-does-not-accept-value = { $display_name } does not accept a value.

tags-errors-tag-not-found = Tag not found.

tags-expects-finite-number = { $display_name } expects a finite number.

tags-expects-number-canonical = { $display_name } expects a number in its canonical unit.

tags-expects-true-false = { $display_name } expects true or false.

tags-history-alias = Add restriction alias

tags-history-proposal = Request measurement

tags-names-start-letter = query names must start with a letter and contain only lowercase letters, digits, or underscores

tags-public-catalogue-warning = This changes the public tag catalogue and cannot be undone here.

tags-query-name-built-in = Search already has a { $name } field. Choose another query field.

tags-requires-value = { $display_name } requires a { $value_type } value.

tags-review-names = Review tag names

tags-tag-name-length = Tag names must contain between 1 and 80 characters.

tags-tag-not-found-title = Tag not found

tags-workspace-heading = Tags

tags-workspace-help = Restrictions and patterns are official. Community tags describe a build. To add or create tags, open a build and choose **Edit**.

tile-build-size = Build size

tile-closing = Closes in

tile-door-size = Door size

tile-opening = Opens in

tile-volume = { $blocks } blocks

time-clocks-change = The clocks change at that time. Pick another, or add an offset such as GMT+1.

time-invalid = Enter a time such as “in 2h”, “tomorrow 18:00” or “2027-01-05 18:00 GMT+1”.

time-zone-abbreviation = “{ $text }” isn't exact. Use a city such as { $city } or an offset such as GMT+1.

time-zone-offset-saved = Use a city such as Berlin. Offsets are wrong for part of the year.

time-zone-unknown = Unknown time zone “{ $text }”. Use a city such as Berlin or an offset such as GMT+1.

ui-chrome-approve = Approve

ui-chrome-approved-count = Approved: { $count }/{ $total }

ui-chrome-approximate-total-footer = { $first }–{ $last } of ~{ $total }

ui-chrome-changed-elsewhere = Someone else changed this while you were working. Try again.

ui-chrome-continue = Continue

ui-chrome-end-of-entries = No more entries in this direction.

ui-chrome-entry-removed = Could not find that item.

ui-chrome-full = Full

ui-chrome-jump-to-page = Jump to a page

ui-chrome-load-failed = Could not load entries.

ui-chrome-loading = Loading…

ui-chrome-newer = Newer

ui-chrome-no-entries = No entries

ui-chrome-not-yours = These controls belong to someone else.

ui-chrome-older = Older

ui-chrome-page-option = Page { $page }

ui-chrome-range-footer = { $first }–{ $last }

ui-chrome-redo = Redo

ui-chrome-screen-closed = This screen has closed.

ui-chrome-slot-capacity = { $count }/{ $capacity }

ui-chrome-slot-count = { $count }

ui-chrome-step-progress = Step { $step } of { $steps }

ui-chrome-total-range-footer = { $first }–{ $last } of { $total }

ui-chrome-undo = Undo

ui-chrome-waitlist = Waitlist

ui-chrome-withdraw = Withdraw

ui-control-unavailable = This control is no longer available.

ui-form-color-format = Enter a color such as #3498DB.

ui-form-date-format = Enter a date as YYYY-MM-DD.

ui-form-date-maximum = Enter a date on or before { $value }.

ui-form-date-minimum = Enter a date on or after { $value }.

ui-form-datetime-format = Enter a date and time as YYYY-MM-DD HH:MM.

ui-form-datetime-maximum = Enter a date and time on or before { $value }.

ui-form-datetime-minimum = Enter a date and time on or after { $value }.

ui-form-duration-format = Enter a duration such as 30m, 12h, or 7d.

ui-form-duration-maximum =
    { NUMBER($maximum) ->
        [one] Enter a duration no longer than { NUMBER($maximum) } second.
       *[other] Enter a duration no longer than { NUMBER($maximum) } seconds.
    }

ui-form-duration-minimum =
    { NUMBER($minimum) ->
        [one] Enter a duration of at least { NUMBER($minimum) } second.
       *[other] Enter a duration of at least { NUMBER($minimum) } seconds.
    }

ui-form-integer-format = Enter a whole number.

ui-form-invalid-boolean = Choose yes or no.

ui-form-invalid-choice = Choose one of the available options.

ui-form-invalid-choices = Choose only from the available options.

ui-form-number-finite = Enter a finite number.

ui-form-number-format = Enter a number.

ui-form-number-maximum = Enter a value no greater than { $maximum }.

ui-form-number-minimum = Enter a value of at least { $minimum }.

ui-form-required = This field is required.

ui-form-scale-integer = Choose a whole number from { $minimum } to { $maximum }.

ui-form-scale-range = Choose a value from { $minimum } to { $maximum }.

ui-form-text-maximum =
    { NUMBER($maximum) ->
        [one] Enter no more than { NUMBER($maximum) } character.
       *[other] Enter no more than { NUMBER($maximum) } characters.
    }

ui-form-text-minimum =
    { NUMBER($minimum) ->
        [one] Enter at least { NUMBER($minimum) } character.
       *[other] Enter at least { NUMBER($minimum) } characters.
    }

ui-form-time-ambiguous = This local time occurs twice in the selected timezone. Enter a date and time with an explicit UTC offset.

ui-form-time-format = Enter a time as HH:MM.

ui-form-time-maximum = Enter a time at or before { $value }.

ui-form-time-minimum = Enter a time at or after { $value }.

ui-form-time-nonexistent = This local time does not exist in the selected timezone.

ui-form-timezone-offset-mismatch = The UTC offset does not match this local time in the selected timezone.

ui-form-upload-maximum =
    { NUMBER($maximum) ->
        [one] Upload no more than { NUMBER($maximum) } file.
       *[other] Upload no more than { NUMBER($maximum) } files.
    }

ui-form-upload-minimum =
    { NUMBER($minimum) ->
        [one] Upload at least { NUMBER($minimum) } file.
       *[other] Upload at least { NUMBER($minimum) } files.
    }

ui-items-per-page = Items per page

ui-page-jump-number = Page number

ui-page-jump-range = Enter a page from 1 to { $pages }.

ui-page-jump-unavailable = This pager is no longer available.

ui-tally-option = { $label } — { NUMBER($count) }

ui-tally-voters =
    { NUMBER($count) ->
        [one] { NUMBER($count) } voter
       *[other] { NUMBER($count) } voters
    }

variation-created-account = Draft created. Reopen it from the Builds tab of { $account }.

variation-describe = Describe your changes

variation-details = Review the copied measurements and credits in your new draft. Add your own evidence and completion date.

variation-draft = Based on #{ $predecessor } · { $note }

variation-note = What changed from the original?

variation-title = Variation of #{ $identifier } · { $label }

variation-unavailable = Variations are unavailable.

verify-creator-page-hidden = This creator has hidden their page.

versions-entry-exists = That Minecraft version is already in the catalogue.

versions-entry-in-use = Builds or records still use that Minecraft version. Correct it instead of deleting it.

versions-entry-not-found = That Minecraft version is not in the catalogue.

versions-errors-entry-exists = Version already exists

versions-errors-entry-in-use = Version in use

versions-minecraft-version-catalog = The Minecraft version catalog is empty.

versions-minecraft-version-invalid = The Minecraft version is invalid.

versions-record-alias-edition-conflict = Move this release's record aliases before changing its edition.

versions-use-supported-minecraft = Use a supported Minecraft version format and try again.

video-activation-outside-clip = Every activation must be before the end of the clip. Increase the duration or remove late activations.

video-activation-position = Tick { $tick }: { $position }

video-add-activation = Add activation

video-automatic-input = Automatic input

video-cancel = Cancel

video-coordinate-help = Leave all coordinates blank for automatic input detection.

video-coordinates-required = Enter all three coordinates, or leave all three blank.

video-detected-inputs = Detected input positions

video-editor-title = Video recipe

video-no-automatic-activation = Every activation already has a position. Add one with blank coordinates, then choose this input again.

video-no-candidates = No detected input positions are available.

video-orbit = Camera orbit in degrees

video-remove-activation = Remove activation

video-render = Render video

video-seconds = Duration in seconds

video-select-detected = Choose a detected input below to replace automatic activations.

video-settings = Clip settings

video-simulate = Simulate the circuit

video-tick = Tick (20 ticks per second)

video-too-many-activations = A video can contain at most 16 activations.

video-use-input = Use this input

vocabulary-build-kind-door = Door

vocabulary-build-kind-entrance = Entrance

vocabulary-build-kind-extender = Piston extender

vocabulary-build-kind-flying-machine = Flying machine

vocabulary-build-kind-other = Other

vocabulary-build-kind-utility = Utility

vocabulary-build-status-approved = Approved

vocabulary-build-status-pending = Pending

vocabulary-build-status-rejected = Rejected

vocabulary-credit-role-contributor = Contributor

vocabulary-credit-role-creator = Creator

vocabulary-credit-role-designer = Designer

vocabulary-credit-role-layout = Layout

vocabulary-criterion-fastest = Fastest

vocabulary-criterion-fastest-smallest = Fastest Smallest

vocabulary-criterion-first = First

vocabulary-criterion-frontier = Speed-Size Frontier

vocabulary-criterion-smallest = Smallest

vocabulary-criterion-smallest-fastest = Smallest Fastest

vocabulary-door-orientation-door = Door

vocabulary-door-orientation-skydoor = Skydoor

vocabulary-door-orientation-trapdoor = Trapdoor

vocabulary-extender-direction-downward = Downward

vocabulary-extender-direction-horizontal = Horizontal

vocabulary-extender-direction-upward = Upward

vocabulary-flight-diagonal = Diagonal

vocabulary-flight-diagonal-2-way = 2-way Diagonal

vocabulary-flight-downward = Downward

vocabulary-flight-horizontal = Horizontal

vocabulary-flight-horizontal-2-way = 2-way Horizontal

vocabulary-flight-horizontal-4-way = 4-way Horizontal

vocabulary-flight-upward = Upward

vocabulary-flight-vertical-2-way = 2-way Vertical

vocabulary-opening-shape-square = Square

vocabulary-opening-shape-tall = Tall

vocabulary-opening-shape-wide = Wide

vocabulary-pattern-group-door-block-arrangement = Door block arrangement

vocabulary-pattern-group-door-block-composition = Door block material

vocabulary-pattern-group-hallway-arrangement = Hallway shape

vocabulary-pattern-group-hallway-composition = Hallway material

vocabulary-pattern-group-modifier = Modifiers

vocabulary-record-fact-closing = Closing time

vocabulary-record-fact-closing-reset = Closing reset time

vocabulary-record-fact-closing-visible = Visible closing time

vocabulary-record-fact-completion = Completion date

vocabulary-record-fact-extension = Extension time

vocabulary-record-fact-extension-reset = Extension reset time

vocabulary-record-fact-opening = Opening time

vocabulary-record-fact-opening-reset = Opening reset time

vocabulary-record-fact-opening-visible = Visible opening time

vocabulary-record-fact-retraction = Retraction time

vocabulary-record-fact-retraction-reset = Retraction reset time

vocabulary-record-fact-speed = Speed

vocabulary-record-fact-volume = Volume

vocabulary-record-state-current = Current

vocabulary-record-state-retired = Retired

vocabulary-restriction-type-animated = Animation

vocabulary-restriction-type-component = Components

vocabulary-restriction-type-miscellaneous = Miscellaneous

vocabulary-restriction-type-wiring-placement = Wiring placement

vocabulary-search-field-created-at = Submitted

vocabulary-search-field-creator = Creator

vocabulary-search-field-criterion = Record criterion

vocabulary-search-field-depth = Depth

vocabulary-search-field-description = Description

vocabulary-search-field-description-closing-reset-time = Ticks after closing until the door accepts input again.

vocabulary-search-field-description-closing-time = Ticks from input until the door is closed.

vocabulary-search-field-description-completion-at = When the creators finished the build.

vocabulary-search-field-description-created-at = When the build was submitted.

vocabulary-search-field-description-creator = A credited creator's name or public creator ID.

vocabulary-search-field-description-criterion = What the record measures, such as fastest or smallest.

vocabulary-search-field-description-depth = The build's depth in blocks.

vocabulary-search-field-description-description = Words in the build's description.

vocabulary-search-field-description-door-depth = The depth of the doorway in blocks.

vocabulary-search-field-description-door-height = The height of the doorway in blocks.

vocabulary-search-field-description-door-width = The width of the doorway in blocks.

vocabulary-search-field-description-extender-length = How many blocks the extender reaches.

vocabulary-search-field-description-extension-reset-time = Ticks after extending until the extender accepts input again.

vocabulary-search-field-description-extension-time = Ticks from input until the extender is extended.

vocabulary-search-field-description-former-holder = The ID of a build that used to hold the record.

vocabulary-search-field-description-height = The build's height in blocks.

vocabulary-search-field-description-kind = What the build is: a door, entrance, extender or utility.

vocabulary-search-field-description-name = Words in the build's own name.

vocabulary-search-field-description-opening-reset-time = Ticks after opening until the door accepts input again.

vocabulary-search-field-description-opening-time = Ticks from input until the door is open.

vocabulary-search-field-description-orientation = How the door is placed, such as door, trapdoor or skydoor.

vocabulary-search-field-description-pattern = The door's opening pattern.

vocabulary-search-field-description-record-state = Whether a record is current or retired. Retired records only appear when asked for.

vocabulary-search-field-description-record-version = All time, a release ID, or an alias such as up_to_date.

vocabulary-search-field-description-restriction = A component or design restriction the build follows.

vocabulary-search-field-description-retraction-reset-time = Ticks after retracting until the extender accepts input again.

vocabulary-search-field-description-retraction-time = Ticks from input until the extender is retracted.

vocabulary-search-field-description-status = The build's review status.

vocabulary-search-field-description-subtitle = Words in the line shown under the title.

vocabulary-search-field-description-tag = A community tag on the build.

vocabulary-search-field-description-tied = The ID of a build that shares the record.

vocabulary-search-field-description-title = Words in the build or record title.

vocabulary-search-field-description-type = The build's type, such as flush or seamless.

vocabulary-search-field-description-updated-at = When the build was last changed.

vocabulary-search-field-description-version = A Minecraft version the build works in.

vocabulary-search-field-description-version-scope = Whether the record compares builds from every version or only those that work today.

vocabulary-search-field-description-visible-closing-time = Ticks from input until the door looks closed.

vocabulary-search-field-description-visible-opening-time = Ticks from input until the door looks open.

vocabulary-search-field-description-volume = The number of blocks in the build's bounding box.

vocabulary-search-field-description-width = The build's width in blocks.

vocabulary-search-field-door-depth = Door depth

vocabulary-search-field-door-height = Door height

vocabulary-search-field-door-width = Door width

vocabulary-search-field-extender-length = Extender length

vocabulary-search-field-former-holder = Former holder

vocabulary-search-field-height = Height

vocabulary-search-field-kind = Kind

vocabulary-search-field-name = Name

vocabulary-search-field-orientation = Orientation

vocabulary-search-field-pattern = Pattern

vocabulary-search-field-record-state = Record state

vocabulary-search-field-record-version = Record version

vocabulary-search-field-restriction = Restriction

vocabulary-search-field-status = Status

vocabulary-search-field-subtitle = Subtitle

vocabulary-search-field-tag = Tag

vocabulary-search-field-tied = Tied build

vocabulary-search-field-title = Title

vocabulary-search-field-type = Type

vocabulary-search-field-updated-at = Updated

vocabulary-search-field-version = Version

vocabulary-search-field-version-scope = Version scope

vocabulary-search-field-width = Width

vocabulary-submission-origin-cli = Command line

vocabulary-submission-origin-discord = Discord

vocabulary-submission-origin-fabric = Fabric mod

vocabulary-submission-origin-paper = Paper plugin

vocabulary-submission-origin-web = Website

vocabulary-version-scope-all-time = All time

vocabulary-version-scope-up-to-date = Latest

volume-action = Measure volume

volume-apply = Apply measurement

volume-closed = Closed wiring

volume-done = Check the dimensions in the editor.

volume-entities = Required entity bounds in decimal XYZ

volume-guide = Enter opposite block corners in one coordinate system, one box per line. For example, 0 0 0 4 2 1 spans 5 x 3 x 2 blocks.

volume-hallway = Hallway contents while open

volume-hitboxes = For entities, enter only required protrusions. Omit floating parts where a block could be placed.

volume-invalid = Enter six coordinates per line. Only entity bounds can use decimals and must span all three axes.

volume-measure = Enter bounds

volume-motion = Wiring during both movements

volume-open = Open wiring

volume-replace = Applying replaces dimensions and volume. Fractional spans show as approximate whole blocks.

volume-result = { $dimensions } · { $volume } cubic blocks

volume-rules = Exclude the frame and input. Omit door and surface blocks unless needed for the open hallway. Measure wiring outside the passage during both movements. Count contents inside it only while open.

volume-title = Measure cumulative volume

vote-banned = You cannot vote on this because you are banned from the server that runs this vote.

vote-card-approved = Approved

vote-card-denied = Denied

vote-card-no = No

vote-card-no-decision = Closed without a decision

vote-card-poll-author = Poll by { $author }

vote-card-poll-closes = Closes { $relative } ({ $exact })

vote-card-poll-counting = Counting votes…

vote-card-poll-due = { $closed } · Originally scheduled for { $due }

vote-card-poll-edited = Edited { $when }

vote-card-poll-ended = Closed { $ended }

vote-card-poll-how-pick = Select one or more choices.

vote-card-poll-how-react-many = React to select one or more choices.

vote-card-poll-instructions = { $how } { $seen }

vote-card-poll-instructions-winners = { $how } Top { $winner_count } choices win. { $seen }

vote-card-poll-more-voters = { $shown } and { $more } more

vote-card-poll-no-votes = No votes yet

vote-card-poll-nobody = No votes cast.

vote-card-poll-paused = Awaiting staff review. Some votes couldn't be counted.

vote-card-poll-role-weights = Vote weights · { $roles }

vote-card-poll-seen-anonymous = Votes are anonymous.

vote-card-poll-seen-hidden = Votes are anonymous. Results appear when voting closes.

vote-card-poll-seen-named = Votes are public.

vote-card-poll-tied = Tie: { $nominees }

vote-card-poll-tied-many = { $count }-way tie

vote-card-poll-void = Poll cancelled.

vote-card-poll-vote-count =
    { $count ->
        [one] 1 vote
       *[other] { $count } votes
    }

vote-card-poll-voters =
    { $count ->
        [one] 1 voter
       *[other] { $count } voters
    }

vote-card-poll-weighted = { $worth } pts · { $votes }

vote-card-poll-won = Winner: { $winner }

vote-card-poll-won-several = Winners: { $nominees }

vote-card-poll-won-shared = Winners: { $nominees }. A tie for the final spot means { $count } winners instead of { $expected }.

vote-card-reason = { $title } ({ $count })

vote-card-reasons = **Why people denied:** { $reasons }

vote-card-result = ### { $result_label } · final score { $final_score }

vote-card-review-heading =
    ### Review vote
    { $progress }

vote-card-review-quorum =
    { NUMBER($missing) ->
        [one] { $votes } · { NUMBER($missing) } more voter needed
       *[other] { $votes } · { NUMBER($missing) } more voters needed
    }

vote-card-review-score = **Score { $net }** · passes at { $pass_score }, fails at { $fail_score }

vote-card-review-staff = Staff review due { $due }

vote-card-review-votes = { $upvotes } accept · { $downvotes } deny

vote-card-staff-result = ### { $result_label } by staff · score { $final_score }

vote-card-submission-link = [View submission]({ $submission_url })

vote-card-version = **Changed in version { $number }:** { $fields }

vote-card-yes = Yes

vote-controls-accept = Accept

vote-controls-deny = Deny

vote-controls-discuss = Discuss

vote-controls-manage-poll = Manage poll

vote-controls-mine = My vote

vote-controls-review-poll = Review poll

vote-controls-see-voters = See voters

vote-controls-vote = Vote

vote-controls-website = Open on website

vote-message-not-open = That message is not an open vote.

vote-mine-change-button = Select a different choice to change your vote.

vote-mine-choices = Your votes · { $choices }

vote-mine-none = You haven't voted.

vote-mine-pick = Select one or more choices

vote-mine-reasons = Say why (optional, anonymous)

vote-mine-single = Your vote · { $choices }

vote-mine-withdraw = Withdraw vote

vote-mine-withdrawn = Vote withdrawn.

vote-not-eligible = You're not eligible to vote.

vote-option-unavailable = That choice is unavailable.

vote-own-review = You cannot vote on your own build or edit.

vote-poll-action-permission-denied = Only the poll creator or staff can do that.

vote-result-open = Full results

vote-roles-unavailable = Discord didn't respond. Your vote wasn't counted. Try again.

vote-row-add = Add emoji

vote-row-approve = Approve

vote-row-choice = Choice

vote-row-deny = Deny

vote-row-edit = Edit

vote-row-emoji = Emoji

vote-row-emoji-unavailable = That custom emoji is inaccessible.

vote-row-label = Option label

vote-row-remove = Remove

vote-row-title = Vote emoji

vote-rows-cancel = Cancel

vote-rows-save = Save emojis

vote-rows-title = Vote emojis

vote-server-mismatch = That vote belongs to a different server.

voting-session-not-found-title = Vote session not found

voting-vote-configuration-invalid = Vote configuration is invalid.

voting-vote-session-not-found = Vote session not found.

welcome-relay-greeting = Welcome, { $member }!

widgets-agreement-participant = { $mark } { $display }

widgets-collection-duplicate = This entry has already been added.

widgets-collection-incomplete = Fill in more details to add this entry.

widgets-collection-too-few =
    { NUMBER($minimum) ->
        [one] Add at least { NUMBER($minimum) } entry.
       *[other] Add at least { NUMBER($minimum) } entries.
    }

widgets-collection-too-many =
    { NUMBER($maximum) ->
        [one] Keep no more than { NUMBER($maximum) } entry.
       *[other] Keep no more than { NUMBER($maximum) } entries.
    }

widgets-multi-choice-empty = No available options.

widgets-multi-choice-exclusive = { $group_label } cannot be combined with an exclusive group.

widgets-multi-choice-limit = Remove a selection to choose another option.

widgets-multi-choice-options = Options

widgets-multi-choice-remove-unavailable = Remove unavailable options

widgets-multi-choice-select-options = Select options

widgets-multi-choice-selected = { NUMBER($count) } selected

widgets-multi-choice-too-few =
    { NUMBER($minimum) ->
        [one] Select at least { NUMBER($minimum) } option.
       *[other] Select at least { NUMBER($minimum) } options.
    }

widgets-multi-choice-too-many =
    { NUMBER($maximum) ->
        [one] Select no more than { NUMBER($maximum) } option.
       *[other] Select no more than { NUMBER($maximum) } options.
    }

widgets-multi-choice-unavailable = One or more selected options are no longer available.
