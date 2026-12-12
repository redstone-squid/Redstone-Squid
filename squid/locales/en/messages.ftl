# squid/bot/access_view.py:1184, squid/bot/access_view.py:1344, squid/bot/access_view.py:1421, squid/bot/access_view.py:438, squid/bot/access_view.py:606
access-all-servers = All servers

# squid/bot/access_view.py:610
access-another-server = Another server

# squid/bot/access_view.py:236
access-apply-role = Apply role assignment

# squid/bot/access_view.py:617
access-assigned-role = Assigned bot role

# squid/bot/access_view.py:1143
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

# squid/bot/access_view.py:1174
access-audit-change = Change

# squid/bot/access_view.py:1175
access-audit-changed-by = Changed by

# squid/bot/access_view.py:1133
access-audit-deleted-bot-role = Deleted bot role

# squid/bot/access_view.py:1125
access-audit-deleted-discord-role = Deleted Discord role

# squid/bot/access_view.py:1189
access-audit-empty = No permission changes are recorded for this server.

# squid/bot/access_view.py:1136
access-audit-grant = Grant

# squid/bot/access_view.py:1140
access-audit-included-role = A bot role

# squid/bot/access_view.py:1178
access-audit-no-reason = None recorded

# squid/bot/access_view.py:1181
access-audit-scope = Scope

# squid/bot/access_view.py:1363
access-audit-system = System

# squid/bot/access_view.py:1364
access-audit-unknown-account = Unknown account

# squid/bot/access_view.py:1126
access-audit-unknown-member = Unknown member

# squid/bot/access_view.py:1138
access-audit-unknown-rank = Unknown

# squid/bot/access_view.py:1176
access-audit-when = When

# squid/bot/access_view.py:697
access-bulk-assign = Choose multiple recipients

# squid/bot/access_view.py:1045
access-cancel = Cancel

# squid/bot/access_view.py:72
access-change-forbidden = You are no longer allowed to change access controls.

# squid/bot/access_view.py:430
access-change-subject = Change member or Discord role

# squid/bot/access_view.py:651
access-choose-permission = Change one action

# squid/bot/access_view.py:657, squid/bot/access_view.py:752
access-choose-role = Assign or remove a bot role

# squid/bot/access_view.py:1512, squid/bot/access_view.py:661, squid/bot/access_view.py:855
access-custom-pattern = Advanced permission pattern

# squid/bot/access_view.py:1516
access-custom-pattern-help = For example, build.*.view matches view permissions across build resources.

# squid/bot/access_view.py:389
access-direct-empty = No directly assigned permissions or bot roles.

# squid/bot/access_view.py:375
access-effective-empty = No allowed actions in your inspection scope.

# squid/bot/access_view.py:411
access-effective-source = { $action } — { $source }

# squid/bot/access_view.py:374
access-effective-title = Effective privileges in { $server } ({ $count })

# squid/bot/access_view.py:1322
access-explain-default =
    { $allowed ->
        [yes] Allowed by default.
       *[no] Denied by default.
    }

# squid/bot/access_view.py:1316
access-explain-no-role-rule = This Discord role contributes no rule for this action. Choose a member above to check their access.

# squid/bot/access_view.py:1320
access-explain-owner = Bot owners have access.

# squid/bot/access_view.py:1346
access-explain-rule = { $effect } · Deciding rule: { $pattern } from { $source } ({ $scope }).

# squid/bot/access_view.py:211, squid/bot/access_view.py:277, squid/bot/access_view.py:727
access-find = Find a bot action

# squid/bot/access_view.py:797
access-granted-count = { $count } actions granted

# squid/bot/access_view.py:172
access-history = Audit log

# squid/bot/access_view.py:182
access-home = What do you want to do?

# squid/bot/access_view.py:1084
access-permission-catalogue-empty = This role grants no actions.

# squid/bot/access_view.py:175
access-permission-list = Find a bot action

# squid/bot/access_view.py:832
access-rank-description = Your management rank is { $rank }.

# squid/bot/access_view.py:1056
access-rank-limit = Your management rank is { $rank }. Use a lower rank.

# squid/bot/access_view.py:245
access-rank-status = Your management rank: { $rank }

# squid/bot/access_view.py:895
access-recipient-count = { $name } · { $count } recipients

# squid/bot/access_view.py:927
access-recipient-left = A selected member left the server. Update the recipients and try again.

# squid/bot/access_view.py:916
access-recipient-role-deleted = A selected role was deleted. Update the recipients and try again.

# squid/bot/access_view.py:227
access-recipients = Select members and Discord roles

# squid/bot/access_view.py:1042
access-role-delete-warning = Deleting an internal role removes every assignment of it.

# squid/bot/access_view.py:771
access-role-list-empty = No internal roles are visible in this server.

# squid/bot/access_view.py:1426
access-role-summary =
    { $kind ->
        [built-in] { $name } · rank { $rank } · { $scope } · built-in
       *[custom] { $name } · rank { $rank } · { $scope }
    }

# squid/bot/access_view.py:1008, squid/bot/access_view.py:457, squid/bot/access_view.py:745
access-role-unavailable = That role is no longer available.

# squid/bot/access_view.py:1351
access-rule-effect =
    { $value ->
        [allow] Allow
        [deny] Deny
        [forbid] Always deny
       *[other] Unknown effect
    }

# squid/bot/access_view.py:1330
access-source-bot-role = Bot role { $identity }

# squid/bot/access_view.py:1336
access-source-manage-server = Discord Manage Server

# squid/bot/access_view.py:1335
access-source-member = Direct member rule

# squid/bot/access_view.py:1340
access-source-via = { $source } through Discord role { $via }

# squid/bot/access_view.py:168
access-subject = Member or role access

# squid/bot/access_view.py:621
access-subject-rule-summary = { $name } · { $effect } · { $where } · by { $author }

# squid/bot/access_view.py:422
access-target = { $subject } in { $server }

# squid/bot/access_view.py:432
access-target-picker = Choose a member or Discord role

# squid/bot/access_view.py:516
access-ui-action-or-bot-role = Action or bot role

# squid/bot/access_view.py:502
access-ui-allow-action = Allow action

# squid/bot/access_view.py:504
access-ui-always-deny-action = Always deny action

# squid/bot/access_view.py:805
access-ui-assign-or-remove-this-role = Assign to members or Discord roles

# squid/bot/access_view.py:506
access-ui-assign-role = Assign role

# squid/bot/access_view.py:292, squid/bot/access_view.py:542
access-ui-back = Back

# squid/bot/access_view.py:268
access-ui-back-to-bot-roles = Back to bot roles

# squid/bot/access_view.py:532
access-ui-bot-wide-rules-can-have-different-outcomes-in-each-server = Bot-wide rules can have different outcomes in each server.

# squid/bot/access_view.py:513
access-ui-change = Change

# squid/bot/access_view.py:503
access-ui-deny-action = Deny action

# squid/bot/access_view.py:810
access-ui-edit-role-settings = Edit role settings

# squid/bot/access_view.py:514
access-ui-for = For

# squid/bot/access_view.py:524
access-ui-none-given = None given

# squid/bot/access_view.py:523
access-ui-reason = Reason

# squid/bot/access_view.py:507
access-ui-remove-role = Remove role

# squid/bot/access_view.py:505
access-ui-remove-rule = Remove rule

# squid/bot/access_view.py:528
access-ui-removing-a-rule-leaves-any-access-from-other-rules-in-place = Removing a rule leaves any access from other rules in place.

# squid/bot/access_view.py:511
access-ui-review-access-change = Review access change

# squid/bot/access_view.py:199
access-ui-select-the-member-or-discord-role-whose-access-you-want-to-manage = Select the member or Discord role whose access you want to manage.

# squid/bot/access_view.py:332
access-ui-that-discord-role-has-been-deleted = That Discord role has been deleted.

# squid/bot/access_view.py:581
access-ui-the-server-or-discord-role-is-no-longer-available = The server or Discord role is no longer available.

# squid/bot/access_view.py:536
access-ui-this-change-applies-in-the-selected-server = This change applies in the selected server.

# squid/bot/access_view.py:340, squid/bot/access_view.py:591
access-ui-this-member-has-left-the-server = This member has left the server.

# squid/bot/access_view.py:258
access-ui-this-role-has-been-deleted = This role has been deleted.

# squid/bot/access_view.py:328
access-ui-this-server-is-unavailable = This server is unavailable.

# squid/bot/access_view.py:800
access-ui-view-granted-actions = View granted actions

# squid/bot/access_view.py:521
access-ui-where = Where

# squid/bot/access_view.py:1463
access-view-allow = Allow

# squid/bot/access_view.py:1481
access-view-assign = Assign

# squid/bot/access_view.py:1458
access-view-change-direct-permission-rule = Change direct permission rule

# squid/bot/access_view.py:679
access-view-change-direct-rule = Set or remove this permission

# squid/bot/access_view.py:1476
access-view-change-internal-role-assignment = Change internal role assignment

# squid/bot/access_view.py:705
access-view-change-role-assignment = Assign or remove this role

# squid/bot/access_view.py:1440
access-view-composed-roles = Also grants these bot roles

# squid/bot/access_view.py:1490, squid/bot/access_view.py:778
access-view-create-internal-role = Create a bot role

# squid/bot/access_view.py:1281
access-view-created-internal-role = Created internal role **{ $slug }**.

# squid/bot/access_view.py:1079
access-view-default = Default

# squid/bot/access_view.py:552
access-view-delete-and-its-assignments = Delete **{ $slug }** and its assignments?

# squid/bot/access_view.py:556
access-view-delete-internal-role = Delete internal role

# squid/bot/access_view.py:1044, squid/bot/access_view.py:1453, squid/bot/access_view.py:846
access-view-delete-role = Delete role

# squid/bot/access_view.py:1307
access-view-deleted-internal-role = Deleted internal role **{ $slug }**.

# squid/bot/access_view.py:1464
access-view-deny = Deny

# squid/bot/access_view.py:1080
access-view-description = Description

# squid/bot/access_view.py:1498
access-view-display-name = Display name

# squid/bot/access_view.py:1398
access-view-effect = Effect

# squid/bot/access_view.py:1382
access-view-everywhere = Everywhere

# squid/bot/access_view.py:1448
access-view-exclude-pattern = Exclude pattern

# squid/bot/access_view.py:1438
access-view-excludes = Excludes

# squid/bot/access_view.py:1466
access-view-forbid = Always deny, even if another rule allows

# squid/bot/access_view.py:1447
access-view-include-pattern = Include pattern

# squid/bot/access_view.py:1450
access-view-include-role = Include role

# squid/bot/access_view.py:1437
access-view-includes = Includes

# squid/bot/access_view.py:1407
access-view-internal-role = Internal role

# squid/bot/access_view.py:1485
access-view-internal-role-slug = Internal role slug

# squid/bot/access_view.py:972, squid/bot/access_view.py:981, squid/bot/access_view.py:995
access-view-internal-role-updated = Internal role updated.

# squid/bot/access_view.py:171, squid/bot/access_view.py:770
access-view-internal-roles = Manage bot roles

# squid/bot/access_view.py:1500, squid/bot/access_view.py:829
access-view-management-rank = Management rank

# squid/bot/access_view.py:1461, squid/bot/access_view.py:1479, squid/bot/access_view.py:1522
access-view-operation = What should change?

# squid/bot/access_view.py:1399
access-view-pattern = Pattern

# squid/bot/access_view.py:1188
access-view-permission-audit = Audit log

# squid/bot/access_view.py:1471, squid/bot/access_view.py:1515
access-view-permission-pattern = Permission pattern

# squid/bot/access_view.py:1501
access-view-rank-help = Higher ranks can manage lower ranks. Rank controls who can manage this role.

# squid/bot/access_view.py:1178, squid/bot/access_view.py:1404, squid/bot/access_view.py:1472, squid/bot/access_view.py:1486
access-view-reason = Reason

# squid/bot/access_view.py:1451
access-view-remove-included-role = Remove included role

# squid/bot/access_view.py:1449
access-view-remove-pattern = Remove pattern

# squid/bot/access_view.py:1468
access-view-revoke = Remove this rule

# squid/bot/access_view.py:631
access-view-rules-and-assignments = Direct rules and assigned bot roles

# squid/bot/access_view.py:1078, squid/bot/access_view.py:1378, squid/bot/access_view.py:1401, squid/bot/access_view.py:1409
access-view-scope = Where this applies

# squid/bot/access_view.py:1452, squid/bot/access_view.py:823
access-view-set-rank = Set rank

# squid/bot/access_view.py:1494
access-view-slug-help = Leave empty to generate a unique identifier from the display name.

# squid/bot/access_view.py:1493
access-view-slug-override = Advanced: slug override

# squid/bot/access_view.py:1344, squid/bot/access_view.py:1381, squid/bot/access_view.py:1423, squid/bot/access_view.py:437
access-view-this-server = This server

# squid/bot/access_view.py:1482
access-view-unassign = Unassign

# squid/bot/access_view.py:424
access-who = Whose access?

# squid/bot/access_view.py:386
access-you = you

# squid/bot/accounts/workspace.py:205, squid/bot/accounts/workspace.py:321
account-claim-heading = Claim credit for your builds

# squid/bot/accounts/workspace.py:316
account-claim-help = If your builds are credited to another name you used, submit a claim. Staff review it before adding the credit to your account.

# squid/bot/accounts/workspace.py:513
account-claim-pending-review = Claim #{ $claim_id } for **{ $alias_name }** is awaiting staff approval.

# squid/bot/accounts/workspace.py:325
account-credits-builds = Your builds

# squid/bot/accounts/presentation.py:10
account-discord-linked = Your Discord account is now linked to **{ $name }**.

# squid/bot/accounts/overview.py:325
account-discord-unlink-warning = This is the Discord account you are using now. The bot will stop recognising you here.

# squid/bot/accounts/overview.py:334
account-hidden-page-credit-note = Your profile is hidden. Your credited names still appear on your builds.

# squid/bot/accounts/overview.py:260, squid/bot/accounts/overview.py:272
account-history-profile = Edit profile

# squid/bot/accounts/profile_editor.py:150
account-history-profile-draft = Edit profile draft

# squid/bot/accounts/overview.py:244
account-history-unlink = Unlink identity

# squid/bot/accounts/overview.py:224
account-history-visibility = Change identity visibility

# squid/bot/accounts/overview.py:250
account-identity-unlinked = Unlinked { $removed_label }. Any build credit you hold is unaffected.

# squid/bot/accounts/workspace.py:267
account-link-heading = Connect Minecraft

# squid/bot/accounts/workspace.py:261
account-link-help = Run `/link` in Minecraft on the community server, then enter the code here.

# squid/bot/accounts/overview.py:320
account-linked-identity-remove-warning = Remove { $identity_label }? Any build credit you hold is unaffected.

# squid/bot/accounts/workspace.py:522
account-merge-code-warning = Merge code `{ $code }` expires { $expiry }. Keep it private. Anyone with the code can merge this account into theirs.

# squid/bot/accounts/workspace.py:560
account-merge-complete = The other account's creator page now redirects to yours.

# squid/bot/accounts/workspace.py:354
account-merge-heading = Merge Squid accounts

# squid/bot/accounts/workspace.py:349
account-merge-help = Create a code on the account you're moving. Enter it on the account you want to keep to preview the transfer.

# squid/bot/accounts/workspace.py:363
account-merge-preview-action = Enter merge code

# squid/bot/accounts/workspace.py:538
account-merge-transfer-preview = Move { $aliases } creator names, { $identities } identities, and { $builds } build credits here? This cannot be undone.

# squid/bot/accounts/presentation.py:20
account-name-changed = Your Minecraft name changed from **{ $old }** to **{ $new }**.

# squid/bot/accounts/presentation.py:17
account-name-unchanged = Your Minecraft name is still **{ $name }**. Nothing changed.

# squid/bot/accounts/workspace.py:461
account-refresh-forbidden = You are no longer allowed to refresh your Minecraft identity.

# squid/bot/accounts/workspace.py:266
account-refresh-help = Refresh Minecraft after you change your in-game name or skin.

# squid/bot/accounts/workspace.py:289
account-refresh-member-action = Refresh member

# squid/bot/accounts/workspace.py:330, squid/bot/accounts/workspace.py:500
account-search-credit-names = Search credited names

# squid/bot/accounts/workspace.py:502
account-submit-claim = Submit claim

# squid/bot/accounts/overview.py:295
account-view-account-option = { $provider } — { $name }

# squid/bot/accounts/profile_editor.py:92
account-view-bio = Bio

# squid/bot/accounts/profile_editor.py:58
account-view-cancel = Cancel

# squid/bot/accounts/overview.py:173
account-view-creator-page = Profile

# squid/bot/accounts/overview.py:134
account-view-creator-profile = Creator profile

# squid/bot/accounts/overview.py:294
account-view-current-discord = Your Discord account

# squid/bot/accounts/profile_editor.py:80
account-view-display-name = Display name

# squid/bot/accounts/overview.py:167
account-view-edit-page = Edit profile

# squid/bot/accounts/profile_editor.py:76
account-view-edit-profile = Edit profile

# squid/bot/accounts/profile_editor.py:131
account-view-edit-your-creator-page = Edit your creator page

# squid/bot/accounts/overview.py:302
account-view-hidden = Hidden from your profile

# squid/bot/accounts/overview.py:178
account-view-hidden-2 = Hidden

# squid/bot/accounts/overview.py:194
account-view-hidden-from-page = Hidden

# squid/bot/accounts/profile_editor.py:111
account-view-https-url = HTTPS URL

# squid/bot/accounts/profile_editor.py:106
account-view-label = Label

# squid/bot/accounts/overview.py:281
account-view-linked-accounts = Linked accounts

# squid/bot/accounts/profile_editor.py:30
account-view-links = { $count } links

# squid/bot/accounts/profile_editor.py:100, squid/bot/accounts/profile_editor.py:123
account-view-links-2 = Links

# squid/bot/accounts/overview.py:282
account-view-none-yet = _None yet._

# squid/bot/accounts/profile_editor.py:74
account-view-profile = Profile

# squid/bot/accounts/profile_editor.py:102
account-view-profile-link = Profile link

# squid/bot/accounts/profile_editor.py:209
account-view-profile-saved = Profile saved.

# squid/bot/accounts/profile_editor.py:86
account-view-pronouns = Pronouns

# squid/bot/accounts/overview.py:183
account-view-public-page = View public page

# squid/bot/accounts/overview.py:318
account-view-remove-this-linked-account = Remove this linked account?

# squid/bot/accounts/profile_editor.py:134
account-view-save-profile = Save profile

# squid/bot/accounts/overview.py:143
account-view-select-linked-account = Select a linked account to change its visibility or unlink it.

# squid/bot/accounts/overview.py:189
account-view-selected-identity = Account

# squid/bot/accounts/overview.py:177
account-view-shown = Public

# squid/bot/accounts/overview.py:193
account-view-shown-on-page = Shown

# squid/bot/accounts/overview.py:300
account-view-shown-publicly = Shown on your profile

# squid/bot/accounts/overview.py:310
account-view-unknown = unknown

# squid/bot/accounts/overview.py:198
account-view-unlink = Unlink account

# squid/bot/accounts/overview.py:329
account-view-value = { $warning } { $consequence }

# squid/bot/accounts/overview.py:312
account-view-verified = { $visibility } · verified { $age }

# squid/bot/accounts/profile_editor.py:196
account-view-your-account = Your account

# squid/bot/accounts/workspace.py:227
account-workspace-account = Account

# squid/bot/accounts/workspace.py:211
account-workspace-accounts = Accounts

# squid/bot/accounts/workspace.py:544
account-workspace-cancel = Cancel

# squid/bot/accounts/workspace.py:584
account-workspace-claim-an-older-creator-name = Claim an older creator name

# squid/bot/accounts/workspace.py:335
account-workspace-claim-creator-credit = Enter a name manually

# squid/bot/accounts/workspace.py:358
account-workspace-create-merge-code = Create merge code

# squid/bot/accounts/workspace.py:586
account-workspace-creator-name = Creator name

# squid/bot/accounts/workspace.py:206
account-workspace-credit-setup-help = Create an account to claim build credit.

# squid/bot/accounts/workspace.py:212
account-workspace-credits = Credits

# squid/bot/accounts/workspace.py:580
account-workspace-discord-member = Discord member

# squid/bot/accounts/workspace.py:574
account-workspace-in-game-link-code = In-game link code

# squid/bot/accounts/workspace.py:272, squid/bot/accounts/workspace.py:572
account-workspace-link-minecraft-account = Link Minecraft account

# squid/bot/accounts/workspace.py:235
account-workspace-loading-account = Loading account.

# squid/bot/accounts/workspace.py:543
account-workspace-merge-accounts = Merge accounts

# squid/bot/accounts/workspace.py:592
account-workspace-merge-code = Merge code

# squid/bot/settings/personal.py:45
account-workspace-notifications = Notifications

# squid/bot/settings/personal.py:163
account-workspace-notifications-setup-help = Create an account to access your inbox, follows, and delivery settings.

# squid/bot/accounts/workspace.py:210
account-workspace-overview = Overview

# squid/bot/accounts/workspace.py:590
account-workspace-preview-account-merge = Preview account merge

# squid/bot/accounts/workspace.py:199
account-workspace-profile-setup-help = Create an account linked to your Discord ID.

# squid/bot/accounts/workspace.py:473
account-workspace-refresh-denied-again = You are no longer allowed to refresh another member's identity.

# squid/bot/accounts/workspace.py:578
account-workspace-refresh-member-identity = Refresh member identity

# squid/bot/accounts/workspace.py:281
account-workspace-refresh-minecraft = Refresh Minecraft

# squid/bot/accounts/workspace.py:220
account-workspace-review-claims = Review claims

# squid/bot/accounts/workspace.py:240, squid/bot/settings/personal.py:169
account-workspace-review-privacy-notice = Create account

# squid/bot/accounts/workspace.py:198
account-workspace-set-up-profile = Set up your account

# squid/core/accounts/errors.py:229
accounts-account-already-linked = Your account is already linked to a different Minecraft account.

# squid/core/accounts/errors.py:23
accounts-account-data-invalid = The account data is invalid.

# squid/core/accounts/application/presentation.py:27
accounts-application-presentation-creator = creator { $creator_id }

# squid/core/accounts/application/presentation.py:32
accounts-application-presentation-discord-user = Discord user { $discord_id }

# squid/core/accounts/models.py:229
accounts-bedrock-xuids-unsigned = Bedrock XUIDs must be unsigned 64-bit integers, got { $subject }.

# squid/core/accounts/errors.py:403
accounts-check-uuid-try-again = Check the UUID and try again.

# squid/core/accounts/errors.py:364
accounts-creator-already-credited = A **{ $name }** credit already belongs to **{ $holder_name }**.

# squid/core/accounts/errors.py:328
accounts-creator-name-already-claimed = Build credit already assigned

# squid/core/accounts/errors.py:310
accounts-creator-name-check = Check the spelling against the creator list on a build you worked on.

# squid/core/accounts/errors.py:327
accounts-creator-name-claimed = A selected build credit already belongs to another account.

# squid/core/accounts/errors.py:307
accounts-creator-name-not-found = Creator name not found

# squid/core/accounts/errors.py:172
accounts-deletion-blocked = Your account has submissions under review or votes still open.

# squid/core/accounts/errors.py:176
accounts-deletion-wait-for-review = Wait until those reviews and votes close, then delete your account.

# squid/core/accounts/models.py:220
accounts-discord-identity-subjects = Discord identity subjects must be positive signed 64-bit integers, got { $subject }.

# squid/core/accounts/domain/privacy.py:13
accounts-discord-user-id-stored =
    Redstone Squid stores your Discord user ID, plus your Minecraft UUID and username if you link one, so it can recognise you across both.

    Published builds keep the names their submitters credited. You can request attribution for individual build credits. Staff review requests and account nominations. Verifying a username does not claim past builds under that name.

    Submitting a build publishes it. Its specifications, media and creator credit become part of the public catalogue, are compared against other builds to compute records, and stay listed after review. Schematics you attach are parsed, sanitised and rendered; whether one is publicly downloadable, and under which licence, stays your choice on each submission.

    Your creator page is public by default. You can hide it, or any linked account on it; published credit names remain searchable when you hide your profile. Notifications are covered by this notice, but every channel stays off until you turn it on.

    Automatic indexing is off by default. If you turn it on, Redstone Squid adds your builds from participating Discord channels to the catalogue and copies their attachments. Turning it off stops future indexing. Builds already in the catalogue stay there.

# squid/core/accounts/domain/privacy.py:11
accounts-domain-consent-privacy-notice = Privacy notice

# squid/core/accounts/domain/profiles.py:192
accounts-domain-profiles-bio = Bio

# squid/core/accounts/domain/profiles.py:185
accounts-domain-profiles-display-name = Display name

# squid/core/accounts/domain/profiles.py:101
accounts-domain-profiles-link-label = Link label

# squid/core/accounts/domain/profiles.py:126
accounts-domain-profiles-link-url = Link URL

# squid/core/accounts/domain/profiles.py:200
accounts-domain-profiles-pronouns = Pronouns

# squid/core/accounts/errors.py:232
accounts-errors-account-already-linked = Account already linked

# squid/core/accounts/errors.py:46
accounts-errors-account-not-found = Account not found.

# squid/core/accounts/errors.py:331
accounts-errors-ask-staff-to-review-the-claim-if = Ask staff to review the claim if you believe you worked on the build.

# squid/core/accounts/errors.py:374
accounts-errors-claim-not-found = Claim not found

# squid/core/accounts/errors.py:259
accounts-errors-consent-required = Consent required

# squid/core/accounts/errors.py:173
accounts-errors-deletion-blocked = Account deletion blocked

# squid/core/accounts/errors.py:194
accounts-errors-generate-a-new-code-and-try-again = Generate a new code and try again.

# squid/core/accounts/errors.py:125
accounts-errors-generate-a-new-merge-code-from-the = Generate a new merge code from the account you want to absorb, then try again.

# squid/core/accounts/errors.py:77
accounts-errors-identity-not-found = Identity not found

# squid/core/accounts/errors.py:122
accounts-errors-invalid-merge-code = Invalid merge code

# squid/core/accounts/errors.py:113
accounts-errors-invalid-profile = Invalid profile

# squid/core/accounts/errors.py:191
accounts-errors-invalid-verification-code = Invalid verification code

# squid/core/accounts/errors.py:97
accounts-errors-last-identity = Last identity

# squid/core/accounts/errors.py:135
accounts-errors-merge-offer-not-found = Merge offer not found

# squid/core/accounts/errors.py:304
accounts-errors-no-build-credits-a-creator-by-that = No build credits a creator by that name.

# squid/core/accounts/errors.py:203
accounts-errors-prompt-expired = Prompt expired

# squid/core/accounts/errors.py:159
accounts-errors-recent-sign-in-required = Sign in again

# squid/core/accounts/errors.py:217
accounts-errors-too-many-attempts = Too many attempts

# squid/core/accounts/errors.py:220
accounts-errors-wait-for-the-cooling-off-period-to = Wait for the cooling-off period to pass, then generate a new code in game.

# squid/core/accounts/models.py:242
accounts-java-identity-subjects = Java identity subjects must be UUIDs, got { $subject }.

# squid/core/accounts/errors.py:96
accounts-last-identity-required = You cannot unlink the last identity you can sign in with.

# squid/core/accounts/domain/profiles.py:146
accounts-link-credentials-forbidden = Links may not carry credentials.

# squid/core/accounts/errors.py:100
accounts-link-identity-before-unlink = Link another identity first, then unlink this one.

# squid/core/accounts/domain/profiles.py:132
accounts-link-invalid-scheme = Links must be https URLs, got { $scheme }.

# squid/core/accounts/domain/profiles.py:106
accounts-link-label-required = Every link needs a label.

# squid/core/accounts/errors.py:390
accounts-link-minecraft-first = Link a Minecraft account first, then try again.

# squid/core/accounts/errors.py:202
accounts-link-prompt-expired = The linking prompt expired before you answered it.

# squid/core/accounts/errors.py:206
accounts-link-restart = Run /account link again with a fresh code from the game.

# squid/core/accounts/domain/profiles.py:116
accounts-link-url-required = Every link needs a URL.

# squid/core/accounts/domain/profiles.py:122
accounts-link-url-too-long = Link URLs may be at most { $limit } characters.

# squid/core/accounts/errors.py:76
accounts-linked-identity-not-owned = That linked identity does not belong to your account.

# squid/core/accounts/domain/profiles.py:139
accounts-links-include-hostname = Links must include a hostname.

# squid/core/accounts/errors.py:80
accounts-list-linked-identities = List your linked identities and try again with one of those.

# squid/core/accounts/errors.py:121
accounts-merge-code-invalid = That merge code is invalid or expired.

# squid/core/accounts/errors.py:137
accounts-merge-offer-link-again = Link the other account again to get a new offer.

# squid/core/accounts/errors.py:134
accounts-merge-offer-not-found = This merge offer has expired or was already used.

# squid/core/accounts/errors.py:143
accounts-merge-proof-required = Both accounts must be authenticated again before they can be merged.

# squid/core/accounts/errors.py:148
accounts-merge-reauthenticate = Authenticate both accounts again, then retry the merge.

# squid/core/accounts/errors.py:400
accounts-minecraft-account-not-found = Minecraft account not found.

# squid/core/accounts/errors.py:386
accounts-minecraft-account-required = You do not have a Minecraft account linked.

# squid/core/accounts/errors.py:417
accounts-minecraft-account-service = The Minecraft account service is temporarily unavailable.

# squid/core/accounts/errors.py:387
accounts-no-minecraft-account-linked = No Minecraft account linked

# squid/core/accounts/errors.py:373
accounts-no-pending-claim-matches-id = No pending claim matches that ID.

# squid/core/accounts/errors.py:255
accounts-privacy-consent-required = You need to accept the current privacy notice before completing this action.

# squid/core/accounts/errors.py:262
accounts-privacy-notice-consent = Review and accept the current privacy notice, then try again.

# squid/core/accounts/errors.py:285
accounts-privacy-notice-outdated = Privacy notice out of date

# squid/core/accounts/errors.py:288
accounts-privacy-notice-refresh = Re-read the current privacy notice, then accept it again.

# squid/core/accounts/errors.py:284
accounts-privacy-notice-updated = The privacy notice has changed since this one was shown.

# squid/core/accounts/domain/profiles.py:53
accounts-profile-control-characters = { $field } may not contain control characters.

# squid/core/accounts/errors.py:112
accounts-profile-data-invalid = The profile data is invalid.

# squid/core/accounts/domain/profiles.py:73
accounts-profile-field-too-long = { $field } may be at most { $limit } characters, got { $length }.

# squid/core/accounts/domain/profiles.py:209
accounts-profile-link-limit = A profile may have at most { $limit } links, got { $count }.

# squid/core/accounts/errors.py:146
accounts-recent-account-proof-required = Recent account proof required

# squid/core/accounts/errors.py:156
accounts-recent-sign-in-required = Sign in again to confirm it is you before changing this account.

# squid/core/accounts/errors.py:422
accounts-retry-soon = Try again in a few minutes.

# squid/core/accounts/errors.py:162
accounts-sign-in-again-then-retry = Sign out, sign in again, then retry.

# squid/core/accounts/application/presentation.py:15
accounts-unidentified-account-internal = unidentified account (internal ID { $account_id })

# squid/core/accounts/errors.py:235
accounts-unlink-before-link = Unlink the current account before linking a new one.

# squid/core/accounts/errors.py:216
accounts-verification-attempts-exceeded = Too many incorrect verification codes.

# squid/core/accounts/errors.py:190
accounts-verification-code-invalid = The verification code is invalid or expired.

# squid/bot/admin_cog.py:355
admin-build-spreadsheet = Build spreadsheet

# squid/bot/admin_cog.py:365
admin-database = Database

# squid/bot/admin_cog.py:99
admin-message-queued = Message selected. Run /paste in the destination channel to move it.

# squid/bot/admin_cog.py:367
admin-open-database = Open database

# squid/bot/admin_cog.py:357
admin-open-spreadsheet = Open spreadsheet

# squid/bot/admin_cog.py:121
admin-paste-empty = Select a message with Apps → Archive Message first.

# squid/bot/admin_cog.py:130
admin-paste-same-channel = Run /paste in a different channel to move this message.

# squid/bot/admin_cog.py:116
admin-paste-server-only = Use /paste in a server channel.

# squid/bot/admin_cog.py:127
admin-paste-source-hidden = You no longer have access to the source message.

# squid/bot/admin_cog.py:124
admin-paste-source-unavailable = The source channel is unavailable.

# squid/bot/admin_cog.py:329
admin-synced-commands =
    { $scope ->
        [guild] Synced { $count } commands to the current guild.
       *[global] Synced { $count } commands globally.
    }

# squid/bot/admin_cog.py:348
admin-synced-the-tree-to = Synced the tree to { $synced }/{ $total }.

# squid/bot/admin_cog.py:96
admin-that-message-is-not-from-this-server = That message is not from this server.

# squid/api/errors.py:263
api-errors-http-error = HTTP error

# squid/api/errors.py:215, squid/api/errors.py:284
api-errors-internal-server-error = Internal server error

# squid/api/errors.py:238
api-errors-invalid-request = Invalid request

# squid/api/errors.py:213
api-errors-service-unavailable = Service unavailable

# squid/api/errors.py:41
api-internal-server-error-occurred = An internal server error occurred.

# squid/api/errors.py:239
api-request-validation-failed = The request did not pass validation.

# squid/api/errors.py:42
api-service-unavailable = A required service is temporarily unavailable. Please try again later.

# squid/core/artifacts/infrastructure.py:107, squid/core/artifacts/infrastructure.py:258
artifacts-artifact-keys-non = Artifact keys must be non-empty relative paths without traversal.

# squid/core/artifacts/infrastructure.py:364, squid/core/artifacts/infrastructure.py:370
artifacts-artifact-sources-regular = Artifact sources must be regular files.

# squid/core/artifacts/infrastructure.py:451
artifacts-artifact-transfer-budgets = Artifact transfer budgets must be positive.

# squid/core/artifacts/infrastructure.py:141
artifacts-artifactstore-requires-object = S3ArtifactStore requires an S3 object-storage configuration.

# squid/bot/submission/ui/attachment_review.py:238
attachment-review-changed = This build changed. Reopen attachment review.

# squid/bot/submission/ui/attachment_review.py:155
attachment-review-complete = All attachments on this build have been reviewed.

# squid/bot/submission/ui/attachment_review.py:106
attachment-review-end = End of the attachment queue. Open /build issues to start again.

# squid/bot/submission/ui/attachment_review.py:139
attachment-review-exclude = Exclude from this build

# squid/bot/submission/ui/attachment_review.py:298
attachment-review-form = Exclude attachment

# squid/bot/submission/ui/attachment_review.py:112
attachment-review-heading = Attachment review · #{ $build_id } { $label }

# squid/bot/submission/ui/attachment_review.py:162
attachment-review-last-decision = Last decision · { $decision }

# squid/bot/submission/ui/attachment_review.py:176
attachment-review-next-build = Next build

# squid/bot/submission/ui/attachment_review.py:149
attachment-review-next-item = Next attachment

# squid/bot/submission/ui/attachment_review.py:203
attachment-review-no-other = No other approved build from these messages has this attachment awaiting review.

# squid/bot/submission/build_card.py:395
attachment-review-open = Review attachments

# squid/bot/submission/ui/attachment_review.py:253
attachment-review-original-missing = The verified original is unavailable. Check the source messages or review archive.

# squid/bot/submission/ui/attachment_review.py:144
attachment-review-other = Other candidate

# squid/bot/submission/ui/attachment_review.py:185, squid/bot/submission/ui/attachment_review.py:215, squid/bot/submission/ui/attachment_review.py:232, squid/bot/submission/ui/attachment_review.py:88
attachment-review-permission = Build edit permission is required.

# squid/bot/submission/ui/attachment_review.py:134
attachment-review-preview = Preview original

# squid/bot/submission/ui/attachment_review.py:300
attachment-review-reason = Why does this file belong elsewhere?

# squid/bot/submission/ui/attachment_review.py:165
attachment-review-reopen = Reopen last decision

# squid/bot/submission/ui/attachment_review.py:124
attachment-review-source = Source { $message_id }

# squid/bot/submission/ui/attachment_review.py:97
attachment-review-unavailable = This build is unavailable for attachment review.

# squid/core/auth/application/services.py:68
auth-key-pepper-required = API key pepper must not be empty.

# squid/bot/accounts/claims.py:247
bot-claims-view-value =
    { "*" }*{ $heading }**
    { $detail }

# squid/bot/accounts/link_confirmation.py:155
bot-consent-build =
    { $count ->
        [one] { $count } build
       *[other] { $count } builds
    }

# squid/bot/accounts/link_confirmation.py:83
bot-consent-value =
    { "*" }*{ $username }**
    `{ $uuid }`

# squid/bot/notifications_view.py:426
bot-notifications-view-base-title = Record criterion

# squid/bot/notifications_view.py:417
bot-notifications-view-build-kind = Build kind

# squid/bot/notifications_view.py:51
bot-notifications-view-creator = Creator

# squid/bot/notifications_view.py:161
bot-notifications-view-discord-dms = Discord DMs

# squid/bot/notifications_view.py:394
bot-notifications-view-exact-tag-value = Exact tag value

# squid/bot/notifications_view.py:234
bot-notifications-view-follow-creator = Follow creator

# squid/bot/notifications_view.py:244, squid/bot/notifications_view.py:413
bot-notifications-view-follow-matching-records = Follow matching records

# squid/bot/notifications_view.py:239
bot-notifications-view-follow-record = Follow record

# squid/bot/notifications_view.py:79
bot-notifications-view-following = Following

# squid/bot/notifications_view.py:321
bot-notifications-view-following-that-creator = Following that creator.

# squid/bot/notifications_view.py:337
bot-notifications-view-following-that-record = Following that record.

# squid/bot/notifications_view.py:551
bot-notifications-view-mark-selected-read = Mark selected read

# squid/bot/notifications_view.py:557
bot-notifications-view-mark-selected-unread = Mark selected unread

# squid/bot/notifications_view.py:537
bot-notifications-view-read = Read

# squid/bot/notifications_view.py:53
bot-notifications-view-record = Record

# squid/bot/notifications_view.py:57
bot-notifications-view-record-filter = Record filter

# squid/bot/notifications_view.py:251
bot-notifications-view-unfollow-selected = Unfollow selected

# squid/bot/notifications_view.py:535
bot-notifications-view-unread = Unread

# squid/bot/notifications_view.py:435
bot-notifications-view-version-scope = Version scope

# squid/bot/notifications_view.py:154
bot-notifications-view-web-inbox = Web inbox

# squid/bot/accounts/profile_render.py:111
bot-profile-render-build =
    { $count ->
        [one] { "*" }*{ $name }** — { $count } build
       *[other] { "*" }*{ $name }** — { $count } builds
    }

# squid/bot/accounts/profile_render.py:97
bot-profile-render-creator-credit = Creator credit

# squid/bot/accounts/profile_render.py:23
bot-profile-render-discord = Discord

# squid/bot/accounts/profile_render.py:90
bot-profile-render-linked-accounts = Linked accounts

# squid/bot/accounts/profile_render.py:59, squid/bot/accounts/profile_render.py:86
bot-profile-render-links = Links

# squid/bot/accounts/profile_render.py:25
bot-profile-render-minecraft-bedrock = Minecraft (Bedrock)

# squid/bot/accounts/profile_render.py:24
bot-profile-render-minecraft-java = Minecraft (Java)

# squid/bot/accounts/profile_render.py:57, squid/bot/accounts/profile_render.py:84
bot-profile-render-pronouns = Pronouns

# squid/bot/accounts/profile_render.py:107, squid/bot/accounts/profile_render.py:45
bot-profile-render-value = { $provider } — { $name }

# squid/bot/accounts/profile_render.py:43
bot-profile-render-value-2 = { $provider } — { $subject }

# squid/bot/limits.py:52
bot-rate-limited = Too many requests. Try again in { $wait } seconds.

# squid/bot/recount_cog.py:105
bot-recount-give-a-link-to-a-message-in = Give a link to a message in this server.

# squid/bot/recount_cog.py:110, squid/bot/recount_cog.py:135
bot-recount-i-cannot-read-that-message = I cannot read that message.

# squid/bot/recount_cog.py:147
bot-recount-starboard-reactions-recounted = Starboard reactions recounted.

# squid/bot/recount_cog.py:118
bot-recount-that-vote-is-already-being-recounted = That vote is already being recounted.

# squid/bot/recount_cog.py:116
bot-recount-that-vote-is-already-closed = That vote is already closed.

# squid/bot/recount_cog.py:123
bot-recount-votes-recounted = Votes recounted.

# squid/bot/settings/screen.py:628
bot-settings-role-multiplier = { $role } — { NUMBER($multiplier, useGrouping: 0, maximumSignificantDigits: 6) }x

# squid/bot/settings/screen.py:355
bot-settings-view-bot-language = Bot language

# squid/bot/settings/screen.py:77
bot-settings-view-build-edit-reviews = Build edit reviews

# squid/bot/settings/screen.py:76
bot-settings-view-build-reviews = Build reviews

# squid/bot/settings/screen.py:71
bot-settings-view-builds-awaiting-review = Builds awaiting review

# squid/bot/settings/screen.py:261
bot-settings-view-change-as-many-as-you-like-an = Change as many as you like; an emptied picker clears that setting.

# squid/bot/settings/screen.py:333
bot-settings-view-changed = Changed { $setting_label }

# squid/bot/settings/screen.py:342
bot-settings-view-changed-the-bot-language = Changed the bot language

# squid/bot/settings/screen.py:421
bot-settings-view-choose-a-role = Choose a role

# squid/bot/settings/screen.py:435
bot-settings-view-confirm-reset = Confirm reset

# squid/bot/settings/screen.py:70
bot-settings-view-confirmed-builds = Approved builds

# squid/bot/settings/screen.py:642
bot-settings-view-deleted-role = _Deleted role_ ({ $role_id })

# squid/bot/settings/screen.py:78
bot-settings-view-deletion-votes = Deletion votes

# squid/bot/settings/screen.py:429
bot-settings-view-edit-emojis = Edit emojis

# squid/bot/settings/screen.py:635
bot-settings-view-emojis = Emojis

# squid/bot/settings/screen.py:68
bot-settings-view-fastest-record-builds = Fastest-record builds

# squid/bot/settings/screen.py:69
bot-settings-view-first-of-a-kind-builds = First-of-a-kind builds

# squid/bot/settings/personal.py:110, squid/bot/settings/screen.py:300
bot-settings-view-follow-discord = Follow Discord

# squid/bot/settings/screen.py:543
bot-settings-view-is-not-a-vote-choice = `{ $choice_text }` is not a vote choice.

# squid/bot/settings/screen.py:621, squid/bot/settings/screen.py:633
bot-settings-view-none = _None_

# squid/bot/settings/screen.py:362
bot-settings-view-not-found = _Not found_ ({ $channel_id })

# squid/bot/settings/screen.py:360
bot-settings-view-not-set = _Not set_

# squid/bot/settings/screen.py:672
bot-settings-view-one-choice-emoji-per-line = One `choice | emoji` per line

# squid/bot/settings/screen.py:79
bot-settings-view-polls = Polls

# squid/bot/settings/screen.py:437
bot-settings-view-reset = Reset

# squid/bot/settings/screen.py:636
bot-settings-view-role-multipliers = Role multipliers

# squid/bot/settings/personal.py:69, squid/bot/settings/screen.py:272
bot-settings-view-server-settings = Server settings

# squid/bot/settings/screen.py:67
bot-settings-view-smallest-record-builds = Smallest-record builds

# squid/bot/settings/screen.py:469
bot-settings-view-that-role-has-been-deleted = That role has been deleted.

# squid/bot/settings/screen.py:464
bot-settings-view-that-role-selection-is-invalid = That role selection is invalid.

# squid/bot/settings/screen.py:477
bot-settings-view-vote-weight-for = Vote weight for { $role_name }

# squid/bot/settings/screen.py:152
bot-settings-view-voting = Voting

# squid/bot/settings/screen.py:404
bot-settings-view-voting-2 = Voting — { $kind_label }

# squid/bot/starboard/render.py:27
bot-starboard-render-no-text-content = -# (no text content)

# squid/bot/starboard/render.py:39
bot-starboard-render-original-message = Original message

# squid/bot/starboard/render.py:44
bot-starboard-render-reactions = { " " }({ $count } reactions)

# squid/bot/starboard/render.py:31
bot-starboard-render-replying-to-message = -# Replying to message `{ $message_id }`

# squid/bot/starboard/screen.py:103
bot-starboard-screen-boards = Boards

# squid/bot/starboard/screen.py:345
bot-starboard-screen-cancel = Cancel

# squid/bot/starboard/screen.py:376
bot-starboard-screen-channel = Channel

# squid/bot/starboard/screen.py:105
bot-starboard-screen-create = Create

# squid/bot/starboard/screen.py:150, squid/bot/starboard/screen.py:406
bot-starboard-screen-create-starboard = Create starboard

# squid/bot/starboard/screen.py:290
bot-starboard-screen-created-starboard = Created starboard **{ $created_name }**.

# squid/bot/starboard/screen.py:344
bot-starboard-screen-delete = Delete

# squid/bot/starboard/screen.py:245
bot-starboard-screen-delete-board = Delete board

# squid/bot/starboard/screen.py:130, squid/bot/starboard/screen.py:361
bot-starboard-screen-delete-starboard = Delete starboard

# squid/bot/starboard/screen.py:422
bot-starboard-screen-direction = Direction

# squid/bot/starboard/screen.py:426
bot-starboard-screen-down = Down

# squid/bot/starboard/screen.py:213
bot-starboard-screen-edit-role-weight = Edit role weight

# squid/bot/starboard/screen.py:420
bot-starboard-screen-emoji = Emoji

# squid/bot/starboard/screen.py:179, squid/bot/starboard/screen.py:379
bot-starboard-screen-emojis = Emojis

# squid/bot/starboard/screen.py:135
bot-starboard-screen-loading-starboards = Loading starboards.

# squid/bot/starboard/screen.py:429, squid/bot/starboard/screen.py:436
bot-starboard-screen-multiplier = Multiplier

# squid/bot/starboard/screen.py:408
bot-starboard-screen-name = Name

# squid/bot/starboard/screen.py:377, squid/bot/starboard/screen.py:414
bot-starboard-screen-post-threshold = Post threshold

# squid/bot/starboard/screen.py:378
bot-starboard-screen-removal-threshold = Removal threshold

# squid/bot/starboard/screen.py:210
bot-starboard-screen-role-weights = Role weights

# squid/bot/starboard/screen.py:164
bot-starboard-screen-settings = Settings

# squid/bot/starboard/screen.py:116
bot-starboard-screen-starboard-configuration = Starboard configuration

# squid/bot/starboard/screen.py:365
bot-starboard-screen-starboard-deleted = Starboard deleted.

# squid/bot/starboard/screen.py:100
bot-starboard-screen-starboards = Starboards

# squid/bot/starboard/screen.py:425
bot-starboard-screen-up = Up

# squid/bot/catalogue/browse.py:389, squid/bot/catalogue/browse.py:432
bot-submission-build-browse-approve = Approve

# squid/bot/catalogue/browse.py:562
bot-submission-build-browse-build-catalogue = Build catalogue

# squid/bot/catalogue/browse.py:1289, squid/bot/catalogue/build_records.py:156
bot-submission-build-browse-build-id = Build ID

# squid/bot/catalogue/browse.py:440
bot-submission-build-browse-cancel = Cancel

# squid/bot/catalogue/schematics/tools.py:352
bot-submission-build-browse-conversion-report = Conversion report: { $loss_summary }

# squid/bot/catalogue/schematics/tools.py:101, squid/bot/catalogue/schematics/tools.py:361
bot-submission-build-browse-convert-schematic = Other format or version

# squid/bot/catalogue/schematics/tools.py:79
bot-submission-build-browse-download-result = Download result

# squid/bot/catalogue/schematics/tools.py:96
bot-submission-build-browse-download-schematic = Download

# squid/bot/catalogue/browse.py:351
bot-submission-build-browse-edit = Edit

# squid/bot/catalogue/browse.py:1287
bot-submission-build-browse-open-build = Open build

# squid/bot/catalogue/browse.py:797
bot-submission-build-browse-open-by-id = Open by ID

# squid/bot/catalogue/schematics/tools.py:364
bot-submission-build-browse-output-format = Output format

# squid/bot/catalogue/browse.py:398, squid/bot/catalogue/browse.py:434
bot-submission-build-browse-reject = Reject

# squid/bot/catalogue/schematics/tools.py:124
bot-submission-build-browse-render-schematic = Preview image

# squid/bot/catalogue/schematics/tools.py:140
bot-submission-build-browse-schematic-info = Details

# squid/bot/catalogue/records.py:323
bot-submission-records-build-kind = Build kind

# squid/bot/catalogue/records.py:202
bot-submission-records-evidence-gaps = Missing evidence

# squid/bot/catalogue/records.py:449
bot-submission-records-lookup-record-category = Lookup record category

# squid/bot/catalogue/records.py:266, squid/bot/catalogue/records.py:484
bot-submission-records-rebuild-records = Rebuild all records

# squid/bot/catalogue/records.py:127
bot-submission-records-record-evidence-gaps = Records missing evidence

# squid/bot/catalogue/records.py:155
bot-submission-records-record-title-diagnostics = Unrecognised record titles

# squid/bot/catalogue/records.py:238
bot-submission-records-records = Record tools

# squid/bot/catalogue/records.py:215
bot-submission-records-title-issues = Unrecognised titles

# squid/bot/catalogue/schematics/presentation.py:113
bot-submission-schematics-and-more-not-listed = -# …and { $count } more not listed.

# squid/bot/catalogue/schematics/presentation.py:57
bot-submission-schematics-data-version = **Data version**: { $version }

# squid/bot/catalogue/schematics/presentation.py:60
bot-submission-schematics-declared-author = **Declared author**: { $author }

# squid/bot/catalogue/schematics/presentation.py:138
bot-submission-schematics-inconclusive = inconclusive

# squid/bot/catalogue/schematics/presentation.py:131
bot-submission-schematics-no = no

# squid/bot/catalogue/schematics/presentation.py:74
bot-submission-schematics-no-preview = **No preview**: { $reason }

# squid/bot/catalogue/schematics/presentation.py:130
bot-submission-schematics-none-observed = none observed

# squid/bot/catalogue/schematics/presentation.py:136
bot-submission-schematics-passed = passed

# squid/bot/catalogue/schematics/presentation.py:71
bot-submission-schematics-signs = **Signs**: { $text }

# squid/bot/catalogue/schematics/presentation.py:126
bot-submission-schematics-tick-gt-after-input = tick { $tick } ({ $duration } gt after input)

# squid/bot/submission/cog.py:247
bot-submission-search-open-this-build-directly = Open this build directly.

# squid/bot/catalogue/search/results.py:794
bot-submission-search-view-build-base-title =
    { "*" }*Build**
    { $build_title } ({ $build_id })
    { "*" }*Record criterion**
    { $criterion } · { $version_scope }

# squid/bot/catalogue/search/results.py:620
bot-submission-search-view-creator = Creator

# squid/bot/catalogue/search/results.py:828
bot-submission-search-view-kind =
    { "*" }*Kind**
    { $kind }

# squid/bot/catalogue/search/results.py:805
bot-submission-search-view-metrics =
    { $fields }
    { "*" }*Metrics**
    { $metrics }

# squid/bot/catalogue/search/results.py:616
bot-submission-search-view-pattern = Pattern

# squid/bot/catalogue/search/results.py:614
bot-submission-search-view-restriction = Restriction

# squid/bot/catalogue/search/results.py:236, squid/bot/chrome.py:268
bot-submission-search-view-retry = Retry

# squid/bot/catalogue/search/results.py:430
bot-submission-search-view-search-results = Search results

# squid/bot/catalogue/search/results.py:618
bot-submission-search-view-showcase-tag = Showcase tag

# squid/bot/catalogue/search/results.py:817
bot-submission-search-view-status =
    { "*" }*Status**
    { $status }

# squid/bot/catalogue/search/results.py:624
bot-submission-search-view-tag = Tag

# squid/bot/catalogue/search/results.py:837
bot-submission-search-view-tags =
    { $fields }
    { "*" }*Tags**
    { $tags }

# squid/bot/catalogue/search/results.py:845
bot-submission-search-view-value =
    { $description }
    { $fields }

# squid/bot/catalogue/search/results.py:622
bot-submission-search-view-version = Version

# squid/bot/catalogue/search/results.py:170
bot-submission-search-view-view-build = Expand

# squid/bot/submission/form.py:161
bot-submission-submit-check-build-size = Check the build dimensions

# squid/bot/submission/form.py:149
bot-submission-submit-check-door-size = Check the door size

# squid/bot/submission/cog.py:364
bot-submission-submit-door-skydoor-or-trapdoor = Door, skydoor, or trapdoor.

# squid/bot/submission/message_intake.py:101
bot-submission-submit-nothing-to-recalculate = Nothing to recalculate

# squid/bot/submission/cog.py:373
bot-submission-submit-the-whole-build-e-g-x-x = Build dimensions as width x height x depth, e.g. `5x7x4`.

# squid/bot/submission/ui/opening.py:98
bot-submission-ui-opening-cannot-edit-this-build = Cannot edit this build

# squid/bot/submission/ui/build_edit.py:434
bot-submission-ui-views-apply-changes = Apply changes

# squid/bot/submission/ui/build_edit.py:441
bot-submission-ui-views-back = Back

# squid/bot/submission/ui/build_edit.py:467, squid/bot/submission/ui/volume.py:85
bot-submission-ui-views-cancel = Cancel

# squid/bot/submission/ui/build_edit.py:347
bot-submission-ui-views-edit-build = Edit build

# squid/bot/submission/ui/build_edit.py:336, squid/bot/submission/ui/recalculation.py:62
bot-submission-ui-views-no-changes-to-review-yet = No changes to review yet.

# squid/bot/submission/ui/build_edit.py:465
bot-submission-ui-views-reload-latest = Reload latest

# squid/bot/submission/ui/build_edit.py:447
bot-submission-ui-views-review-changes = Review changes

# squid/bot/tags_view.py:279
bot-tags-view-add-restriction-alias = Add restriction alias

# squid/bot/tags_view.py:520
bot-tags-view-approve = Approve

# squid/bot/tags_view.py:522
bot-tags-view-archive = Archive

# squid/bot/tags_view.py:432
bot-tags-view-cancel = Cancel

# squid/bot/tags_view.py:178
bot-tags-view-catalogue = Catalogue

# squid/bot/tags_view.py:333
bot-tags-view-choose-official-tag = Choose the official tag

# squid/bot/tags_view.py:431
bot-tags-view-confirm = Confirm

# squid/bot/tags_view.py:202
bot-tags-view-confirm-action =
    { $action ->
        [approve] Approve **{ $tag_name }**?
        [reject] Reject **{ $tag_name }**?
       *[archive] Archive **{ $tag_name }**?
    }

# squid/bot/tags_view.py:335
bot-tags-view-confirm-mapping = Map { $count } builds to this tag

# squid/bot/tags_view.py:210
bot-tags-view-confirm-tag-moderation = Confirm tag moderation

# squid/bot/tags_view.py:529
bot-tags-view-display-name = Display name

# squid/bot/tags_view.py:314
bot-tags-view-drop-unofficial = Remove from builds

# squid/bot/tags_view.py:370
bot-tags-view-dropped = Removed **{ $name }** from { $removed } builds.

# squid/bot/tags_view.py:364
bot-tags-view-dropped-partly = Removed **{ $name }** from { $removed } builds. { $failed } could not change: { $builds }

# squid/bot/tags_view.py:510
bot-tags-view-id = ID

# squid/bot/tags_view.py:511
bot-tags-view-kind = Kind

# squid/bot/tags_view.py:215
bot-tags-view-loading-tags = Loading tags.

# squid/bot/tags_view.py:307
bot-tags-view-map-unofficial = Map to official tag…

# squid/bot/tags_view.py:353
bot-tags-view-mapped = Mapped **{ $name }** to **{ $tag_name }** on { $mapped } builds.

# squid/bot/tags_view.py:347
bot-tags-view-mapped-partly = Mapped **{ $name }** to **{ $tag_name }** on { $mapped } builds. { $failed } could not take the tag, such as an edition conflict: { $builds }

# squid/bot/tags_view.py:471
bot-tags-view-moderated =
    { $action ->
        [approve] Approved **{ $tag_name }**.
        [reject] Rejected **{ $tag_name }**.
       *[archive] Archived **{ $tag_name }**.
    }

# squid/bot/tags_view.py:181
bot-tags-view-moderation = Moderation

# squid/bot/tags_view.py:284
bot-tags-view-new-alias = New alias

# squid/bot/tags_view.py:136
bot-tags-view-no-public-build-tags-are-available = No public build tags are available.

# squid/bot/tags_view.py:179
bot-tags-view-propose = Propose

# squid/bot/tags_view.py:527
bot-tags-view-propose-showcase-tag = Propose showcase tag

# squid/bot/tags_view.py:243
bot-tags-view-propose-tag = Propose tag

# squid/bot/tags_view.py:135
bot-tags-view-published-build-tags = Published build tags

# squid/bot/tags_view.py:514
bot-tags-view-query-field = Query field

# squid/bot/tags_view.py:547
bot-tags-view-query-field-help = Used in search expressions. Leave empty to derive it from the name.

# squid/bot/tags_view.py:546
bot-tags-view-query-field-override = Advanced: query field

# squid/bot/tags_view.py:521
bot-tags-view-reject = Reject

# squid/bot/tags_view.py:394
bot-tags-view-restriction-alias-added = Restriction alias added.

# squid/bot/tags_view.py:186
bot-tags-view-restriction-aliases = Restriction aliases

# squid/bot/tags_view.py:417
bot-tags-view-tag-is-awaiting-staff-approval = Tag #{ $tag_id } is awaiting staff approval.

# squid/bot/tags_view.py:158
bot-tags-view-tag-proposals-awaiting-review = Tag proposals awaiting review

# squid/bot/tags_view.py:183
bot-tags-view-unofficial = Unofficial names

# squid/bot/tags_view.py:172
bot-tags-view-unofficial-empty = Every build tag name matches an official tag.

# squid/bot/tags_view.py:300
bot-tags-view-unofficial-help = Map this name to an official tag to give its { $count } builds that tag instead. Each build gets an edit in its history.

# squid/bot/tags_view.py:490
bot-tags-view-unofficial-summary =
    { $kind ->
        [restriction] Restriction
        [pattern] Pattern
       *[showcase] Tag
    } · { $count ->
        [one] 1 build
       *[other] { $count } builds
    }

# squid/bot/tags_view.py:171
bot-tags-view-unofficial-title = Names that match no official tag

# squid/bot/tags_view.py:513
bot-tags-view-value = Value

# squid/bot/tags_view.py:531
bot-tags-view-value-type = Value type

# squid/bot/chrome.py:272
bot-ui-add = Add

# squid/bot/chrome.py:233
bot-ui-and-more = …and { $count } more.

# squid/bot/chrome.py:260
bot-ui-apply = Apply

# squid/bot/chrome.py:252, squid/bot/help_cog.py:195
bot-ui-back = Back

# squid/bot/chrome.py:259
bot-ui-cancel = Cancel

# squid/bot/chrome.py:254
bot-ui-close = Close

# squid/bot/chrome.py:258
bot-ui-confirm = Confirm

# squid/bot/chrome.py:243
bot-ui-continue-session = Continue Session

# squid/bot/chrome.py:257
bot-ui-download = Download

# squid/bot/chrome.py:273
bot-ui-edit = Edit

# squid/bot/chrome.py:278
bot-ui-finish = Finish

# squid/bot/chrome.py:253
bot-ui-home = Home

# squid/bot/chrome.py:239
bot-ui-live-updates-paused-press-any-control-to = Live updates paused — press any control to resume.

# squid/bot/chrome.py:276
bot-ui-move-down = Move down

# squid/bot/chrome.py:275
bot-ui-move-up = Move up

# squid/bot/chrome.py:251
bot-ui-next = Next

# squid/bot/chrome.py:264
bot-ui-no-results = No results

# squid/bot/chrome.py:279
bot-ui-not-answered-yet = Not answered yet

# squid/bot/chrome.py:256
bot-ui-off = Off

# squid/bot/chrome.py:255
bot-ui-on = On

# squid/bot/ui.py:65
bot-ui-open-link = Open link

# squid/bot/chrome.py:280
bot-ui-page-of = Page { $page } of { $pages }

# squid/bot/chrome.py:250
bot-ui-previous = Previous

# squid/bot/chrome.py:274
bot-ui-remove = Remove

# squid/bot/chrome.py:277
bot-ui-review = Review

# squid/bot/chrome.py:261
bot-ui-save = Save

# squid/bot/chrome.py:263
bot-ui-search = Search

# squid/bot/chrome.py:244
bot-ui-sent-by-direct-message = Sent by direct message.

# squid/bot/chrome.py:281
bot-ui-split-page-part = Page too big to fit · part { $part } of { $parts }

# squid/bot/chrome.py:245
bot-ui-this-reply-is-too-private-for-a = This reply is too private for a channel, and your direct messages are closed. Run the command in a direct message, or allow direct messages and retry.

# squid/bot/chrome.py:235
bot-ui-this-session-has-ended = This session has ended.

# squid/bot/chrome.py:242
bot-ui-this-session-is-about-to-expire = This session is about to expire.

# squid/bot/chrome.py:12
bot-ui-try-again-in-seconds = Try again in { $whole } seconds.

# squid/bot/chrome.py:262
bot-ui-unsaved-changes = Unsaved changes

# squid/bot/chrome.py:238
bot-ui-working = Working…

# squid/bot/chrome.py:236
bot-ui-you-can-t-do-that-right-now = You can't do that right now.

# squid/bot/chrome.py:271
bot-ui-you-chose = You chose { $label }.

# squid/bot/accounts/cog.py:136
bot-verify-doesn-t-have-a-creator-page = { $user } doesn't have a creator page.

# squid/bot/accounts/creator_page.py:69
bot-verify-hidden-creator-page = Hidden creator page

# squid/bot/accounts/creator_page.py:47, squid/bot/accounts/portfolio.py:132, squid/bot/accounts/portfolio.py:151
bot-verify-that-creator-page-could-not-be-found = That creator page could not be found.

# squid/bot/version_tracking_cog.py:151
bot-version-tracking-add-minecraft-version = Add Minecraft version

# squid/bot/version_tracking_cog.py:69
bot-version-tracking-add-version = Add version

# squid/bot/version_tracking_cog.py:92
bot-version-tracking-added = Added { $version }.

# squid/bot/catalogue/records.py:456, squid/bot/version_tracking_cog.py:158
bot-version-tracking-bedrock = Bedrock

# squid/bot/catalogue/records.py:452, squid/bot/tags_view.py:512, squid/bot/tags_view.py:537, squid/bot/version_tracking_cog.py:154, squid/bot/version_tracking_cog.py:52
bot-version-tracking-edition = Edition

# squid/bot/catalogue/records.py:455, squid/bot/version_tracking_cog.py:157
bot-version-tracking-java = Java

# squid/bot/version_tracking_cog.py:62
bot-version-tracking-loading-versions = Loading versions.

# squid/bot/version_tracking_cog.py:161, squid/bot/version_tracking_cog.py:51
bot-version-tracking-version = Version

# squid/bot/version_tracking_cog.py:134
bot-version-tracking-version-added-successfully = Version added successfully: { $version }

# squid/bot/voting/actors.py:26
bot-voting-actors-that-vote-is-already-closed = That vote is already closed.

# squid/bot/voting/actors.py:27
bot-voting-actors-you-do-not-have-a-trusted-role = You do not have a trusted role.

# squid/bot/voting/controls.py:81
bot-voting-controls-close-poll = Close poll

# squid/bot/voting/controls.py:179
bot-voting-controls-poll-closed = Poll closed.

# squid/bot/voting/poll_wizard.py:492
bot-voting-poll-wizard-cancel = Cancel

# squid/bot/voting/poll_wizard.py:353
bot-voting-poll-wizard-closes-after = Closes after

# squid/bot/voting/poll_wizard.py:255, squid/bot/voting/poll_wizard.py:429
bot-voting-poll-wizard-create-a-poll = Create a poll

# squid/bot/voting/poll_wizard.py:90
bot-voting-poll-wizard-day =
    { $count ->
        [one] { $count } day
       *[other] { $count } days
    }

# squid/bot/voting/poll_wizard.py:37
bot-voting-poll-wizard-days = 3 days

# squid/bot/voting/poll_wizard.py:38
bot-voting-poll-wizard-days-2 = 7 days

# squid/bot/voting/poll_wizard.py:297
bot-voting-poll-wizard-duration = Duration

# squid/bot/voting/poll_wizard.py:182, squid/bot/voting/poll_wizard.py:359
bot-voting-poll-wizard-every-server = Every server

# squid/bot/voting/poll_wizard.py:56
bot-voting-poll-wizard-hidden-until-close = Hidden until Close

# squid/bot/voting/poll_wizard.py:33
bot-voting-poll-wizard-hour = 1 hour

# squid/bot/voting/poll_wizard.py:100
bot-voting-poll-wizard-hour-2 =
    { $count ->
        [one] { $count } hour
       *[other] { $count } hours
    }

# squid/bot/voting/poll_wizard.py:34
bot-voting-poll-wizard-hours = 6 hours

# squid/bot/voting/poll_wizard.py:35
bot-voting-poll-wizard-hours-2 = 12 hours

# squid/bot/voting/poll_wizard.py:36
bot-voting-poll-wizard-hours-3 = 24 hours

# squid/bot/voting/poll_wizard.py:46
bot-voting-poll-wizard-live-anonymous = Live Anonymous

# squid/bot/voting/poll_wizard.py:51
bot-voting-poll-wizard-live-public = Live Public

# squid/bot/voting/poll_wizard.py:299
bot-voting-poll-wizard-m-h-d = 30m, 2h15m, 2 days

# squid/bot/voting/poll_wizard.py:111
bot-voting-poll-wizard-minute =
    { $count ->
        [one] { $count } minute
       *[other] { $count } minutes
    }

# squid/bot/voting/poll_wizard.py:265
bot-voting-poll-wizard-options-one-per-line = Choices (commas or one per line)

# squid/bot/voting/poll_wizard.py:467
bot-voting-poll-wizard-poll-cancelled = Poll cancelled.

# squid/bot/voting/poll_wizard.py:322
bot-voting-poll-wizard-poll-settings = Poll settings

# squid/bot/voting/poll_wizard.py:259
bot-voting-poll-wizard-question = Question

# squid/bot/voting/poll_wizard.py:331
bot-voting-poll-wizard-question-and-options = Question and options

# squid/bot/voting/poll_wizard.py:312
bot-voting-poll-wizard-reach = Reach

# squid/bot/voting/poll_wizard.py:358
bot-voting-poll-wizard-reaches = Reaches

# squid/bot/voting/poll_wizard.py:434
bot-voting-poll-wizard-review-poll = Review poll

# squid/bot/voting/poll_wizard.py:177
bot-voting-poll-wizard-this-server = This server

# squid/bot/voting/poll_wizard.py:285, squid/bot/voting/poll_wizard.py:350
bot-voting-poll-wizard-visibility = Visibility

# squid/bot/voting/poll_wizard.py:335
bot-voting-poll-wizard-visibility-and-duration = Visibility and duration

# squid/bot/voting/cog.py:353
bot-voting-vote-cannot-vote-on-this-message = Cannot vote on this message

# squid/bot/voting/cog.py:365
bot-voting-vote-deletion-vote-opened = Deletion vote opened.

# squid/bot/voting/cog.py:174
bot-voting-vote-you-may-no-longer-publish-a-poll = You may no longer publish a poll to every server.

# squid/bot/catalogue/browse.py:1254
browse-query-all-builds = All builds

# squid/bot/catalogue/browse.py:1254
browse-query-all-records = All records

# squid/bot/catalogue/browse.py:865
browse-query-summary = { $query } · { $sort }

# squid/bot/catalogue/browse.py:322
build-actions-less = Less

# squid/bot/catalogue/browse.py:322
build-actions-more = More

# squid/bot/submission/attachments.py:63
build-attachment-type-rejected = `{ $filename }` is not a file type this command accepts.

# squid/bot/submission/attachments.py:69
build-attachment-types-help = Attach an image, a video, or a Minecraft schematic file.

# squid/bot/catalogue/browse.py:792
build-browse-all-builds = Builds

# squid/bot/catalogue/browse.py:795
build-browse-record-tools = Record tools

# squid/bot/catalogue/browse.py:793
build-browse-records = Records

# squid/bot/catalogue/browse.py:374
build-browse-view-web = View build on web

# squid/bot/catalogue/browse.py:811
build-browse-web = Browse on web

# squid/bot/catalogue/browse.py:869
build-browser-close-search = Done

# squid/bot/catalogue/browse.py:871
build-browser-edit-search = Edit search

# squid/bot/submission/build_card.py:319
build-card-compatibility = Compatibility

# squid/bot/submission/build_card.py:535
build-card-configuration = Configuration { $index }

# squid/bot/submission/build_card.py:322
build-card-credits = Credits

# squid/bot/submission/build_card.py:501
build-card-directional-fixes = **Directional** with known fixes for each direction.

# squid/bot/submission/build_card.py:102
build-card-duplicate-identical = byte-identical file

# squid/bot/submission/build_card.py:104
build-card-duplicate-near = near structural match

# squid/bot/submission/build_card.py:115
build-card-duplicate-source = from { $filenames_text }

# squid/bot/submission/build_card.py:103
build-card-duplicate-structural-match = same structure, moved or rotated

# squid/bot/submission/build_card.py:124, squid/bot/submission/build_card.py:138
build-card-evidence-omitted = …and { $count } more

# squid/bot/submission/build_card.py:113
build-card-extra-source = and { $extra } more

# squid/bot/submission/build_card.py:90
build-card-field-attachment-issues = ⚠ Attachment issues

# squid/bot/submission/build_card.py:69
build-card-field-closing = Closing Time

# squid/bot/submission/build_card.py:73
build-card-field-closing-reset = Closing Reset Time

# squid/bot/submission/build_card.py:82
build-card-field-command = Command

# squid/bot/submission/build_card.py:78
build-card-field-completion = Date Of Completion

# squid/bot/submission/build_card.py:67
build-card-field-configuration-volumes = Configuration volumes

# squid/bot/submission/build_card.py:81
build-card-field-coordinates = Coordinates

# squid/bot/submission/build_card.py:77
build-card-field-creators = Creators

# squid/bot/submission/build_card.py:62
build-card-field-dimensions = Build dimensions

# squid/bot/submission/build_card.py:89
build-card-field-duplicate = ⚠ Possible duplicate

# squid/bot/submission/build_card.py:74
build-card-field-extension = Extension Time

# squid/bot/submission/build_card.py:86
build-card-field-images = Images

# squid/bot/submission/build_card.py:68
build-card-field-opening = Opening Time

# squid/bot/submission/build_card.py:72
build-card-field-opening-reset = Opening Reset Time

# squid/bot/submission/build_card.py:66
build-card-field-reported-dimensions = Reported dimensions

# squid/bot/submission/build_card.py:75
build-card-field-retraction = Retraction Time

# squid/bot/submission/build_card.py:64
build-card-field-sample-dimensions = Sample dimensions

# squid/bot/submission/build_card.py:65
build-card-field-sample-volume = Sample volume

# squid/bot/submission/build_card.py:84
build-card-field-schematic = Schematic

# squid/bot/submission/build_card.py:80
build-card-field-server = Server

# squid/bot/submission/build_card.py:79
build-card-field-sponsor = Sponsoring Server

# squid/bot/submission/build_card.py:87
build-card-field-sponsor-site = Sponsor Website

# squid/bot/submission/build_card.py:88
build-card-field-submitted-schematics = Submitted schematic links

# squid/bot/submission/build_card.py:76
build-card-field-versions = Versions

# squid/bot/submission/build_card.py:85
build-card-field-videos = Videos

# squid/bot/submission/build_card.py:71
build-card-field-visible-closing = Visible Closing Time

# squid/bot/submission/build_card.py:70
build-card-field-visible-opening = Visible Opening Time

# squid/bot/submission/build_card.py:63
build-card-field-volume = Volume

# squid/bot/submission/build_card.py:91
build-card-field-volume-discrepancy = ⚠ Volume discrepancy

# squid/bot/submission/build_card.py:83
build-card-field-world-download = World Download

# squid/bot/submission/build_card.py:499
build-card-locational-fixes = **Locational** with known fixes for each location.

# squid/bot/submission/build_card.py:607
build-card-paper-server = Public Paper server

# squid/bot/submission/build_card.py:288
build-card-predecessor = Based on #{ $predecessor_id } · { $iteration_note }

# squid/bot/submission/build_card.py:370, squid/bot/submission/build_card.py:386
build-card-resources = Resources

# squid/bot/submission/build_card.py:292
build-card-review-warnings = Review warnings

# squid/bot/submission/build_card.py:299
build-card-size-performance = Size & performance

# squid/bot/submission/build_card.py:320, squid/bot/submission/build_card.py:92
build-card-tags = Tags

# squid/bot/submission/build_card.py:623
build-card-unknown-version = Unknown

# squid/bot/submission/ui/category_change.py:96
build-category-choose = Choose the new build kind

# squid/bot/submission/ui/category_change.py:242
build-category-closing-ticks = Closing time (game ticks)

# squid/bot/submission/ui/category_change.py:138
build-category-confirm = Change build kind

# squid/bot/submission/ui/category_change.py:79
build-category-conflict = This build changed. Open the build kind editor again to review the latest build.

# squid/bot/submission/ui/category_change.py:71
build-category-current = Current build kind: { $current }

# squid/bot/submission/ui/category_change.py:107
build-category-destination = New build kind: { $destination }

# squid/bot/submission/ui/category_change.py:256
build-category-door-timings = Door timings

# squid/bot/submission/ui/category_change.py:125
build-category-edit-details = Edit new details

# squid/bot/submission/ui/category_change.py:131
build-category-edit-timings = Edit door timings

# squid/bot/submission/ui/category_change.py:211
build-category-extension-ticks = Extension (game ticks)

# squid/bot/submission/ui/category_change.py:73
build-category-heading = Change build kind for build #{ $build_id }

# squid/bot/submission/ui/category_change.py:269
build-category-history = Change build kind

# squid/bot/submission/ui/category_change.py:230
build-category-new-details = New build kind details

# squid/bot/submission/ui/category_change.py:241
build-category-opening-ticks = Opening time (game ticks)

# squid/bot/submission/ui/category_change.py:115
build-category-preserved = The build ID, credits, links, overall dimensions, and tags carry over. Facts specific to the old build kind stay in edit history.

# squid/bot/submission/ui/category_change.py:216
build-category-retraction-ticks = Retraction (game ticks)

# squid/bot/submission/ui/category_change.py:67
build-category-saved = Build kind changed.

# squid/bot/submission/ui/category_change.py:244
build-category-visible-closing-ticks = Visible closing time (game ticks)

# squid/bot/submission/ui/category_change.py:243
build-category-visible-opening-ticks = Visible opening time (game ticks)

# squid/bot/catalogue/build_feedback.py:256, squid/bot/submission/cog.py:514
build-compatibility-fails = Does not work

# squid/bot/submission/cog.py:531
build-compatibility-report-pending = Thanks! Your result shows once a maintainer or moderator confirms it.

# squid/bot/submission/cog.py:527
build-compatibility-report-saved = Compatibility report saved.

# squid/bot/catalogue/build_feedback.py:255, squid/bot/submission/cog.py:513
build-compatibility-works = Works

# squid/bot/catalogue/browse.py:1200
build-creators-heading = Creators of { $title }

# squid/bot/catalogue/browse.py:1226
build-credit-choice = Explore creators

# squid/bot/catalogue/browse.py:1217
build-credit-open-page = Open creator page

# squid/bot/catalogue/browse.py:1219
build-credit-portfolio = Explore this credited name

# squid/bot/catalogue/browse.py:1221
build-credit-search-name = Builds credited to this name

# squid/bot/submission/ui/saved_drafts.py:87
build-drafts-account-changed = Your linked account changed. Reopen this list with /build drafts.

# squid/bot/submission/ui/saved_drafts.py:124
build-drafts-build-log = Build-log posts

# squid/bot/submission/ui/saved_drafts.py:181
build-drafts-detected = **Builds found in your build-log posts**

# squid/bot/submission/ui/saved_drafts.py:212
build-drafts-edited = Edited { $updated }

# squid/bot/submission/ui/saved_drafts.py:68
build-drafts-empty = You have no drafts in progress. Start one with `/build submit`.

# squid/bot/submission/ui/saved_drafts.py:67
build-drafts-inbox-empty = No drafts are waiting for staff correction.

# squid/bot/submission/ui/saved_drafts.py:123
build-drafts-list = Saved drafts

# squid/bot/submission/ui/saved_drafts.py:150
build-drafts-open = Open

# squid/bot/submission/ui/saved_drafts.py:185
build-drafts-review = Review

# squid/bot/submission/ui/saved_drafts.py:204
build-drafts-state-creating = Creating the build

# squid/bot/submission/ui/saved_drafts.py:210
build-drafts-state-editing = In progress

# squid/bot/submission/ui/saved_drafts.py:208
build-drafts-state-needs-changes = Needs changes

# squid/bot/submission/ui/saved_drafts.py:206
build-drafts-state-waiting = Waiting for files

# squid/bot/submission/ui/saved_drafts.py:179
build-drafts-uncategorized = **Build-log post with a build that needs a build kind**

# squid/core/builds/application/durations.py:32
build-duration-game-ticks = { NUMBER($ticks) } gt

# squid/core/builds/application/durations.py:31
build-duration-seconds = { NUMBER($seconds, maximumFractionDigits: 2) } s

# squid/bot/submission/ui/compatibility.py:68
build-edit-add-range = Add release or range

# squid/bot/submission/ui/build_edit.py:354
build-edit-comment = Public edit comment (optional)

# squid/bot/submission/ui/compatibility.py:59
build-edit-editions = Editions

# squid/bot/submission/ui/compatibility.py:165
build-edit-exclude = Exclude

# squid/bot/voting/rendering.py:135
build-edit-field-approximate = { $base } is approximate

# squid/bot/voting/rendering.py:144
build-edit-field-closing = Closing time

# squid/bot/voting/rendering.py:139
build-edit-field-credits = Credits

# squid/bot/voting/rendering.py:138
build-edit-field-description = Description

# squid/bot/voting/rendering.py:140
build-edit-field-dimensions = Build dimensions

# squid/bot/voting/rendering.py:137
build-edit-field-display-name = Name

# squid/bot/voting/rendering.py:141
build-edit-field-door-dimensions = Door size

# squid/bot/voting/rendering.py:150
build-edit-field-files = Files

# squid/bot/voting/rendering.py:148
build-edit-field-links = Links

# squid/bot/voting/rendering.py:143
build-edit-field-opening = Opening time

# squid/bot/voting/rendering.py:142
build-edit-field-reported-volume = Volume

# squid/bot/voting/rendering.py:149
build-edit-field-verified = Details checked

# squid/bot/voting/rendering.py:147
build-edit-field-versions = Versions

# squid/bot/voting/rendering.py:146
build-edit-field-visible-closing = Visible closing time

# squid/bot/voting/rendering.py:145
build-edit-field-visible-opening = Visible opening time

# squid/bot/submission/ui/compatibility.py:151
build-edit-first-release = Starting release

# squid/core/builds/form/manifest.py:594
build-edit-form-about = About this build

# squid/core/builds/form/manifest.py:969
build-edit-form-command = Command to get there

# squid/core/builds/form/manifest.py:968
build-edit-form-coordinates = Coordinates

# squid/core/builds/form/manifest.py:952
build-edit-form-images = Image links

# squid/core/builds/form/manifest.py:962, squid/core/builds/form/manifest.py:964
build-edit-form-links-location = Links and location

# squid/core/builds/form/manifest.py:914
build-edit-form-one-per-line = One link per line.

# squid/core/builds/form/manifest.py:967
build-edit-form-server = Server address

# squid/core/builds/form/manifest.py:249
build-edit-form-versions = Minecraft versions

# squid/core/builds/form/manifest.py:953
build-edit-form-videos = Video links

# squid/core/builds/form/manifest.py:954
build-edit-form-world-downloads = World download links

# squid/bot/submission/ui/build_edit.py:186
build-edit-history-fields = Edit build fields

# squid/bot/submission/ui/build_edit.py:556
build-edit-history-save = Save build changes

# squid/bot/submission/ui/compatibility.py:164
build-edit-include = Include

# squid/bot/submission/ui/compatibility.py:161
build-edit-include-exclude = Include or exclude

# squid/bot/submission/ui/compatibility.py:155
build-edit-last-release = Ending release (for a closed range)

# squid/bot/submission/ui/build_edit.py:501
build-edit-pattern-edition = This pattern does not apply to the selected Minecraft edition.

# squid/bot/submission/ui/compatibility.py:146
build-edit-release-between = Between releases

# squid/bot/submission/ui/compatibility.py:141
build-edit-release-exact = Exact release

# squid/bot/submission/ui/compatibility.py:143
build-edit-release-onward = From release onward

# squid/bot/submission/ui/compatibility.py:138
build-edit-release-range = Release range

# squid/bot/submission/ui/compatibility.py:36
build-edit-release-unknown = Release unknown

# squid/bot/submission/ui/compatibility.py:78
build-edit-remove-range = Remove release or range…

# squid/bot/submission/ui/build_edit.py:570
build-edit-review-queued = Submitted for review as vote #{ $vote_id }.

# squid/bot/submission/ui/build_edit.py:485
build-edit-search-destination = Add a pattern to build #{ $build_id }

# squid/bot/submission/ui/build_edit.py:457
build-edit-search-patterns = Search patterns

# squid/bot/submission/ui/build_edit.py:494
build-edit-search-unavailable = Return to the editor before adding a pattern.

# squid/bot/submission/ui/build_edit.py:432
build-edit-submit-for-review = Submit for review

# squid/core/builds/form/manifest.py:526
build-edit-verify-details = I've verified all the build details

# squid/core/builds/form/manifest.py:528
build-edit-verify-details-help = Once this edit is applied, 🤖 will disappear from the title.

# squid/bot/voting/rendering.py:174
build-edit-volume = { $value } blocks

# squid/bot/voting/rendering.py:126
build-edit-vote-title = Proposed edit

# squid/bot/submission/ui/controls.py:34
build-editor-build-deleted = That build no longer exists.

# squid/bot/submission/ui/build_edit.py:60
build-editor-category-changed = This build's kind changed. Open a new editor.

# squid/bot/submission/ui/build_edit.py:328
build-editor-concurrent-change = This build changed while you were editing. Reload the latest version; your staged changes will be discarded.

# squid/bot/submission/ui/opening.py:99
build-editor-edit-access-required = Only the build's submitter or a trusted staff member can edit it.

# squid/bot/submission/ui/build_edit.py:614
build-editor-edit-access-required-views = Only the build's submitter or a trusted staff member can edit it.

# squid/bot/submission/ui/build_edit.py:345
build-editor-edit-tags = Edit tags

# squid/bot/submission/ui/build_edit.py:309
build-editor-expired = This editor expired. Unsaved changes were discarded.

# squid/bot/submission/ui/build_edit.py:394
build-editor-open-new-editor = Open new editor

# squid/bot/submission/ui/build_edit.py:319
build-editor-reloaded-discarded-changes = Fresh editor loaded. Unsaved changes from the previous editor were discarded.

# squid/bot/submission/ui/build_edit.py:338
build-editor-review-hint = Review the changed values below.

# squid/bot/submission/ui/build_edit.py:340
build-editor-staging-hint = Edit each section, then review and save. Changes are not saved yet.

# squid/bot/submission/ui/build_edit.py:178
build-editor-stale-form = These answers changed while the form was open. Open it again.

# squid/bot/submission/ui/sections.py:633
build-editor-ticks-placeholder = 30gt, 15rt, or 1.5s

# squid/bot/catalogue/browse.py:1011, squid/bot/catalogue/browse.py:854
build-id-not-visible = No visible build has that ID.

# squid/bot/submission/build_card.py:333
build-import-needs-verification = 🤖 A language model imported these build details. Verification is pending.

# squid/core/builds/application/input.py:46
build-input-extender-orientation = Choose Horizontal, Up, or Down.

# squid/core/builds/application/input.py:23
build-input-time-invalid = Enter a time such as 30gt, 15rt, or 1.5s.

# squid/core/builds/application/input.py:19
build-input-time-unit = Add a unit: gt for game ticks, rt for redstone ticks, or s for seconds.

# squid/bot/catalogue/browse.py:332
build-lineage-action = Design lineage

# squid/bot/catalogue/browse.py:563
build-list-empty = No builds are available.

# squid/bot/posts/renderers.py:55
build-post-creators = Creators

# squid/bot/catalogue/browse.py:366, squid/bot/posts/renderers.py:65
build-post-report = Report

# squid/bot/catalogue/browse.py:359, squid/bot/posts/renderers.py:60
build-post-versions = Versions

# squid/bot/submission/message_intake.py:173
build-recalculation-candidate = Recalculation candidate { $number }: review and choose its target build.

# squid/bot/submission/message_intake.py:168
build-recalculation-empty = No build candidates were inferred. Existing builds were preserved.

# squid/bot/submission/message_intake.py:179
build-recalculation-review = Review changes

# squid/bot/catalogue/browse.py:293
build-records-action = Records

# squid/bot/catalogue/build_feedback.py:94
build-report-category = Which build kind does it belong to?

# squid/bot/catalogue/build_feedback.py:106
build-report-heading = Report { $title }

# squid/bot/catalogue/build_feedback.py:115
build-report-incorrect-data = Incorrect data

# squid/bot/catalogue/build_feedback.py:79
build-report-incorrect-data-title = Report incorrect data

# squid/bot/catalogue/build_feedback.py:108
build-report-intro = What is wrong with this build? To say whether it works in a Minecraft release, use Versions instead.

# squid/bot/catalogue/build_feedback.py:127
build-report-invalid = Not a real build

# squid/bot/catalogue/build_feedback.py:104
build-report-invalid-title = Report a build that isn't real

# squid/bot/catalogue/build_feedback.py:74
build-report-note = Anything moderators should know?

# squid/bot/catalogue/build_feedback.py:68
build-report-sent = Thanks. Moderators will look at your report.

# squid/bot/catalogue/build_feedback.py:83
build-report-what-is-wrong = What is wrong?

# squid/bot/catalogue/build_feedback.py:84
build-report-what-is-wrong-help = For example: the door is 3x3, not 2x2.

# squid/bot/catalogue/build_feedback.py:121
build-report-wrong-category = Wrong build kind

# squid/bot/catalogue/build_feedback.py:90
build-report-wrong-category-title = Report the wrong build kind

# squid/bot/catalogue/browse.py:412
build-review-approve-effect = The build becomes visible in the public catalogue.

# squid/bot/catalogue/browse.py:413
build-review-approve-title = Approve build #{ $build_id }?

# squid/bot/catalogue/browse.py:417
build-review-reject-effect = The build is rejected and leaves the catalogue.

# squid/bot/catalogue/browse.py:418
build-review-reject-title = Reject build #{ $build_id }?

# squid/bot/catalogue/browse.py:464, squid/bot/catalogue/browse.py:466
build-review-state-updated = Build review state updated.

# squid/bot/posts/vote_renderer.py:129
build-review-superseded = The build changed after this review started, so the vote was closed.

# squid/bot/catalogue/browse.py:298
build-save-action = Save

# squid/bot/catalogue/schematics/tools.py:158
build-schematic-missing = This build has no schematic attached.

# squid/bot/catalogue/schematics/tools.py:163
build-schematic-not-public = This schematic is not publicly available.

# squid/bot/catalogue/browse.py:312
build-schematic-tools-hide = Hide schematic tools

# squid/bot/catalogue/browse.py:314
build-schematic-tools-show = Schematic tools

# squid/bot/catalogue/browse.py:262, squid/bot/catalogue/search/results.py:186, squid/bot/catalogue/search/results.py:190, squid/bot/catalogue/search/results.py:220
build-search-build-unavailable = That build is no longer available.

# squid/bot/catalogue/search/results.py:455
build-search-load-failed = Could not load search results.

# squid/bot/catalogue/search/results.py:454
build-search-loading = Loading search results…

# squid/bot/submission/cog.py:131
build-search-matching-mode-help = Use keyword matching or smart meaning-based matching.

# squid/bot/catalogue/search/results.py:582
build-search-no-results = No results match this query.

# squid/bot/submission/cog.py:141
build-search-query-help = Search text and filters, e.g. `width:5`.

# squid/bot/submission/cog.py:126
build-search-sort-help = Order results by a field, ascending or descending.

# squid/bot/submission/cog.py:113
build-search-target-types-help = What to look through: records, builds, patterns, restrictions, or all.

# squid/bot/catalogue/browse.py:303
build-similar-action = Similar

# squid/bot/submission/build_card.py:425
build-source-link = Original Discord message

# squid/bot/submission/build_card.py:421
build-source-open = Preview original

# squid/bot/submission/ui/source_preview.py:37
build-source-preview = Original message preview

# squid/bot/submission/ui/source_preview.py:16
build-source-unavailable = The original Discord message is unavailable or you do not have access to it.

# squid/bot/catalogue/browse.py:340
build-variation-action = Start a variation

# squid/bot/catalogue/build_feedback.py:264
build-versions-add = Add a result

# squid/bot/catalogue/build_feedback.py:243
build-versions-add-title = Add a result

# squid/bot/catalogue/build_feedback.py:320
build-versions-added = Saved.

# squid/bot/catalogue/build_feedback.py:322
build-versions-added-pending = Thanks! Your result shows once a maintainer or moderator confirms it.

# squid/bot/catalogue/build_feedback.py:301
build-versions-cancel = Cancel

# squid/bot/catalogue/build_feedback.py:235
build-versions-choose = Confirm or reject results for a release

# squid/bot/catalogue/build_feedback.py:285
build-versions-confirm-fails = It does not work

# squid/bot/catalogue/build_feedback.py:283
build-versions-confirm-works = It works

# squid/bot/catalogue/build_feedback.py:292
build-versions-decide = What is true for { $version }? Results that agree are confirmed and the rest are rejected.

# squid/bot/catalogue/build_feedback.py:211
build-versions-fails = Does not work in: { $fails }

# squid/bot/catalogue/build_feedback.py:213
build-versions-heading = Versions of { $title }

# squid/bot/catalogue/build_feedback.py:208
build-versions-none = No release is confirmed yet.

# squid/bot/catalogue/build_feedback.py:287
build-versions-reject = Reject all

# squid/bot/catalogue/build_feedback.py:247
build-versions-release = Minecraft release

# squid/bot/catalogue/build_feedback.py:248
build-versions-release-help = For example 1.21.4, or Bedrock 1.21.50.

# squid/bot/catalogue/build_feedback.py:253
build-versions-result = Does the build work there?

# squid/bot/catalogue/build_feedback.py:332
build-versions-settled = Updated { $version }.

# squid/bot/catalogue/build_feedback.py:345
build-versions-tally-fails =
    { $fails ->
        [one] { $version }: { $fails } member says it does not work
       *[other] { $version }: { $fails } members say it does not work
    }

# squid/bot/catalogue/build_feedback.py:358
build-versions-tally-split = { $version }: works ({ $works }), does not work ({ $fails })

# squid/bot/catalogue/build_feedback.py:352
build-versions-tally-works =
    { $works ->
        [one] { $version }: { $works } member says it works
       *[other] { $version }: { $works } members say it works
    }

# squid/bot/catalogue/build_feedback.py:239
build-versions-waiting = Waiting for confirmation

# squid/bot/catalogue/build_feedback.py:206
build-versions-works = Works in: { $works }

# squid/bot/submission/build_card.py:525
build-volume-discrepancy = Dimensions imply { $calculated } blocks. Submitted volume is { $submitted } blocks.

# squid/core/builds/errors.py:98
builds-alias-restriction = That alias is already on this restriction.

# squid/core/builds/errors.py:115
builds-alias-used = That alias is already used by another restriction.

# squid/core/builds/domain/models.py:222
builds-attribute-immutable = Attribute `{ $name }` is immutable!

# squid/core/builds/errors.py:12
builds-build-data-invalid = The build data is invalid.

# squid/core/builds/models.py:305
builds-build-instantiated-directly = Build cannot be instantiated directly; construct a category subclass or use from_spec.

# squid/core/builds/errors.py:35
builds-check-id-action = Check the build ID and try again.

# squid/core/builds/errors.py:49
builds-edit-in-progress = This build is currently being edited by someone else.

# squid/core/builds/errors.py:99
builds-errors-alias-already-added = Alias already added

# squid/core/builds/errors.py:116
builds-errors-alias-in-use = Alias in use

# squid/core/builds/errors.py:50
builds-errors-build-busy = Build busy

# squid/core/builds/errors.py:32
builds-errors-build-not-found = Build not found.

# squid/core/builds/errors.py:69
builds-errors-build-revision-mismatch = Build revision mismatch

# squid/core/builds/errors.py:82
builds-errors-restriction-not-found = Restriction not found.

# squid/core/builds/errors.py:53
builds-errors-wait-for-the-other-edit-to-finish = Wait for the other edit to finish and try again.

# squid/core/builds/domain/models.py:246
builds-not-dataclass = { $class_name } is not a dataclass

# squid/core/builds/errors.py:88
builds-restriction-does-not-exist = Restriction '{ $name }' does not exist.

# squid/core/builds/errors.py:68
builds-revision-conflict = The build changed after it was read.

# squid/core/builds/errors.py:71
builds-revision-conflict-action = Fetch the latest build, merge the changes, and try again.

# squid/core/builds/application/tags.py:48
builds-tag-edition-conflict = Remove { $tags } or change the Minecraft edition before saving.

# squid/core/builds/application/tag_review.py:211
builds-unofficial-tag-invalid = Choose an approved tag of the same kind.

# squid/bot/submission/cog.py:107, squid/bot/submission/cog.py:241
catalogue-command-private = Only show the results to you, using your title preference.

# squid/bot/submission/cog.py:106, squid/bot/submission/cog.py:240
catalogue-command-private-name = private

# squid/core/catalogue/domain/titles.py:377
catalogue-piston-extender-length = Piston extender length must be positive.

# squid/bot/follows.py:16
catalogue-save-search = Save search

# squid/bot/follows.py:41
catalogue-search-alert = Saved. You'll hear about new matches.

# squid/bot/catalogue/browse.py:938, squid/bot/catalogue/search/help.py:226
catalogue-search-help = Search help

# squid/bot/catalogue/browse.py:738
catalogue-search-help-close = Close help

# squid/bot/follows.py:43
catalogue-search-muted = Saved. Turn on alerts in /notifications.

# squid/core/catalogue/domain/title_terms.py:26
catalogue-term-ceiling-trapdoor = Ceiling Trapdoor

# squid/core/catalogue/domain/title_terms.py:46
catalogue-term-clean = Clean

# squid/core/catalogue/domain/title_terms.py:57
catalogue-term-contained = Contained

# squid/core/catalogue/domain/title_terms.py:58
catalogue-term-contained-honey = Contained Honey

# squid/core/catalogue/domain/title_terms.py:59
catalogue-term-contained-slime = Contained Slime

# squid/core/catalogue/domain/title_terms.py:27
catalogue-term-door-unspecified = Door*

# squid/core/catalogue/domain/title_terms.py:28
catalogue-term-downward = Downward

# squid/core/catalogue/domain/title_terms.py:29
catalogue-term-floor-trapdoor = Floor Trapdoor

# squid/core/catalogue/domain/title_terms.py:12
catalogue-term-full-checkerboard = Full Checkerboard

# squid/core/catalogue/domain/title_terms.py:40
catalogue-term-full-deluxe = Full Deluxe

# squid/core/catalogue/domain/title_terms.py:13
catalogue-term-full-stargate = Full Stargate

# squid/core/catalogue/domain/title_terms.py:47
catalogue-term-full-symmetrical = Full Symmetrical

# squid/core/catalogue/domain/title_terms.py:48
catalogue-term-full-sync = Full Sync

# squid/core/catalogue/domain/title_terms.py:14
catalogue-term-glass = Glass

# squid/core/catalogue/domain/title_terms.py:15
catalogue-term-hidden-sand = Hidden Sand

# squid/core/catalogue/domain/title_terms.py:31
catalogue-term-hipster = Hipster

# squid/core/catalogue/domain/title_terms.py:30
catalogue-term-horizontal = Horizontal

# squid/core/catalogue/domain/title_terms.py:16
catalogue-term-inverted-funnel = Inverted Funnel

# squid/core/catalogue/domain/title_terms.py:41
catalogue-term-minor-dents-only = Minor Dents Only

# squid/core/catalogue/domain/title_terms.py:60
catalogue-term-no-honey = No Honey

# squid/core/catalogue/domain/title_terms.py:61
catalogue-term-only-wiring-honey = Only Wiring Honey

# squid/core/catalogue/domain/title_terms.py:62
catalogue-term-only-wiring-slime = Only Wiring Slime

# squid/core/catalogue/domain/title_terms.py:17
catalogue-term-reversed-pitch = Reversed Pitch

# squid/core/catalogue/domain/title_terms.py:49
catalogue-term-scissor = Scissor

# squid/core/catalogue/domain/title_terms.py:32
catalogue-term-semi-hipster = Semi Hipster

# squid/core/catalogue/domain/title_terms.py:50
catalogue-term-semi-sync = Semi Sync

# squid/core/catalogue/domain/title_terms.py:51
catalogue-term-shutter = Shutter

# squid/core/catalogue/domain/title_terms.py:33
catalogue-term-skydoor = Skydoor

# squid/core/catalogue/domain/title_terms.py:42
catalogue-term-slime-allowed = Slime Allowed

# squid/core/catalogue/domain/title_terms.py:52
catalogue-term-spiral = Spiral

# squid/core/catalogue/domain/title_terms.py:53
catalogue-term-super-sync = Super Sync

# squid/core/catalogue/domain/title_terms.py:54
catalogue-term-symmetrical = Symmetrical

# squid/core/catalogue/domain/title_terms.py:34
catalogue-term-trapdoor = Trapdoor

# squid/core/catalogue/domain/title_terms.py:35
catalogue-term-unknown-direction = Unknown Direction

# squid/core/catalogue/domain/title_terms.py:65
catalogue-term-up-to-date = Up To Date

# squid/core/catalogue/domain/title_terms.py:36
catalogue-term-upward = Upward

# squid/core/catalogue/domain/title_terms.py:23
catalogue-term-variable = Variable

# squid/core/catalogue/domain/title_terms.py:18
catalogue-term-vertical-bar = Vertical Bar

# squid/core/catalogue/domain/title_terms.py:19
catalogue-term-vertical-glass-stripe = Vertical Glass Stripe

# squid/core/catalogue/domain/title_terms.py:20
catalogue-term-vertical-pitch = Vertical Pitch

# squid/core/catalogue/domain/title_terms.py:37
catalogue-term-wall-trapdoor = Wall Trapdoor

# squid/core/catalogue/domain/title_terms.py:43
catalogue-term-weatherproof = Weatherproof

# squid/core/catalogue/domain/titles.py:110
catalogue-title-even = { $parameter } even

# squid/core/catalogue/domain/titles.py:268
catalogue-title-formal = { $wiring } { $animated } { $size } { $expansion } { $orientation_prefix } { $length } { $pattern } { $noun }

# squid/core/catalogue/domain/titles.py:104
catalogue-title-high = { $number } high

# squid/core/catalogue/domain/titles.py:284
catalogue-title-inline = { $criterion } { $opposite } { $components } { $category } { $notes }

# squid/core/catalogue/domain/titles.py:254
catalogue-title-join = { $left } { $right }

# squid/core/catalogue/domain/titles.py:280
catalogue-title-notes = ({ $misc })

# squid/core/catalogue/domain/titles.py:107
catalogue-title-opening-formulas = see opening formulas

# squid/core/catalogue/domain/titles.py:252, squid/core/catalogue/domain/titles.py:279
catalogue-title-qualifier-join = { $left }; { $right }

# squid/core/catalogue/domain/titles.py:289
catalogue-title-subtitle = { $components } { $misc }

# squid/core/catalogue/domain/titles.py:76
catalogue-title-token-blank = A title token cannot be blank.

# squid/core/catalogue/domain/titles.py:103
catalogue-title-wide = { $number } wide

# squid/bot/accounts/claims.py:224
claims-closed-uncredited = Closed { $claimant }'s claim on **{ $name }** without crediting it.

# squid/bot/accounts/claims.py:264
claims-reapproval-warning = Approving again reassigns the selected credits from them.

# squid/bot/accounts/claims.py:183
claims-resolve-forbidden = You are no longer allowed to resolve creator claims.

# squid/bot/accounts/claims.py:77
claims-review-empty = No creator credit claims are awaiting review.

# squid/bot/accounts/claims.py:72
claims-review-heading = Creator credit claims awaiting review

# squid/bot/accounts/claims.py:131
claims-view-approve = Approve

# squid/bot/accounts/claims.py:243, squid/bot/accounts/claims.py:259
claims-view-claim = Claim #{ $claim_id } — { $name }

# squid/bot/accounts/claims.py:222
claims-view-credited-to = Approved the selected **{ $name }** credits for { $claimant }.

# squid/bot/accounts/claims.py:246
claims-view-opened = { $claimant } — opened { $age }

# squid/bot/accounts/claims.py:101
claims-view-page-of-in-total = Page { $page } of { $pages } — { $total } in total

# squid/bot/accounts/claims.py:141
claims-view-reject = Reject

# squid/bot/accounts/claims.py:129
claims-view-take-the-name = Reassign credits

# squid/core/cli_auth/errors.py:66
cli-auth-account-approve-cli = This account cannot approve the CLI enrollment.

# squid/core/cli_auth/application.py:144
cli-auth-cli-authorization-limits = CLI authorization limits must be positive.

# squid/core/cli_auth/application.py:59
cli-auth-cli-authorization-pepper = CLI authorization pepper must contain at least 32 bytes.

# squid/core/cli_auth/application.py:471
cli-auth-cli-device-label = CLI device label must contain 1 to 80 characters.

# squid/core/cli_auth/errors.py:101
cli-auth-cli-device-unavailable = The CLI device is unavailable.

# squid/core/cli_auth/errors.py:52
cli-auth-cli-enrollment-awaiting = The CLI enrollment is awaiting browser approval.

# squid/core/cli_auth/errors.py:59
cli-auth-cli-enrollment-exchanged = The CLI enrollment was already exchanged.

# squid/core/cli_auth/errors.py:45
cli-auth-cli-enrollment-expired = The CLI enrollment has expired.

# squid/core/cli_auth/errors.py:38
cli-auth-cli-enrollment-invalid = The CLI enrollment is invalid.

# squid/core/cli_auth/errors.py:87
cli-auth-cli-session-challenge = The CLI session challenge has expired.

# squid/core/cli_auth/errors.py:94
cli-auth-cli-session-invalid = The CLI session is invalid.

# squid/core/cli_auth/application.py:243
cli-auth-persisted-cli-session = Persisted CLI session does not belong to its device.

# squid/core/cli_auth/errors.py:80
cli-auth-session-challenge-invalid = The CLI session challenge is invalid.

# squid/core/cli_auth/application.py:478
cli-auth-signed-cli-proof = Signed CLI proof component is too long.

# squid/core/cli_auth/errors.py:108
cli-auth-too-many-cli = Too many CLI authorization requests are active.

# squid/core/cli_auth/errors.py:73
cli-cli-device-proof-invalid = The CLI device proof is invalid.

# squid/core/collections/infrastructure/repository.py:374
collection-duplicate-entry = This item is already in the collection.

# squid/core/collections/service.py:250
collection-entry-limit = A collection can hold up to 500 entries.

# squid/core/collections/service.py:174
collection-limit = You can have up to 200 collections.

# squid/bot/permissions_cog.py:48
command-access-help = Inspect and manage this server's access controls

# squid/bot/permissions_cog.py:47
command-access-name = access

# squid/bot/permissions_cog.py:56
command-access-role-help = Discord role whose access to inspect. Choose either a member or a role.

# squid/bot/permissions_cog.py:55
command-access-role-name = role

# squid/bot/permissions_cog.py:52
command-access-user-help = Start with this member selected.

# squid/bot/permissions_cog.py:51
command-access-user-name = user

# squid/bot/accounts/cog.py:39
command-account-help = Manage your profile, linked accounts, and build credits

# squid/bot/accounts/cog.py:38
command-account-name = account

# squid/bot/admin_cog.py:86
command-archive-message-name = Archive Message

# squid/bot/feedback_cog.py:41
command-bug-help = Report a bug with the bot. Your message will be public.

# squid/bot/feedback_cog.py:46
command-bug-message-help = Describe the bug

# squid/bot/feedback_cog.py:45
command-bug-message-name = message

# squid/bot/feedback_cog.py:40
command-bug-name = bug

# squid/bot/submission/cog.py:246, squid/bot/submission/cog.py:482, squid/bot/submission/cog.py:500
command-build-browse-build-id-name = id

# squid/bot/submission/cog.py:237
command-build-browse-help = Browse builds and the records they hold.

# squid/bot/submission/cog.py:236
command-build-browse-name = browse

# squid/bot/submission/cog.py:478
command-build-category-help = Change the kind of a saved build.

# squid/bot/submission/cog.py:483
command-build-category-id = Build whose kind you want to change.

# squid/bot/submission/cog.py:477
command-build-category-name = change-category

# squid/bot/submission/cog.py:218
command-build-collection = collection

# squid/bot/submission/cog.py:219
command-build-collection-help = Collection link or ID

# squid/bot/submission/cog.py:541
command-build-drafts-help = Reopen saved drafts, or browse the staff correction inbox.

# squid/bot/submission/cog.py:545
command-build-drafts-inbox-help = Show drafts waiting for staff correction instead of your own.

# squid/bot/submission/cog.py:544
command-build-drafts-inbox-name = inbox

# squid/bot/submission/cog.py:539
command-build-drafts-name = drafts

# squid/bot/submission/cog.py:78
command-build-help = Browse and submit redstone builds

# squid/bot/submission/cog.py:229
command-build-issues-help = Review unresolved build attachments

# squid/bot/submission/cog.py:228
command-build-issues-name = issues

# squid/bot/submission/cog.py:77
command-build-name = build

# squid/bot/submission/cog.py:501
command-build-report-compatibility-build = Build to report on.

# squid/bot/submission/cog.py:494
command-build-report-compatibility-help = Record whether a build works on a Minecraft release.

# squid/bot/submission/cog.py:493
command-build-report-compatibility-name = report-compatibility

# squid/bot/submission/cog.py:511
command-build-report-compatibility-result = Whether the build works on that release.

# squid/bot/submission/cog.py:510
command-build-report-compatibility-result-name = result

# squid/bot/submission/cog.py:506
command-build-report-compatibility-version = Exact Minecraft release.

# squid/bot/submission/cog.py:505
command-build-report-compatibility-version-name = version

# squid/bot/submission/cog.py:469
command-build-reports-help = Work through members' reports about published builds.

# squid/bot/submission/cog.py:468
command-build-reports-name = reports

# squid/bot/submission/cog.py:215
command-build-saved-help = Open bookmarks or a collection

# squid/bot/submission/cog.py:214
command-build-saved-name = saved

# squid/bot/submission/cog.py:372
command-build-submit-build-size-name = build_dimensions

# squid/bot/submission/cog.py:342
command-build-submit-category-name = kind

# squid/bot/submission/cog.py:345
command-build-submit-choice-category-door = Door

# squid/bot/submission/cog.py:348
command-build-submit-choice-category-entrance = Entrance

# squid/bot/submission/cog.py:346
command-build-submit-choice-category-extender = Extender

# squid/bot/submission/cog.py:349
command-build-submit-choice-category-other = Other

# squid/bot/submission/cog.py:347
command-build-submit-choice-category-utility = Utility

# squid/bot/submission/cog.py:366
command-build-submit-choice-door-type-door = Door

# squid/bot/submission/cog.py:367
command-build-submit-choice-door-type-skydoor = Skydoor

# squid/bot/submission/cog.py:368
command-build-submit-choice-door-type-trapdoor = Trapdoor

# squid/bot/submission/cog.py:378
command-build-submit-creators-name = creators

# squid/bot/submission/cog.py:406
command-build-submit-description-name = description

# squid/bot/submission/cog.py:357
command-build-submit-door-size-name = opening_size

# squid/bot/submission/cog.py:363
command-build-submit-door-type-name = orientation

# squid/bot/submission/cog.py:414
command-build-submit-file-2-name = file_2

# squid/bot/submission/cog.py:418
command-build-submit-file-3-name = file_3

# squid/bot/submission/cog.py:422
command-build-submit-file-4-name = file_4

# squid/bot/submission/cog.py:410
command-build-submit-file-name = file

# squid/bot/submission/cog.py:337
command-build-submit-help = Submit a build. Every option is optional; fill in the rest in the form that opens.

# squid/bot/submission/cog.py:335
command-build-submit-name = submit

# squid/bot/submission/cog.py:353
command-build-submit-name-name = name

# squid/bot/submission/cog.py:392
command-build-submit-patterns-name = patterns

# squid/bot/submission/cog.py:399
command-build-submit-restrictions-name = restrictions

# squid/bot/submission/cog.py:385
command-build-submit-versions-name = versions

# squid/bot/diagnostics/cog.py:27
command-connection-help = Inspect the bot's gateway connection and recent reconnects.

# squid/bot/diagnostics/cog.py:26
command-connection-name = connection

# squid/bot/accounts/cog.py:49
command-creator-help = Show a creator's public page

# squid/bot/accounts/cog.py:48
command-creator-name = creator

# squid/bot/accounts/cog.py:53
command-creator-name-help = A credited name, or a Discord mention or user ID

# squid/bot/accounts/cog.py:52
command-creator-name-name = name

# squid/bot/accounts/cog.py:96
command-creator-page-context = Creator Page

# squid/bot/submission/cog.py:204
command-daily-help = See today's featured build

# squid/bot/submission/cog.py:203
command-daily-name = daily

# squid/bot/chrome.py:178
command-dev-help = Development-only operational diagnostics.

# squid/bot/chrome.py:176
command-dev-name = dev

# squid/bot/chrome.py:179
command-dev-ui-help = Open the unified operational dashboard.

# squid/bot/chrome.py:177
command-dev-ui-name = ui

# squid/bot/diagnostics/cog.py:60
command-errors-help = Browse private error reports, optionally opening one reference.

# squid/bot/diagnostics/cog.py:59
command-errors-name = errors

# squid/bot/diagnostics/cog.py:64
command-errors-reference-help = The error reference, full ID, or ID prefix to open

# squid/bot/diagnostics/cog.py:63
command-errors-reference-name = reference

# squid/bot/submission/cog.py:287
command-fastest-help = Browse fastest records and the builds that hold them

# squid/bot/submission/cog.py:286
command-fastest-name = fastest

# squid/bot/submission/cog.py:291
command-fastest-query-help = Search text or filters, e.g. observerless 3x3.

# squid/bot/help_cog.py:230
command-help-command-name = command

# squid/bot/help_cog.py:226
command-help-help = Show a grouped command directory or focused command details.

# squid/bot/help_cog.py:227
command-help-name = help

# squid/bot/showcase/cog.py:36
command-layout-catalogue-help = Preview records and a build card.

# squid/bot/showcase/cog.py:35
command-layout-catalogue-name = catalogue

# squid/bot/showcase/cog.py:27
command-layout-help = Preview catalogue components or explore reactive Discord layouts.

# squid/bot/showcase/cog.py:25
command-layout-name = layout

# squid/bot/showcase/cog.py:77
command-layout-review-choice-mode-live = live

# squid/bot/showcase/cog.py:75
command-layout-review-choice-mode-simulated = simulated

# squid/bot/showcase/cog.py:67
command-layout-review-help = Review together, or operate Alice and Bob yourself in simulated mode.

# squid/bot/showcase/cog.py:71
command-layout-review-mode-help = …

# squid/bot/showcase/cog.py:70
command-layout-review-mode-name = mode

# squid/bot/showcase/cog.py:65
command-layout-review-name = review

# squid/bot/showcase/cog.py:46
command-layout-workbench-help = Edit a sample build and watch a second message update live.

# squid/bot/showcase/cog.py:44
command-layout-workbench-name = workbench

# squid/bot/moderation.py:276
command-merge-duplicate = duplicate

# squid/bot/moderation.py:277
command-merge-duplicate-help = Build ID to withdraw

# squid/bot/moderation.py:269
command-merge-help = Compare published builds before merging a duplicate

# squid/bot/moderation.py:273
command-merge-keep = keep

# squid/bot/moderation.py:273
command-merge-keep-help = Build ID to keep

# squid/bot/moderation.py:268
command-merge-name = merge

# squid/bot/notifications_cog.py:56
command-notifications-name = notifications

# squid/bot/navigation/cog.py:22
command-open-address-help = A screen address, such as /builds/123.

# squid/bot/navigation/cog.py:21
command-open-address-name = address

# squid/bot/navigation/cog.py:17
command-open-help = Open a screen address, such as /builds/123 or /account.

# squid/bot/navigation/cog.py:16
command-open-name = open

# squid/bot/admin_cog.py:104
command-paste-help = Move your selected archive message into this channel

# squid/bot/admin_cog.py:103
command-paste-name = paste

# squid/bot/voting/cog.py:108
command-poll-help = Create a poll from options or open the poll editor.

# squid/bot/voting/cog.py:107
command-poll-name = poll

# squid/bot/voting/cog.py:221
command-poll-review-help = Inspect a paused poll or confirm a review decision.

# squid/bot/voting/cog.py:220
command-poll-review-name = poll-review

# squid/bot/submission/cog.py:186
command-random-help = Pick a random approved build

# squid/bot/submission/cog.py:185
command-random-name = random

# squid/bot/submission/cog.py:190
command-random-query = Limit the draw with search filters

# squid/bot/submission/cog.py:94
command-recalculate-build-name = Scan Build Message

# squid/bot/submission/cog.py:265
command-records-browse-help = Browse records and the builds that hold them

# squid/bot/submission/cog.py:264
command-records-name = records

# squid/bot/submission/cog.py:268, squid/bot/submission/cog.py:290, squid/bot/submission/cog.py:307
command-records-query-name = query

# squid/bot/recount_cog.py:89
command-recount-context = Recount reactions

# squid/bot/recount_cog.py:63
command-recount-help = Count the reactions on a vote or starboard message again.

# squid/bot/recount_cog.py:67
command-recount-message-help = Link to a vote card, a starboard post, or the message it shows

# squid/bot/recount_cog.py:66
command-recount-message-name = message

# squid/bot/recount_cog.py:61
command-recount-name = recount

# squid/bot/give_redstoner_cog.py:153
command-redstoner-help = Inspect and deploy Redstoner automation

# squid/bot/give_redstoner_cog.py:152
command-redstoner-name = redstoner

# squid/bot/moderation.py:261
command-review-help = Review pending builds and catalogue issues

# squid/bot/moderation.py:260
command-review-name = review

# squid/bot/admin_cog.py:185
command-runtime-settings-help = View or change global runtime settings

# squid/bot/admin_cog.py:184
command-runtime-settings-name = runtime-settings

# squid/bot/admin_cog.py:203
command-runtime-settings-revision-help = Optional revision from the settings snapshot to prevent overwriting newer changes.

# squid/bot/admin_cog.py:202
command-runtime-settings-revision-name = revision

# squid/bot/admin_cog.py:190
command-runtime-settings-setting-help = Choose a setting by name. Omit to list settings and current values.

# squid/bot/admin_cog.py:189
command-runtime-settings-setting-name = setting

# squid/bot/admin_cog.py:197
command-runtime-settings-value-help = New JSON value, such as true or 0.25. Omit to inspect the setting.

# squid/bot/admin_cog.py:196
command-runtime-settings-value-name = value

# squid/bot/submission/cog.py:135
command-search-choice-mode-keyword = keyword

# squid/bot/submission/cog.py:136
command-search-choice-mode-smart = smart

# squid/bot/submission/cog.py:118
command-search-choice-scope-builds = builds

# squid/bot/submission/cog.py:121
command-search-choice-scope-everything = everything

# squid/bot/submission/cog.py:119
command-search-choice-scope-patterns = patterns

# squid/bot/submission/cog.py:117
command-search-choice-scope-records = records

# squid/bot/submission/cog.py:120
command-search-choice-scope-restrictions = restrictions

# squid/bot/submission/cog.py:103
command-search-help = Search builds, records, and tags

# squid/bot/submission/cog.py:130
command-search-mode-name = mode

# squid/bot/catalogue/search/contextual.py:36
command-search-name = search

# squid/bot/submission/cog.py:140, squid/bot/submission/cog.py:189
command-search-query-name = query

# squid/bot/catalogue/search/contextual.py:37
command-search-scope-name = scope

# squid/bot/submission/cog.py:125
command-search-sort-name = sort

# squid/bot/settings/cog.py:30
command-server-settings-help = Configure this server

# squid/bot/settings/cog.py:29
command-server-settings-name = server-settings

# squid/bot/settings/cog.py:22
command-settings-help = Choose your language, catalogue titles, and notifications

# squid/bot/settings/cog.py:21
command-settings-name = settings

# squid/bot/submission/cog.py:304
command-smallest-help = Browse smallest records and the builds that hold them

# squid/bot/submission/cog.py:303
command-smallest-name = smallest

# squid/bot/submission/cog.py:308
command-smallest-query-help = Search text or filters, e.g. observerless 3x3.

# squid/bot/accounts/cog.py:88
command-specialists-help = Find creators by build type

# squid/bot/accounts/cog.py:87
command-specialists-name = specialists

# squid/bot/starboard/cog.py:203
command-starboard-help = Configure this server's starboards

# squid/bot/starboard/cog.py:202
command-starboard-name = starboard

# squid/bot/feedback_cog.py:55
command-suggestion-help = Suggest improvements to the bot. Your message will be public.

# squid/bot/feedback_cog.py:60
command-suggestion-message-help = Describe your suggestion

# squid/bot/feedback_cog.py:59
command-suggestion-message-name = message

# squid/bot/feedback_cog.py:54
command-suggestion-name = suggestion

# squid/bot/admin_cog.py:53
command-tags-help = Browse, propose, and moderate build tags

# squid/bot/admin_cog.py:52
command-tags-name = tags

# squid/bot/version_tracking_cog.py:103
command-versions-help = Browse recognized Minecraft versions

# squid/bot/version_tracking_cog.py:102
command-versions-name = versions

# squid/bot/voting/cog.py:346
command-vote-to-delete-name = Vote to Delete

# squid/bot/diagnostics/cog.py:48
connection-counts = Since startup: { $identifies } identifies, { $resumes } resumes, { $disconnects } disconnects.

# squid/bot/diagnostics/cog.py:54
connection-events = Recent events

# squid/bot/diagnostics/cog.py:47
connection-heading = Discord connection

# squid/bot/diagnostics/cog.py:53
connection-latency = Heartbeat latency (ms)

# squid/bot/diagnostics/cog.py:52
connection-ready = Ready

# squid/bot/accounts/link_confirmation.py:103
consent-agree-and-link = Link Minecraft account

# squid/bot/accounts/link_confirmation.py:76
consent-agreement-details = Linking stores your Discord user ID, Minecraft UUID and current Minecraft username so builds credited to that name can be associated with your account.

# squid/bot/accounts/link_confirmation.py:97
consent-build-credit = Build credit

# squid/bot/accounts/link_confirmation.py:130
consent-cancel = Cancel

# squid/bot/accounts/link_confirmation.py:99
consent-consent-recorded = Privacy notice version

# squid/bot/accounts/link_confirmation.py:170
consent-credit-attribution = **{ $name }** ({ $builds }) becomes attributed to your account.

# squid/bot/accounts/link_confirmation.py:92
consent-discord-account = Discord account

# squid/bot/accounts/link_confirmation.py:165
consent-existing-credit-warning = **{ $name }** ({ $builds }) is already credited to another creator, so agreeing moves nothing and opens a claim for staff to review.

# squid/bot/accounts/link_confirmation.py:75
consent-link-to-your-discord-account = Link { $username } to your Discord account

# squid/bot/accounts/link_confirmation.py:82
consent-minecraft-account = Minecraft account

# squid/bot/accounts/link_confirmation.py:151
consent-no-credits-notice = No build credits **{ $username }** yet, so nothing is reattributed.

# squid/bot/accounts/link_confirmation.py:100
consent-notice-versioning = Notice { $version }, timed at the moment you agree.

# squid/bot/accounts/link_confirmation.py:131
consent-privacy-notice = Privacy notice

# squid/bot/accounts/link_confirmation.py:39
consent-prompt-already-open = Finish the account confirmation you already have open.

# squid/bot/accounts/link_confirmation.py:93
consent-value-2 = { $user_mention } (`{ $user_id }`)

# squid/bot/follows.py:18
context-follow-creator = Follow creator

# squid/bot/follows.py:20
context-follow-record = Follow record

# squid/bot/follows.py:46
context-follow-saved = Following. Manage your follows in /notifications.

# squid/bot/catalogue/search/contextual.py:249
contextual-search-cancel = Cancel search

# squid/bot/catalogue/search/contextual.py:199
contextual-search-empty = No matches. Try another query with { $command }.

# squid/bot/catalogue/search/contextual.py:35
contextual-search-expired = This search ended. Use Search in the editor to start again.

# squid/bot/catalogue/search/contextual.py:246
contextual-search-pick = Select a match to add it

# squid/bot/catalogue/search/contextual.py:91
contextual-search-prompt = Use { $command } here within two minutes. Leave { $scope } empty.

# squid/core/errors.py:303
core-account-required-action = A linked account is required for this action.

# squid/core/errors.py:340
core-configuration-invalid = Application configuration is invalid.

# squid/core/errors.py:354
core-dependency-failed = An infrastructure dependency failed.

# squid/core/errors.py:95
core-errors-an-application-error-occurred = An application error occurred.

# squid/core/errors.py:329
core-errors-an-internal-application-error-occurred = An internal application error occurred.

# squid/core/errors.py:98
core-errors-application-error = Application error

# squid/core/errors.py:299
core-errors-forbidden = Forbidden

# squid/core/errors.py:332
core-errors-internal-error = Internal error

# squid/core/errors.py:234
core-errors-invalid-value = Invalid value

# squid/core/errors.py:250
core-errors-operation-conflict = Operation conflict

# squid/core/pagination.py:32
core-errors-page-cursor-invalid = Page link out of date

# squid/core/errors.py:186
core-errors-request-failed = Request failed

# squid/core/errors.py:242
core-errors-resource-not-found = Resource not found

# squid/core/errors.py:262
core-errors-revision-conflict = Item changed

# squid/core/errors.py:379
core-errors-service-unavailable = Service unavailable

# squid/core/errors.py:318
core-errors-too-many-requests = Too many requests

# squid/core/errors.py:282
core-errors-unauthorized = Unauthorized.

# squid/core/errors.py:283
core-errors-unauthorized-2 = Unauthorized

# squid/core/errors.py:296
core-errors-you-do-not-have-permission-to-perform = You do not have permission to perform this action.

# squid/core/errors.py:311
core-guild-required-action = This action must be performed in the server it belongs to.

# squid/core/errors.py:249
core-operation-conflict = The operation conflicts with the current state.

# squid/core/errors.py:185
core-operation-failed = The requested operation could not be completed.

# squid/core/errors.py:307
core-owner-required-action = Only the owner can perform this action.

# squid/core/pagination.py:31
core-page-cursor-invalid = This page link is out of date.

# squid/core/pagination.py:34
core-page-cursor-invalid-action = Go back to the first page.

# squid/core/errors.py:369
core-persisted-data-inconsistent = Persisted data is inconsistent with application expectations.

# squid/core/errors.py:361
core-persistence-operation-failed = A persistence operation failed.

# squid/core/errors.py:317
core-rate-limited = Too many requests. Please try again later.

# squid/core/errors.py:241
core-requested-resource-not-found = The requested resource was not found.

# squid/core/errors.py:378
core-required-service-temporarily = A required service is temporarily unavailable.

# squid/core/errors.py:334
core-retry-later = Please try again later.

# squid/core/errors.py:261
core-revision-conflict = This item changed elsewhere. Reload it before trying again.

# squid/core/errors.py:347
core-state-invalid-operation = Application state is invalid for this operation.

# squid/core/errors.py:233
core-supplied-value-invalid = The supplied value is invalid.

# squid/bot/accounts/creator_page.py:92
creator-name-portfolio = Explore a credited name

# squid/bot/accounts/portfolio.py:105
creator-page-build-count =
    { $count ->
        [one] { $count } build
       *[other] { $count } builds
    }

# squid/bot/accounts/creator_page.py:106, squid/bot/accounts/creator_page.py:173, squid/bot/accounts/portfolio.py:225
creator-page-builds = Builds

# squid/bot/accounts/cog.py:70, squid/bot/accounts/creator_page.py:56, squid/bot/accounts/portfolio.py:136
creator-page-fallback-name = Creator

# squid/bot/accounts/creator_page.py:100, squid/bot/accounts/creator_page.py:168
creator-portfolio = Portfolio

# squid/bot/accounts/creator_page.py:114, squid/bot/accounts/creator_page.py:175
creator-specialists = Find specialists

# squid/bot/accounts/creator_page.py:161
credit-profiles = Creators credited under this name

# squid/bot/submission/ui/credits.py:111, squid/bot/submission/ui/credits.py:151
credits-add = Add credit

# squid/bot/submission/ui/credits.py:149
credits-add-discord = Choose Discord user

# squid/bot/submission/ui/credits.py:109
credits-add-name = Add name or Minecraft player

# squid/bot/submission/ui/credits.py:165, squid/bot/submission/ui/credits.py:275
credits-add-reference = Add identity reference

# squid/bot/submission/ui/credits.py:155
credits-discord-user = Discord user

# squid/bot/submission/ui/credits.py:63
credits-edit = Edit credit

# squid/bot/submission/ui/credits.py:115
credits-kind = Name type

# squid/bot/submission/ui/credits.py:297, squid/bot/submission/ui/credits.py:69
credits-name = Display name

# squid/bot/submission/ui/credits.py:242
credits-no-profile = No public account matched that search.

# squid/bot/submission/ui/credits.py:133
credits-nominate = Credit a public account (optional)

# squid/bot/submission/ui/credits.py:127
credits-player-name = Name or username

# squid/bot/submission/ui/credits.py:78
credits-profile = Profile

# squid/bot/submission/ui/credits.py:134
credits-profile-query = Search by name or public account ID

# squid/bot/submission/ui/credits.py:57
credits-proposed-account = Proposed profile: { $profile_id }

# squid/bot/submission/ui/credits.py:293
credits-reference = Identity reference

# squid/bot/submission/ui/credits.py:288
credits-reference-bedrock = Minecraft Bedrock XUID

# squid/bot/submission/ui/credits.py:280
credits-reference-discord = Discord user ID

# squid/bot/submission/ui/credits.py:282
credits-reference-discord-name = Discord username

# squid/bot/submission/ui/credits.py:294
credits-reference-help = Paste the ID or username for the identity type you chose.

# squid/bot/submission/ui/credits.py:285
credits-reference-java = Minecraft Java UUID

# squid/bot/submission/ui/credits.py:278
credits-reference-type = Identity type

# squid/bot/submission/ui/credits.py:95
credits-remove = Remove credit

# squid/bot/submission/ui/credits.py:27
credits-role = Contribution

# squid/bot/submission/ui/credits.py:191
credits-select = Select a name or public profile

# squid/bot/submission/ui/credits.py:49
credits-title = Credits

# squid/bot/submission/cog.py:210
daily-empty = No approved builds yet.

# squid/bot/diagnostics/screen.py:394
diagnostics-abandoned-job-note = This job was abandoned; nothing will retry it.

# squid/bot/diagnostics/screen.py:46
diagnostics-attachment-page-hint = { $section } — page { $page } of { $pages }

# squid/bot/diagnostics/screen.py:334
diagnostics-clear-forbidden = You are no longer allowed to clear error reports.

# squid/bot/diagnostics/screen.py:54
diagnostics-controls-not-owner = These error controls belong to someone else.

# squid/bot/diagnostics/screen.py:201
diagnostics-delete-warning = This permanently deletes reports that have not expired yet.

# squid/core/diagnostics/domain.py:27
diagnostics-error-report-not-found = Error report not found

# squid/core/diagnostics/application.py:88
diagnostics-error-report-retention = Error report retention must be at least one hour.

# squid/bot/diagnostics/screen.py:243
diagnostics-no-recent-errors = Nothing has failed within the retention window.

# squid/core/diagnostics/domain.py:26
diagnostics-no-stored-error = No stored error matches that reference.

# squid/bot/diagnostics/screen.py:166
diagnostics-path-privacy-warning = An error report names internal paths, so it is never posted in a channel.

# squid/bot/diagnostics/screen.py:120
diagnostics-report-list-stale = The report list has changed. Refresh when you are ready.

# squid/bot/diagnostics/screen.py:402
diagnostics-shared-reference-note = { $count } reports match this reference; this is the newest.

# squid/bot/diagnostics/screen.py:115
diagnostics-update-check-failed = Could not check for updates. You can still refresh reports.

# squid/bot/diagnostics/screen.py:401
diagnostics-view-ambiguous = Ambiguous

# squid/bot/diagnostics/screen.py:289
diagnostics-view-clear-all = Clear all

# squid/bot/diagnostics/screen.py:203
diagnostics-view-clear-every-error-report = Clear every error report?

# squid/bot/diagnostics/screen.py:208
diagnostics-view-delete-reports = Delete reports

# squid/bot/diagnostics/screen.py:260
diagnostics-view-deleted-stored-error-reports = Deleted { $count } stored error reports.

# squid/bot/diagnostics/screen.py:55
diagnostics-view-earlier = Earlier

# squid/bot/diagnostics/screen.py:299
diagnostics-view-error = Error { $identifier }

# squid/bot/diagnostics/screen.py:264
diagnostics-view-errors-cleared = Errors cleared

# squid/bot/diagnostics/screen.py:388
diagnostics-view-exception = Exception

# squid/bot/diagnostics/screen.py:56
diagnostics-view-later = Later

# squid/bot/diagnostics/screen.py:273
diagnostics-view-loading-error-reports = Loading error reports.

# squid/bot/diagnostics/screen.py:308
diagnostics-view-log-tail = Log tail

# squid/bot/diagnostics/screen.py:295
diagnostics-view-no-traceback-was-recorded = No traceback was recorded.

# squid/bot/diagnostics/screen.py:242
diagnostics-view-recent-errors = Recent errors

# squid/bot/diagnostics/screen.py:148
diagnostics-view-refresh-reports = Refresh reports

# squid/bot/diagnostics/screen.py:45
diagnostics-view-traceback = Traceback

# squid/bot/diagnostics/screen.py:384
diagnostics-view-when = When

# squid/bot/diagnostics/screen.py:387
diagnostics-view-where = Where

# squid/bot/diagnostics/screen.py:393
diagnostics-view-work-lost = Work lost

# squid/bot/diagnostics/screen.py:279
diagnostics-view-work-lost-only = Work lost only

# squid/bot/submission/indexing.py:18
discord-indexing-description = Automatic indexing adds your builds from all participating Discord channels to the catalogue and copies their attachments. Turning it off stops future indexing. Builds already in the catalogue stay there.

# squid/bot/submission/indexing.py:51
discord-indexing-disable = Turn off automatic indexing

# squid/bot/submission/indexing.py:53
discord-indexing-enable = Turn on automatic indexing

# squid/bot/submission/indexing.py:72
discord-indexing-heading = Automatically index my Discord builds

# squid/bot/accounts/workspace.py:300, squid/bot/submission/indexing.py:76
discord-indexing-manage = Manage automatic indexing

# squid/bot/submission/indexing.py:37
discord-indexing-off = Automatic indexing is off.

# squid/bot/submission/indexing.py:29
discord-indexing-on = Automatic indexing is on.

# squid/bot/submission/ui/drafts.py:800
draft-check-bounds = Schematic X x Y x Z · { $dimensions } · { $count } non-air blocks

# squid/bot/submission/ui/drafts.py:793
draft-check-conflict = Check restrictions · { $claim } conflicts with { $other }.

# squid/bot/submission/ui/drafts.py:773
draft-check-date = Add a source for the completion date.

# squid/bot/submission/ui/drafts.py:791
draft-check-duplicates = Possible duplicate · compare the schematic with { $matches }.

# squid/bot/submission/ui/drafts.py:787
draft-check-failed = Schematic checks unavailable.

# squid/bot/submission/ui/drafts.py:770
draft-check-proof = Add a video, screenshot or schematic so reviewers can verify the build.

# squid/bot/submission/ui/drafts.py:809
draft-check-size = Build dimensions differ. Check the selection and axis order.

# squid/bot/submission/ui/drafts.py:781
draft-check-volume = For a smallest record, choose Measure volume under Door type and size or provide an exact volume.

# squid/bot/submission/ui/drafts.py:1051, squid/bot/submission/ui/drafts.py:1447, squid/bot/submission/ui/drafts.py:827
draft-editor-add-files = Add files

# squid/bot/submission/ui/sections.py:78
draft-editor-build-size = Build dimensions

# squid/bot/submission/ui/sections.py:344
draft-editor-choose = Choose…

# squid/bot/submission/ui/drafts.py:1037
draft-editor-choose-file = Choose a file to manage…

# squid/bot/submission/ui/drafts.py:1364
draft-editor-collaborator = You can edit this draft. The owner submits it.

# squid/bot/submission/ui/build_edit.py:636, squid/bot/submission/ui/expandable_size.py:146, squid/bot/submission/ui/sections.py:423
draft-editor-done = Done

# squid/bot/submission/ui/drafts.py:825, squid/bot/submission/ui/editor.py:40, squid/bot/submission/ui/sections.py:250
draft-editor-edit = Edit

# squid/bot/submission/ui/drafts.py:949
draft-editor-edit-build = Edit build

# squid/bot/submission/ui/drafts.py:917
draft-editor-editors = Editors

# squid/bot/submission/ui/drafts.py:736
draft-editor-expired = This panel has closed. Your answers are saved.

# squid/bot/submission/ui/drafts.py:424
draft-editor-file-download-failed = The file could not be downloaded. Replace or remove it.

# squid/bot/submission/ui/drafts.py:1401
draft-editor-file-failed = ⚠️ Upload failed. Replace or remove it.

# squid/bot/submission/ui/drafts.py:1403
draft-editor-file-failed-final = ⚠️ Upload failed

# squid/bot/submission/ui/drafts.py:1393
draft-editor-file-kind-image = Image

# squid/bot/submission/ui/drafts.py:1392
draft-editor-file-kind-schematic = Schematic

# squid/bot/submission/ui/drafts.py:1395
draft-editor-file-kind-unknown = Unsupported file type

# squid/bot/submission/ui/drafts.py:1394
draft-editor-file-kind-video = Video

# squid/bot/submission/ui/drafts.py:1405
draft-editor-file-not-added = Not added yet. Choose it under Edit to use it.

# squid/bot/submission/ui/drafts.py:1407
draft-editor-file-not-used = Not used

# squid/bot/submission/ui/drafts.py:1409
draft-editor-file-uploading = Uploading…

# squid/bot/submission/ui/drafts.py:1384
draft-editor-files-empty = *No files yet. Add your schematic and any images or videos.*

# squid/bot/submission/ui/drafts.py:404
draft-editor-files-failed = { $failed } of the files could not be added. They are listed under Files so you can replace or remove them.

# squid/bot/submission/ui/drafts.py:1013
draft-editor-files-heading = Files

# squid/bot/submission/ui/drafts.py:1451
draft-editor-files-label = Schematic, images, or videos

# squid/bot/submission/ui/drafts.py:1388
draft-editor-files-none = *No files.*

# squid/bot/submission/ui/drafts.py:1378
draft-editor-files-title = **Files**

# squid/bot/submission/ui/drafts.py:1509
draft-editor-issue-media-processing = Your images or videos are still being processed.

# squid/bot/submission/ui/drafts.py:1511
draft-editor-issue-media-rejected = A file could not be used. Replace or remove it under **Files**.

# squid/bot/submission/ui/drafts.py:1525
draft-editor-issue-permission = You no longer have permission to submit this draft.

# squid/bot/submission/ui/drafts.py:1520
draft-editor-issue-retry-exhausted = Creating the build failed several times. Try submitting again or ask staff for help if it keeps failing.

# squid/bot/submission/ui/drafts.py:1491
draft-editor-issue-schema-unsupported = This draft uses an old version of the form. Choose Get help in `/build drafts`.

# squid/bot/submission/ui/drafts.py:1504
draft-editor-issue-schematic-primary = You added several schematics. Choose the main one under **Files**.

# squid/bot/submission/ui/drafts.py:1498
draft-editor-issue-schematic-processing = Your schematic is still being processed.

# squid/bot/submission/ui/drafts.py:1500
draft-editor-issue-schematic-rejected = Your schematic could not be read. Replace it under **Files**.

# squid/bot/submission/ui/drafts.py:1496
draft-editor-issue-schematic-required = Add a schematic under **Files**.

# squid/bot/submission/ui/drafts.py:1515
draft-editor-issue-sponsor = The Minecraft server credited for this build is no longer available for credit. Turn off server credit to continue.

# squid/bot/submission/ui/drafts.py:1527
draft-editor-issue-target-rejected = The build could not be created from these answers. Review the answers before resubmitting.

# squid/bot/submission/ui/drafts.py:738
draft-editor-load-failed = Could not load your draft.

# squid/bot/submission/ui/drafts.py:1073
draft-editor-main-schematic = Use as main schematic

# squid/bot/submission/ui/drafts.py:1020
draft-editor-main-schematic-help = Choose which schematic to use for this build's preview and schematic tools. Select that file below, then choose Use as main schematic.

# squid/bot/submission/ui/sections.py:516, squid/bot/submission/ui/sections.py:607, squid/bot/submission/ui/showcase_tags.py:128
draft-editor-no = No

# squid/bot/submission/ui/sections.py:477, squid/bot/submission/ui/sections.py:501
draft-editor-not-set = *Not set*

# squid/bot/submission/ui/sections.py:278
draft-editor-nothing-chosen = *Nothing chosen yet.*

# squid/bot/submission/ui/sections.py:624, squid/bot/submission/ui/sections.py:664
draft-editor-one-per-line = One per line

# squid/bot/submission/ui/sections.py:83
draft-editor-opening-size = Opening size

# squid/bot/submission/ui/drafts.py:898
draft-editor-owner-submits = Ready. Only the draft's owner can submit it.

# squid/bot/submission/ui/sections.py:349
draft-editor-picker-other-pages = Choices on other pages are kept.

# squid/bot/submission/ui/sections.py:272
draft-editor-picker-required = **{ $label }** · Required

# squid/bot/submission/ui/build_edit.py:462, squid/bot/submission/ui/drafts.py:856
draft-editor-preview = Preview

# squid/bot/submission/ui/drafts.py:1295
draft-editor-preview-empty = No preview is available yet.

# squid/bot/submission/ui/drafts.py:1291
draft-editor-preview-failed = The preview could not be drawn.

# squid/bot/submission/ui/drafts.py:1276
draft-editor-preview-intro = **Preview** · This is the card others will see once you submit. It updates as you edit; images and schematics appear after submission.

# squid/bot/submission/ui/drafts.py:1293
draft-editor-preview-loading = Drawing the preview…

# squid/bot/submission/ui/drafts.py:1287
draft-editor-preview-stale = Could not refresh the preview. Showing the previous card.

# squid/bot/submission/ui/sections.py:758
draft-editor-problem-above-maximum = Too large

# squid/bot/submission/ui/sections.py:756
draft-editor-problem-below-minimum = Too small

# squid/bot/submission/ui/sections.py:752
draft-editor-problem-required = Required

# squid/bot/submission/ui/sections.py:754
draft-editor-problem-required-value = Must be confirmed

# squid/bot/submission/ui/sections.py:764
draft-editor-problem-too-few-items = Needs more entries

# squid/bot/submission/ui/sections.py:762
draft-editor-problem-too-long = Too long

# squid/bot/submission/ui/sections.py:766
draft-editor-problem-too-many-items = Too many entries

# squid/bot/submission/ui/sections.py:760
draft-editor-problem-too-short = Too short

# squid/bot/submission/ui/sections.py:774
draft-editor-problem-unknown-field = No longer part of the form

# squid/bot/submission/ui/sections.py:772
draft-editor-problem-unknown-option = No longer available, choose again

# squid/bot/submission/ui/sections.py:776
draft-editor-problem-wrong-type = Not a valid value, enter it again

# squid/bot/submission/ui/drafts.py:900
draft-editor-ready = Ready to submit.

# squid/bot/submission/ui/drafts.py:870, squid/bot/submission/ui/drafts.py:937
draft-editor-refresh = Refresh

# squid/bot/submission/ui/drafts.py:1064
draft-editor-remove-file = Remove

# squid/bot/submission/ui/drafts.py:744
draft-editor-reopen = Reopen draft

# squid/bot/submission/ui/drafts.py:1062
draft-editor-replace-file = Replace

# squid/bot/submission/ui/drafts.py:1123
draft-editor-replace-title = Replace file

# squid/bot/submission/ui/drafts.py:509
draft-editor-replacement-failed = The replacement could not be added. Try again or remove it.

# squid/bot/submission/ui/drafts.py:1124
draft-editor-replacement-label = New file

# squid/bot/submission/ui/sections.py:475, squid/bot/submission/ui/sections.py:500
draft-editor-required = ⚠️ *Required*

# squid/bot/submission/ui/drafts.py:883
draft-editor-required-next =
    { NUMBER($count) ->
        [one] One required field is empty. Choose **Edit** under **{ $section }**.
       *[other] { NUMBER($count) } required fields are empty. Choose **Edit** under **{ $section }**.
    }

# squid/bot/submission/ui/drafts.py:895
draft-editor-retry = Submit again after resolving the problems above.

# squid/bot/submission/ui/drafts.py:893
draft-editor-retry-owner = Ask the owner to resubmit after the problems above are resolved.

# squid/bot/submission/ui/sections.py:454
draft-editor-section-empty = *Optional. Nothing added yet.*

# squid/bot/submission/ui/sections.py:204
draft-editor-section-gone = This section is no longer part of the form.

# squid/bot/submission/ui/sections.py:693
draft-editor-size-format = Enter the size as width x height x depth, such as 5x7x4. Use ? for a value you don't know.

# squid/bot/submission/ui/sections.py:715
draft-editor-size-help = Width x height x depth in blocks. Use ? for a value you don't know.

# squid/bot/submission/ui/drafts.py:1340
draft-editor-status-creating = ⏳ Creating your build. This usually takes under a minute; this message updates when it is done.

# squid/bot/submission/ui/drafts.py:1347
draft-editor-status-done = ✅ Your build was saved as **#{ $build_id }** and is now pending review. You can still edit it while it waits.

# squid/bot/submission/ui/drafts.py:1352
draft-editor-status-done-unknown = ✅ Your build was saved and is now pending review.

# squid/bot/submission/ui/drafts.py:1317
draft-editor-status-editing =
    Your answers are saved as you go.
    -# Reopen this draft with `/build drafts` until { $expires }.

# squid/bot/submission/ui/drafts.py:1325
draft-editor-status-editing-kept = Your answers are saved as you go.

# squid/bot/submission/ui/drafts.py:1355
draft-editor-status-expired = This draft expired before it was submitted. Start a new one with `/build submit`; your answers are listed below for reference.

# squid/bot/submission/ui/drafts.py:1335
draft-editor-status-needs-changes = ⚠️ **Your draft needs changes.** Review the problems below before resubmitting.

# squid/bot/submission/ui/drafts.py:1329
draft-editor-status-waiting = ⏳ **Submitted. Waiting for your files to finish processing.** The submission continues on its own once they are ready. Editing answers or files will require resubmission.

# squid/bot/submission/ui/drafts.py:907
draft-editor-submit = Submit draft

# squid/bot/submission/ui/sections.py:768
draft-editor-tag-edition-conflict = Remove the incompatible tag or change the Minecraft edition.

# squid/bot/submission/ui/drafts.py:1307
draft-editor-title-creating = ## Submitting your build · { $category }

# squid/bot/submission/ui/drafts.py:1309
draft-editor-title-done = ## Build submitted · { $category }

# squid/bot/submission/ui/drafts.py:1313
draft-editor-title-editing = ## Build draft · { $category }

# squid/bot/submission/ui/drafts.py:1311
draft-editor-title-expired = ## Draft expired · { $category }

# squid/bot/submission/form.py:261
draft-editor-unused-options = Some values from the command could not be used: { $fields }. Fill them in below.

# squid/bot/submission/ui/drafts.py:1061
draft-editor-use-file = Use this file

# squid/bot/submission/ui/drafts.py:867
draft-editor-waiting-hint = This message updates when your files are ready.

# squid/bot/submission/ui/drafts.py:860
draft-editor-web = Continue draft on web

# squid/bot/submission/ui/sections.py:516, squid/bot/submission/ui/sections.py:606, squid/bot/submission/ui/showcase_tags.py:127
draft-editor-yes = Yes

# squid/bot/submission/ui/drafts.py:1168
draft-editors-heading = Editors

# squid/bot/submission/ui/drafts.py:1170
draft-editors-help = Editors can change answers and files. Only the owner, { $owner }, can submit or discard the draft. Editors lose access once it is submitted.

# squid/bot/submission/ui/drafts.py:1203
draft-editors-invite = Invite a Discord user to edit…

# squid/bot/submission/ui/drafts.py:1216
draft-editors-leave = Leave draft

# squid/bot/submission/ui/drafts.py:1161
draft-editors-left = You left this draft. You can dismiss this message.

# squid/bot/submission/ui/drafts.py:1180
draft-editors-none = Nobody else can edit this draft yet.

# squid/bot/submission/ui/drafts.py:1188
draft-editors-remove = Remove

# squid/bot/submission/ui/drafts.py:482
draft-hallway-candidate = { $axis } axis, { $sizes }. { $seal }. { $count } unresolved blocks. { $arrangements }

# squid/bot/submission/ui/drafts.py:848
draft-hallway-download = Hallway candidates and block coordinates

# squid/bot/submission/ui/drafts.py:477
draft-hallway-passage = An air path remains

# squid/bot/submission/ui/drafts.py:478
draft-hallway-seal-unknown = Seal uncertain

# squid/bot/submission/ui/drafts.py:476
draft-hallway-sealed = Sealed

# squid/bot/submission/ui/drafts.py:402
draft-history-add-files = Add submission files

# squid/bot/submission/ui/drafts.py:354
draft-history-answers = Edit submission answers

# squid/bot/submission/ui/drafts.py:496
draft-history-primary = Choose primary schematic

# squid/bot/submission/ui/drafts.py:416
draft-history-remove-file = Remove submission file

# squid/bot/submission/ui/drafts.py:506
draft-history-replace-file = Replace submission file

# squid/bot/submission/ui/drafts.py:836
draft-inference-action = Infer from schematic

# squid/bot/submission/ui/drafts.py:438
draft-inference-choose-source = Add a schematic under Files and choose the main schematic first.

# squid/bot/submission/ui/drafts.py:460
draft-inference-no-values = No new answers could be inferred from this schematic.

# squid/bot/submission/ui/drafts.py:444
draft-inference-not-ready = The schematic is not ready for inference. Check its status under Files, then try again after processing finishes.

# squid/bot/submission/ui/drafts.py:455
draft-inference-review = Schematic suggestions filled empty answers. Review the dimensions, orientation, name, credits, and restrictions below.

# squid/bot/submission/ui/sections.py:322
draft-options-clear = Clear search

# squid/bot/submission/ui/sections.py:329
draft-options-empty = No matching choices. Clear the search to see all choices.

# squid/bot/submission/ui/sections.py:307
draft-options-name = Name contains

# squid/bot/submission/ui/sections.py:295
draft-options-remove-server = Remove server

# squid/bot/submission/ui/sections.py:301
draft-options-search = Search choices

# squid/bot/submission/ui/sections.py:331
draft-options-unavailable = No choices are available.

# squid/bot/submission/ui/drafts.py:576
draft-recovery-community = Open community Discord

# squid/bot/submission/ui/drafts.py:586
draft-recovery-confirm = Permanently delete the answers and files in { $name }?

# squid/bot/submission/ui/drafts.py:583, squid/bot/submission/ui/saved_drafts.py:162
draft-recovery-delete = Delete draft

# squid/bot/submission/ui/drafts.py:629
draft-recovery-delete-failed = Could not delete this draft. Try again or get help.

# squid/bot/submission/ui/drafts.py:562
draft-recovery-deleted = Draft deleted.

# squid/bot/submission/ui/drafts.py:602
draft-recovery-failed = Could not open { $name }.

# squid/bot/submission/ui/drafts.py:594
draft-recovery-final = This cannot be undone.

# squid/bot/submission/ui/drafts.py:568, squid/bot/submission/ui/saved_drafts.py:155
draft-recovery-help = Get help

# squid/bot/submission/ui/drafts.py:596
draft-recovery-keep = Keep draft

# squid/bot/submission/ui/drafts.py:559
draft-recovery-list = My drafts

# squid/bot/submission/ui/drafts.py:588
draft-recovery-published = Your published build will stay in the catalogue.

# squid/bot/submission/ui/drafts.py:572
draft-recovery-request = I need help with { $name } on Discord. Draft ID: { $identifier }

# squid/bot/submission/ui/drafts.py:564
draft-recovery-retry = Try again

# squid/bot/edit_history.py:57
edit-history-conflict = This edit changed elsewhere or is no longer permitted.

# squid/bot/edit_history.py:82
edit-history-describe = { $verb } “{ $label }”

# squid/bot/edit_history.py:63
edit-history-failed = The edit could not be reversed.

# squid/bot/edit_history.py:60
edit-history-uncertain = The saved result needs checking. Refresh before editing again.

# squid/bot/submission/ui/expandable_size.py:117, squid/bot/submission/ui/sections.py:411
editor-detail-closed = Done. You can dismiss this message.

# squid/bot/submission/ui/sections.py:413
editor-detail-locked = These answers can no longer be edited here.

# squid/core/edits/domain.py:220
edits-commit-uncertain = The change may not have been saved. Check the values and try again.

# squid/core/edits/domain.py:234
edits-concurrent-write = Another edit committed first. Reload this item before trying again.

# squid/core/edits/domain.py:164
edits-final = This operation cannot be undone.

# squid/api/revisions.py:42
edits-invalid-revision = This revision does not match the item being edited.

# squid/core/edits/domain.py:230
edits-operation-expired = This edit has expired. Reload the item before editing again.

# squid/core/edits/domain.py:210
edits-operation-reused = This operation identifier was already used for another edit.

# squid/bot/edit_controller.py:229
edits-refresh = Refresh saved values

# squid/api/revisions.py:38
edits-revision-required = Send the ETag you read in the If-Match header.

# squid/core/builds/form/manifest.py:616
entrance-opening = Entrance opening

# squid/bot/errors.py:199
errors-command-already-running = Command already running

# squid/bot/errors.py:192
errors-command-on-cooldown = Command on cooldown

# squid/bot/errors.py:204, squid/bot/errors.py:219
errors-command-unavailable = Command unavailable

# squid/bot/errors.py:205, squid/bot/errors.py:220
errors-context-forbidden = You cannot use this command here.

# squid/bot/errors.py:177
errors-context-unavailable = This command cannot be used in a private message.

# squid/bot/errors.py:210
errors-invalid-arguments-hint = Check the command arguments and try again.

# squid/bot/errors.py:209, squid/bot/errors.py:214
errors-invalid-command-input = Invalid command input

# squid/bot/errors.py:181, squid/core/permissions/errors.py:63
errors-missing-permission = Missing permission

# squid/bot/errors.py:215
errors-one-of-the-command-options-is-invalid = One of the command options is invalid.

# squid/bot/errors.py:200
errors-operation-in-progress = Wait for the current operation to finish and try again.

# squid/bot/errors.py:186
errors-owner-only = Owner only

# squid/bot/errors.py:187
errors-owner-only-hint = Only the bot owner can use this command.

# squid/bot/errors.py:182
errors-permission-required = You do not have permission to use this command.

# squid/core/permissions/errors.py:61
errors-permission-withheld = Permission withheld

# squid/bot/errors.py:176
errors-server-only = Server only

# squid/bot/errors.py:231
errors-something-went-wrong = Something went wrong

# squid/bot/errors.py:193
errors-try-again-in-seconds = Try again in { NUMBER($seconds, minimumFractionDigits: 1, maximumFractionDigits: 1) } seconds.

# squid/bot/errors.py:248
errors-unexpected-reference = An unexpected error occurred. Reference: `{ $error_id }`

# squid/core/events/application.py:82
events-claim-limit-out-of-range = claim limit must be between 1 and 100

# squid/core/events/application.py:79
events-consumer-non-empty = consumer must be a non-empty name

# squid/core/events/application.py:64
events-max-attempts-positive = max_attempts must be positive

# squid/bot/submission/ui/category_change.py:173
expandable-size-depth = Opening depth

# squid/bot/submission/ui/category_change.py:172
expandable-size-height = Opening height

# squid/bot/submission/ui/category_change.py:171
expandable-size-width = Opening width

# squid/bot/submission/ui/expandable_size.py:218, squid/bot/submission/ui/expandable_size.py:535
expansion-add-parameter = Add parameter

# squid/bot/submission/ui/expandable_size.py:186
expansion-add-variant = Add variant

# squid/bot/submission/ui/expandable_size.py:255
expansion-adjustable = Adjustable

# squid/bot/submission/ui/expandable_size.py:56
expansion-axis-depth = Depth

# squid/bot/submission/ui/expandable_size.py:561
expansion-axis-fixed = fixed at { $value }

# squid/bot/submission/ui/expandable_size.py:284
expansion-axis-formula-note = This size follows a formula. Saving here replaces it.

# squid/bot/submission/ui/expandable_size.py:55
expansion-axis-height = Height

# squid/bot/submission/ui/expandable_size.py:251
expansion-axis-kind = This size is

# squid/bot/submission/ui/expandable_size.py:559
expansion-axis-same = same as the schematic

# squid/bot/submission/ui/expandable_size.py:566
expansion-axis-varies = differs by variant

# squid/bot/submission/ui/expandable_size.py:54
expansion-axis-width = Width

# squid/bot/submission/ui/expandable_size.py:347
expansion-build-depth = Build depth formula

# squid/bot/submission/ui/expandable_size.py:346
expansion-build-height = Build height formula

# squid/bot/submission/ui/expandable_size.py:602
expansion-build-size = Build size

# squid/bot/submission/ui/expandable_size.py:345
expansion-build-width = Build width formula

# squid/bot/submission/ui/expandable_size.py:154
expansion-clear = Build at one size only

# squid/bot/submission/ui/expandable_size.py:329, squid/bot/submission/ui/expandable_size.py:599
expansion-condition = Only when

# squid/bot/submission/ui/expandable_size.py:331
expansion-condition-help = For example: w >= 3 and w % 2 == 1

# squid/bot/submission/ui/expandable_size.py:94
expansion-diagnostic = ⚠️ { $place }: Squid can't calculate with this, so it's kept as written.

# squid/bot/submission/ui/sections.py:224
expansion-edit = Edit other sizes

# squid/bot/submission/ui/expandable_size.py:212
expansion-edit-parameter = Edit a parameter…

# squid/bot/submission/ui/expandable_size.py:254
expansion-fixed = Fixed

# squid/bot/submission/ui/expandable_size.py:183, squid/bot/submission/ui/expandable_size.py:334
expansion-formulas = Formulas

# squid/bot/submission/ui/expandable_size.py:119
expansion-heading = Other sizes

# squid/bot/submission/ui/expandable_size.py:268
expansion-largest = Largest size (blocks)

# squid/bot/submission/ui/expandable_size.py:269, squid/bot/submission/ui/expandable_size.py:476
expansion-largest-help = Leave blank if unknown, or write: no limit

# squid/bot/submission/ui/expandable_size.py:648
expansion-largest-invalid = Write a number of blocks, no limit, or leave it blank.

# squid/bot/submission/ui/expandable_size.py:96
expansion-more-diagnostics = …and { $hidden } more

# squid/bot/submission/ui/expandable_size.py:608
expansion-no-formulas = No formulas yet.

# squid/bot/submission/ui/expandable_size.py:81
expansion-no-sizes = Source notes only

# squid/bot/submission/ui/expandable_size.py:76
expansion-none = Built at one size

# squid/bot/submission/ui/expandable_size.py:326
expansion-opening-depth = Opening depth formula

# squid/bot/submission/ui/expandable_size.py:325
expansion-opening-height = Opening height formula

# squid/bot/submission/ui/expandable_size.py:324
expansion-opening-width = Opening width formula

# squid/bot/submission/ui/expandable_size.py:207
expansion-other-parameters = Other parameters

# squid/bot/submission/ui/category_change.py:310
expansion-other-sizes = Other sizes: { $summary }

# squid/bot/submission/ui/expandable_size.py:475
expansion-parameter-largest = Largest value

# squid/bot/submission/ui/expandable_size.py:462
expansion-parameter-meaning = What it measures

# squid/bot/submission/ui/expandable_size.py:468
expansion-parameter-minimum = Smallest value

# squid/bot/submission/ui/expandable_size.py:458
expansion-parameter-name = Name

# squid/bot/submission/ui/expandable_size.py:500
expansion-parameter-name-invalid = Use a name such as n or w2, as in formulas.

# squid/bot/submission/ui/expandable_size.py:504
expansion-parameter-name-taken = Another parameter has this name.

# squid/bot/submission/ui/expandable_size.py:483
expansion-parameter-steps = Steps

# squid/bot/submission/ui/expandable_size.py:484
expansion-parameter-steps-help = Repeating steps, such as 1 or 1, 2. Blank if unknown.

# squid/bot/submission/ui/expandable_size.py:684
expansion-path-opening = opening

# squid/bot/submission/ui/expandable_size.py:683
expansion-path-parameter = Parameter { $number }

# squid/bot/submission/ui/expandable_size.py:685
expansion-path-variant = Variant { $number } { $field }

# squid/bot/submission/ui/expandable_size.py:175
expansion-pick-variant = Variant to edit

# squid/bot/submission/ui/expandable_size.py:574
expansion-range-finite = { $start } to { $maximum }

# squid/bot/submission/ui/expandable_size.py:578
expansion-range-step = in steps of { $step }

# squid/bot/submission/ui/expandable_size.py:572
expansion-range-unbounded = { $start } and up

# squid/bot/submission/ui/expandable_size.py:576
expansion-range-unknown = from { $start }

# squid/bot/submission/ui/expandable_size.py:190
expansion-remove-variant = Remove variant

# squid/bot/submission/ui/expandable_size.py:665
expansion-sample-outside = ⚠️ Doesn't cover the size in your schematic. Check the ranges.

# squid/bot/submission/ui/expandable_size.py:663
expansion-sample-supported = ✅ Covers the size in your schematic.

# squid/bot/submission/ui/expandable_size.py:669
expansion-sample-unmapped = ⚠️ Give an opening width and height so Squid knows which sizes this covers.

# squid/bot/submission/ui/expandable_size.py:667
expansion-sample-unresolved = Squid can't tell whether this covers the size in your schematic.

# squid/bot/submission/ui/expandable_size.py:184, squid/bot/submission/ui/expandable_size.py:355
expansion-size = Size and volume

# squid/bot/submission/ui/expandable_size.py:142
expansion-source = From the original post

# squid/bot/submission/ui/expandable_size.py:260
expansion-start = Size, or smallest size (blocks)

# squid/bot/submission/ui/expandable_size.py:261
expansion-start-help = Leave blank if the source doesn't say.

# squid/bot/submission/ui/expandable_size.py:276
expansion-step = Grows in steps of (blocks)

# squid/bot/submission/ui/expandable_size.py:277
expansion-step-help = Leave blank if the source doesn't say.

# squid/bot/submission/ui/expandable_size.py:627
expansion-timing-invalid = Can't read this timing: { $line }

# squid/bot/submission/ui/expandable_size.py:185, squid/bot/submission/ui/expandable_size.py:370, squid/bot/submission/ui/expandable_size.py:376
expansion-timings = Timings

# squid/bot/submission/ui/expandable_size.py:362
expansion-timings-help = One per line, such as `opening: 2w+3 gt`. Kinds: opening, opening visible, opening reset, closing, closing visible, closing reset. Units: gt, rt or s.

# squid/bot/submission/ui/expandable_size.py:89
expansion-title = Titles show: { $title }

# squid/bot/submission/ui/expandable_size.py:591
expansion-variant = Variant { $number }

# squid/bot/submission/ui/expandable_size.py:80
expansion-variant-count = { $count } variants

# squid/bot/submission/ui/expandable_size.py:323
expansion-variant-name = Variant name

# squid/bot/submission/ui/expandable_size.py:350, squid/bot/submission/ui/expandable_size.py:604
expansion-volume = Volume formula

# squid/bot/submission/ui/expandable_size.py:352
expansion-volume-help = Only if it isn't width x height x depth.

# squid/bot/feedback_cog.py:79
feedback-channel-unavailable = Feedback is unavailable: this channel is inaccessible.

# squid/bot/feedback_cog.py:115
feedback-context-dm = Submitted in a direct message.

# squid/bot/feedback_cog.py:110
feedback-context-server =
    Server: { $server }
    { $url }

# squid/bot/feedback_cog.py:125
feedback-owner-dm-failed = Your feedback was posted, but I couldn't DM the bot owner. Please contact them directly.

# squid/bot/feedback_cog.py:71
feedback-owner-missing = Feedback is unavailable: no bot owner is configured.

# squid/bot/feedback_cog.py:84
feedback-report =
    { $kind ->
        [bug] Bug report: { $message }
       *[suggestion] Suggestion: { $message }
    }

# squid/bot/give_redstoner_cog.py:237
give-redstoner-could-not-find-the-redstoner = Could not find the redstoner role.

# squid/bot/give_redstoner_cog.py:114
give-redstoner-deploy-role-controls = Deploy role controls

# squid/bot/give_redstoner_cog.py:271
give-redstoner-gave-the-redstoner-role = Gave { $member } the redstoner role.

# squid/bot/give_redstoner_cog.py:225
give-redstoner-in = { $reason } in { $url }

# squid/bot/give_redstoner_cog.py:129
give-redstoner-redstoner-automation = Redstoner automation

# squid/bot/give_redstoner_cog.py:140
give-redstoner-redstoner-role-controls = Redstoner role controls deployed.

# squid/bot/give_redstoner_cog.py:120
give-redstoner-role = Role

# squid/bot/give_redstoner_cog.py:127
give-redstoner-server = Server

# squid/bot/give_redstoner_cog.py:124
give-redstoner-source-channel = Source channel

# squid/bot/give_redstoner_cog.py:121
give-redstoner-value = { $role_mention }

# squid/bot/give_redstoner_cog.py:125
give-redstoner-value-2 = { $source_channel_mention }

# squid/bot/catalogue/search/filters.py:155, squid/bot/catalogue/search/filters.py:175
guided-search-add-filter = Add filter

# squid/bot/catalogue/search/filters.py:187
guided-search-cancel-batch = Cancel adding filters

# squid/bot/catalogue/search/filters.py:189
guided-search-change-field = Choose another field

# squid/bot/catalogue/search/filters.py:194
guided-search-check-presence = Check presence

# squid/bot/catalogue/search/filters.py:153
guided-search-close-filters = Close filters

# squid/bot/catalogue/search/filters.py:334
guided-search-comparison = Comparison

# squid/bot/catalogue/search/filters.py:147
guided-search-edit-query = Type a query

# squid/bot/catalogue/search/filters.py:395
guided-search-edit-text = Edit keywords

# squid/bot/catalogue/search/filters.py:382
guided-search-field-presence = Field presence

# squid/bot/catalogue/search/filters.py:184
guided-search-filter-heading = Filter by { $name }

# squid/bot/catalogue/search/filters.py:182
guided-search-filter-progress = Filter by { $name } ({ $step } of { $total })

# squid/bot/catalogue/search/filters.py:386
guided-search-is-not-set = Is not set

# squid/bot/catalogue/search/filters.py:385
guided-search-is-set = Is set

# squid/bot/catalogue/search/filters.py:398
guided-search-keywords = Keywords

# squid/bot/catalogue/search/filters.py:370, squid/bot/catalogue/search/filters.py:401
guided-search-negated = Exclude matches

# squid/bot/catalogue/search/filters.py:606
guided-search-no = No

# squid/bot/catalogue/search/filters.py:328
guided-search-operator-at-least = at least

# squid/bot/catalogue/search/filters.py:326
guided-search-operator-at-most = at most

# squid/bot/catalogue/search/filters.py:329
guided-search-operator-between = between

# squid/bot/catalogue/search/filters.py:324
guided-search-operator-equal = is

# squid/bot/catalogue/search/filters.py:327
guided-search-operator-greater = more than

# squid/bot/catalogue/search/filters.py:325
guided-search-operator-less = less than

# squid/bot/catalogue/search/filters.py:292
guided-search-query-label = Words and filters, e.g. door width<=5

# squid/bot/catalogue/search/filters.py:288
guided-search-query-title = Search query

# squid/bot/catalogue/search/filters.py:269
guided-search-remove-clause = Remove

# squid/bot/catalogue/browse.py:944
guided-search-reset = Reset

# squid/bot/catalogue/search/filters.py:495
guided-search-search-filter = Search fields

# squid/bot/catalogue/search/filters.py:510
guided-search-search-options = Search sort orders

# squid/bot/catalogue/search/filters.py:536
guided-search-search-values = Search { $name }

# squid/bot/catalogue/search/filters.py:217
guided-search-selected-field = Set { $name } filter

# squid/bot/catalogue/search/filters.py:141
guided-search-sort = Sort by

# squid/bot/catalogue/search/filters.py:161
guided-search-sorting = Sort

# squid/bot/catalogue/search/filters.py:361
guided-search-upper = And (only for between)

# squid/bot/catalogue/search/filters.py:254
guided-search-use-all = Match all of these values

# squid/bot/catalogue/search/filters.py:256
guided-search-use-any = Match any of these values

# squid/bot/catalogue/search/filters.py:606
guided-search-yes = Yes

# squid/bot/help_cog.py:31
help-account = Account

# squid/bot/help_cog.py:34
help-administration-setup = Administration & setup

# squid/bot/help_cog.py:26
help-build = Build

# squid/bot/help_cog.py:144
help-choose-subcommand = Choose a subcommand

# squid/bot/help_cog.py:167
help-command-not-found = Command not found

# squid/bot/help_cog.py:166
help-command-unavailable = No command named `{ $needle }` is available.

# squid/bot/help_cog.py:32
help-community = Community

# squid/bot/help_cog.py:28
help-discover = Discover

# squid/bot/help_cog.py:178
help-documentation = Documentation

# squid/bot/help_cog.py:50
help-information = Information

# squid/bot/help_cog.py:188
help-invite = Invite

# squid/bot/help_cog.py:117
help-no-commands-are-available = No commands are available.

# squid/bot/help_cog.py:210
help-no-details-provided = No details provided

# squid/bot/help_cog.py:116
help-redstone-squid-help = Redstone Squid help

# squid/bot/help_cog.py:182
help-regulations = Regulations

# squid/bot/help_cog.py:175
help-source = Source

# squid/bot/help_cog.py:176
help-submission-form = Submission form

# squid/bot/help_cog.py:231
help-the-command-to-get-help-for = The command to get help for.

# squid/core/idempotency/infrastructure/crypto.py:61
idempotency-active-idempotency-encryption = The active idempotency encryption key is absent from the keyring.

# squid/core/idempotency/domain.py:63
idempotency-domain-idempotency-key-conflict = Idempotency key conflict

# squid/core/idempotency/infrastructure/crypto.py:67
idempotency-idempotency-encryption-keys = Idempotency encryption keys must be exactly 32 bytes.

# squid/core/idempotency/domain.py:60
idempotency-idempotency-key-used = The idempotency key was already used for a different request.

# squid/core/idempotency/application.py:70
idempotency-idempotency-retention = Idempotency retention must be at least one hour.

# squid/core/idempotency/domain.py:70
idempotency-request-idempotency-key = A request with this idempotency key is still in progress.

# squid/core/idempotency/domain.py:73
idempotency-request-in-progress = Idempotent request in progress

# squid/bot/impersonation.py:100
impersonation-closed = Session closed.

# squid/bot/impersonation.py:112
impersonation-command-build = build

# squid/bot/impersonation.py:113
impersonation-command-build-help = Open a build editor in a debugging session

# squid/bot/impersonation.py:103
impersonation-command-draft = draft

# squid/bot/impersonation.py:104
impersonation-command-draft-help = Open a draft in a debugging session

# squid/bot/impersonation.py:68
impersonation-command-inspect = inspect

# squid/bot/impersonation.py:69
impersonation-command-inspect-help = Inspect a debugging session

# squid/bot/impersonation.py:45
impersonation-command-start = start

# squid/bot/impersonation.py:46
impersonation-command-start-help = Start a debugging session for a guild member

# squid/bot/impersonation.py:88
impersonation-command-stop = stop

# squid/bot/impersonation.py:89
impersonation-command-stop-help = End a debugging session

# squid/bot/impersonation.py:83
impersonation-details = Target account { $target_id }. Session end { $ends }.

# squid/bot/impersonation.py:41
impersonation-group-description = Manage account debugging sessions

# squid/bot/impersonation.py:40
impersonation-group-name = impersonate

# squid/bot/impersonation.py:34
impersonation-option-build = build

# squid/bot/impersonation.py:34
impersonation-option-build-help = Build ID

# squid/bot/impersonation.py:30
impersonation-option-draft = draft

# squid/bot/impersonation.py:31
impersonation-option-draft-help = Submission draft UUID

# squid/bot/impersonation.py:18
impersonation-option-member = member

# squid/bot/impersonation.py:19
impersonation-option-member-help = Member whose Squid account to use

# squid/bot/impersonation.py:22
impersonation-option-reason = reason

# squid/bot/impersonation.py:23
impersonation-option-reason-help = Reason for debugging this account

# squid/bot/impersonation.py:26
impersonation-option-session = session

# squid/bot/impersonation.py:27
impersonation-option-session-help = Debugging session UUID

# squid/bot/impersonation.py:63
impersonation-started = Debugging session { $session_id } is open for 15 minutes.

# squid/bot/submission/ui/inference.py:194
inference-candidate = Candidate { $number }: { $category }

# squid/bot/submission/ui/inference.py:192
inference-candidate-uncategorized = Candidate { $number }: choose a build kind

# squid/bot/submission/ui/inference.py:68
inference-candidates-empty = No retained candidates are available yet. Reopen this run to refresh.

# squid/bot/submission/ui/inference.py:56
inference-candidates-heading = Inferred candidates

# squid/bot/submission/ui/inference.py:51
inference-candidates-hint = Choose a candidate. Missing facts and file assignments require review.

# squid/bot/submission/ui/inference.py:101
inference-candidates-open = Open candidate draft

# squid/bot/submission/ui/inference.py:124
inference-candidates-open-draft = Open draft

# squid/bot/submission/ui/inference.py:143
inference-candidates-recovered = Retained inference recovered. Open a candidate to continue.

# squid/bot/submission/ui/inference.py:59
inference-candidates-retry = Retry retained inference

# squid/bot/submission/ui/inference.py:157
inference-candidates-review-finished = Marked reviewed. These candidates leave the staff inbox and expire in a week.

# squid/bot/submission/ui/inference.py:62
inference-candidates-reviewed = Mark reviewed

# squid/bot/submission/ui/inference.py:120
inference-candidates-saved = Draft saved. Open it to review facts and supplied files.

# squid/bot/showcase/catalogue.py:61
layout-catalogue-build = Build card

# squid/bot/showcase/catalogue.py:58
layout-catalogue-published = Published record

# squid/bot/showcase/catalogue.py:72
layout-catalogue-sample-holder = Sample holder #{ $build_id }

# squid/bot/showcase/catalogue.py:59
layout-catalogue-search = Search result

# squid/bot/showcase/inspector.py:47
layout-inspector-developer-snapshot = Developer snapshot

# squid/bot/showcase/inspector.py:31
layout-inspector-hide-inspector = Hide inspector

# squid/bot/showcase/inspector.py:24
layout-inspector-inspect = Inspect

# squid/bot/showcase/inspector.py:22
layout-inspector-refresh-inspector = Refresh inspector

# squid/bot/showcase/review.py:113, squid/bot/showcase/review.py:52
layout-review-approve = Approve

# squid/bot/showcase/review.py:159
layout-review-approve-build = Approve build

# squid/bot/showcase/review.py:260
layout-review-close-forbidden = Only the host can close this room.

# squid/bot/showcase/review.py:218
layout-review-close-room-host-only = Close room · host only

# squid/bot/showcase/review.py:58
layout-review-comment = Comment

# squid/bot/showcase/review.py:50
layout-review-decision = Decision

# squid/bot/showcase/review.py:189
layout-review-demo-description = Disposable reviews of a 4x4x3 door opening in 16 ticks. This does not create a production vote.

# squid/bot/showcase/review.py:73
layout-review-describe-the-change-you-want = Describe the change you want.

# squid/bot/showcase/review.py:85
layout-review-edit-review = Edit review

# squid/bot/showcase/review.py:197
layout-review-join-hint = Join to open your own reviewer panel. Invite someone else to review too.

# squid/bot/showcase/review.py:212
layout-review-join-review = Join review

# squid/bot/showcase/review.py:243
layout-review-panel-exists = You already have a reviewer panel in this room.

# squid/bot/showcase/review.py:208
layout-review-recent-activity = Recent activity

# squid/bot/showcase/review.py:125
layout-review-redo-mine = Redo mine

# squid/bot/showcase/review.py:54
layout-review-request-changes = Request changes

# squid/bot/showcase/review.py:186
layout-review-review-room-flush-piston-door = Review room · Flush piston door

# squid/bot/showcase/review.py:48
layout-review-review-sample-build = Review sample build

# squid/bot/showcase/review.py:82
layout-review-this-review-room-has-closed = This review room has closed.

# squid/bot/showcase/review.py:195
layout-review-undo-example = Approve as Alice and Bob, then undo Alice. Bob's approval stays.

# squid/bot/showcase/review.py:119
layout-review-undo-mine = Undo mine

# squid/bot/showcase/review.py:207
layout-review-waiting-for-reviewers = Waiting for reviewers.

# squid/bot/showcase/review.py:110
layout-review-write-review = Write review

# squid/bot/showcase/review.py:108
layout-review-your-comment = Your comment

# squid/bot/showcase/review.py:107
layout-review-your-decision = Your decision

# squid/bot/showcase/workbench.py:374
layout-workbench-add-tag = Add { $tag }

# squid/bot/showcase/workbench.py:134
layout-workbench-build-title = Build title

# squid/bot/showcase/workbench.py:195
layout-workbench-build-workbench = Build workbench

# squid/bot/showcase/workbench.py:198
layout-workbench-demo-description = A form, an undo stack, and a live preview in another message. All data here is disposable.

# squid/bot/showcase/workbench.py:143
layout-workbench-description = Description

# squid/bot/showcase/workbench.py:319
layout-workbench-dimensions = Dimensions

# squid/bot/showcase/workbench.py:136
layout-workbench-dimensions-hint = Dimensions (width x height x depth)

# squid/bot/showcase/workbench.py:160
layout-workbench-dimensions-validation = Use three positive sizes, such as 4x4x3.

# squid/bot/showcase/workbench.py:204
layout-workbench-draft = Draft

# squid/bot/showcase/workbench.py:174, squid/bot/showcase/workbench.py:208
layout-workbench-edit-build = Edit build

# squid/bot/showcase/workbench.py:133
layout-workbench-edit-sample-build = Edit sample build

# squid/bot/showcase/workbench.py:242
layout-workbench-fail-next-publish = Fail next publish

# squid/bot/showcase/workbench.py:240
layout-workbench-failure-armed = Failure armed

# squid/bot/showcase/workbench.py:320
layout-workbench-opening-time = Opening time

# squid/bot/showcase/workbench.py:140
layout-workbench-opening-time-in-ticks = Opening time in ticks

# squid/bot/showcase/workbench.py:221
layout-workbench-oversized-sample = Oversized sample

# squid/bot/showcase/workbench.py:350
layout-workbench-pagination-hint = Try the oversized sample: records paginate, text shortens, and tag controls paginate.

# squid/bot/showcase/workbench.py:205
layout-workbench-publication = Publication

# squid/bot/showcase/workbench.py:234
layout-workbench-publish-sample = Publish sample

# squid/bot/showcase/workbench.py:325
layout-workbench-related-sample-records = Related sample records

# squid/bot/showcase/workbench.py:371
layout-workbench-remove-tag = Remove { $tag }

# squid/bot/showcase/workbench.py:215
layout-workbench-small-sample = Small sample

# squid/bot/showcase/workbench.py:321
layout-workbench-tags = Tags

# squid/bot/showcase/workbench.py:334
layout-workbench-toggle-tags = Add or remove tags

# squid/bot/catalogue/library.py:181
library-add = Add to { $name }

# squid/bot/catalogue/library.py:240
library-back = Back

# squid/bot/catalogue/library.py:161
library-bookmark = Bookmark

# squid/bot/catalogue/library.py:74
library-changed = Your account changed. Reopen Saved builds.

# squid/bot/catalogue/library.py:152
library-code = Collection ID · { $collection_id }

# squid/bot/catalogue/library.py:170, squid/bot/catalogue/library.py:244
library-collections = Collections

# squid/bot/catalogue/library.py:185
library-empty = No builds saved here yet.

# squid/bot/catalogue/library.py:64
library-invalid = Enter a collection link or ID.

# squid/bot/catalogue/library.py:228
library-link = Anyone with the link

# squid/bot/catalogue/library.py:219
library-new = New collection

# squid/bot/catalogue/library.py:227
library-private = Only me

# squid/bot/submission/cog.py:61
library-query-gone = That search is no longer saved.

# squid/bot/catalogue/library.py:181
library-remove = Remove from { $name }

# squid/bot/catalogue/library.py:155
library-save = Save build #{ $build_id }

# squid/bot/catalogue/library.py:170, squid/bot/catalogue/library.py:242
library-saved = Bookmarks

# squid/bot/catalogue/library.py:213
library-searches = Saved searches

# squid/bot/catalogue/library.py:145
library-share = Share link

# squid/bot/catalogue/library.py:224
library-sharing = Who can open it?

# squid/bot/catalogue/library.py:221
library-title = Name

# squid/bot/catalogue/library.py:159
library-unsave = Remove bookmark

# squid/bot/submission/ui/lineage.py:94
lineage-confirm = Confirm source as creator

# squid/bot/submission/ui/lineage.py:90
lineage-confirmed = A creator of this variation confirmed the source.

# squid/bot/submission/ui/lineage.py:63
lineage-empty = No published relatives yet.

# squid/bot/submission/ui/lineage.py:79
lineage-explore = Explore lineage

# squid/bot/submission/ui/lineage.py:117
lineage-offline = Source confirmation is unavailable.

# squid/bot/submission/ui/lineage.py:76
lineage-open = Open build

# squid/bot/submission/ui/lineage.py:86
lineage-source = Based on

# squid/bot/submission/ui/lineage.py:57
lineage-title = Design lineage · #{ $identifier }

# squid/bot/submission/ui/lineage.py:99
lineage-unconfirmed = Awaiting confirmation from a creator of this variation.

# squid/bot/submission/ui/lineage.py:105
lineage-variations = Variations

# squid/bot/lookup.py:115
lookup-bounded = Up to 25 matches are shown. Search by name to narrow the results.

# squid/bot/lookup.py:126
lookup-cancel = Cancel

# squid/core/media/application/jobs.py:183
media-artifact-dimensions-either = Media artifact dimensions must either both be present or both be absent.

# squid/core/media/errors.py:43
media-attachment-exceeds-processing = The attachment exceeds one or more processing limits.

# squid/core/media/errors.py:140
media-attachment-upload-identifier = The attachment upload identifier is already in use.

# squid/core/media/errors.py:117
media-check-attachment-type = Check the attachment type and upload it again.

# squid/core/media/errors.py:46
media-choose-fewer-smaller = Choose fewer, smaller, or less resource-intensive attachments and try again.

# squid/core/media/application/jobs.py:214
media-claimed-media-job = Claimed media job metadata is invalid.

# squid/core/media/errors.py:126
media-draft-attachment-not-found = Draft attachment not found.

# squid/core/media/errors.py:152
media-draft-attachment-processing = Draft attachment processing is temporarily unavailable.

# squid/core/media/errors.py:114
media-draft-attachment-upload = The draft attachment upload request is invalid.

# squid/core/media/errors.py:127
media-errors-attachment-not-found = Attachment not found

# squid/core/media/errors.py:153
media-errors-attachment-processing-unavailable = Attachment processing unavailable

# squid/core/media/errors.py:141
media-errors-attachment-upload-conflict = Attachment upload conflict

# squid/core/media/errors.py:92
media-errors-draft-changed = Draft changed

# squid/core/media/errors.py:76
media-errors-draft-media-locked = Draft media locked

# squid/core/media/errors.py:101
media-errors-draft-not-found = Draft not found

# squid/core/media/errors.py:197
media-errors-export-the-file-again-and-retry-or = Export the file again and retry, or remove it from the submission.

# squid/core/media/errors.py:166
media-errors-export-the-file-again-in-a-common = Export the file again in a common image or video format and retry.

# squid/core/media/errors.py:115
media-errors-invalid-attachment-upload = Invalid attachment upload

# squid/core/media/errors.py:195
media-errors-media-processing-failed = Media processing failed.

# squid/core/media/errors.py:129
media-errors-reload-the-draft-and-choose-one-of = Reload the draft and choose one of its current attachments.

# squid/core/media/errors.py:78
media-errors-reload-the-draft-before-trying-again = Reload the draft before trying again.

# squid/core/media/domain/models.py:89
media-every-media-limit = Every media limit must be positive.

# squid/core/media/errors.py:163
media-file-processing-failed = The media file cannot be normalized.

# squid/core/media/application/commands.py:34
media-image-not-accept = Image processing does not accept a poster path.

# squid/core/media/errors.py:272
media-job-claim-expired = The media job claim is no longer valid.

# squid/core/media/errors.py:155
media-keep-attachment-locally = Keep the attachment locally and try uploading it again later.

# squid/core/media/application/jobs.py:180
media-media-artifact-byte = Media artifact byte size must be positive.

# squid/core/media/application/jobs.py:580
media-media-artifact-cleanup = Media artifact cleanup limit must be between 1 and { $maximum }.

# squid/core/media/application/jobs.py:189
media-media-artifact-dimensions = Media artifact dimensions must be positive.

# squid/core/media/application/jobs.py:368
media-media-attempts-positive = Media processing attempts must be positive.

# squid/core/media/domain/models.py:65
media-media-batch-totals = Media batch totals cannot be negative.

# squid/core/media/errors.py:73
media-media-changed-submission = Media cannot be changed while this submission draft is locked.

# squid/core/media/application/jobs.py:1004
media-media-content-types = Media content types must be 1-255 printable characters without surrounding whitespace.

# squid/core/media/domain/models.py:125
media-media-dimensions-positive = Media dimensions must be positive.

# squid/core/media/application/jobs.py:93
media-media-draft-upload = Media draft upload authorization is invalid.

# squid/core/media/domain/models.py:131
media-media-duration-negative = Media duration cannot be negative.

# squid/core/media/domain/models.py:134
media-media-frame-count = Media frame count cannot be negative.

# squid/core/media/domain/models.py:128
media-media-frame-rate = Media frame rate must be non-negative with a positive denominator.

# squid/core/media/application/jobs.py:495
media-media-job-claim = Media job claim limit must be between 1 and { $maximum }.

# squid/core/media/application/jobs.py:670
media-media-job-heartbeat = Media job heartbeat interval must be positive.

# squid/core/media/application/jobs.py:998
media-media-object-keys = Media object keys must be non-empty relative paths without traversal.

# squid/core/media/errors.py:182
media-media-processing-temporarily = Media processing is temporarily unavailable.

# squid/core/media/application/jobs.py:667
media-media-queue-processor = Media queue and processor limits must match.

# squid/core/media/application/jobs.py:991
media-media-sha-lowercase = Media SHA-256 values must be lowercase hexadecimal.

# squid/core/media/application/jobs.py:156
media-media-source-byte = Media source byte size must be positive.

# squid/core/media/application/jobs.py:546
media-media-source-cleanup = Media source cleanup limit must be between 1 and { $maximum }.

# squid/core/media/application/commands.py:29
media-media-source-normalized = Media source, normalized output, and poster paths must be distinct.

# squid/core/media/application/jobs.py:918
media-media-upload-changed = Media upload changed while it was being staged.

# squid/core/media/application/jobs.py:110, squid/core/media/application/jobs.py:131
media-media-upload-draft = Media upload and draft identifiers cannot be nil UUIDs.

# squid/core/media/application/jobs.py:408, squid/core/media/application/jobs.py:897
media-media-upload-exceeds = Media upload exceeds the { $limit }-byte source limit.

# squid/core/media/errors.py:227
media-media-upload-exists = Media upload { $upload_id } already exists with different metadata.

# squid/core/media/application/jobs.py:153
media-media-upload-identifiers = Media upload identifiers cannot be nil UUIDs.

# squid/core/media/application/jobs.py:113, squid/core/media/application/jobs.py:892
media-media-uploads-empty = Media uploads cannot be empty.

# squid/core/media/application/jobs.py:889
media-media-uploads-staged = Media uploads must be staged as regular files.

# squid/core/media/domain/models.py:175
media-normalized-artifact-dimensions = Normalized artifact dimensions and size are invalid.

# squid/core/media/domain/models.py:178
media-normalized-artifact-sha = Normalized artifact SHA-256 must be lowercase hexadecimal.

# squid/core/media/domain/models.py:208
media-normalized-images-png = Processed images must use a supported raster format.

# squid/core/media/errors.py:261
media-normalized-media-object = A normalized media object is being cleaned up.

# squid/core/media/domain/models.py:196
media-normalized-media-source = Normalized media source size cannot be negative.

# squid/core/media/errors.py:252
media-normalized-object-unconfirmed = Object storage did not confirm a normalized media artifact.

# squid/core/media/domain/models.py:202
media-normalized-video-poster = A normalized video must have a poster artifact.

# squid/core/media/domain/models.py:199
media-normalized-videos-poster = Only normalized videos have a poster artifact.

# squid/core/media/errors.py:245
media-queued-raw-media = The queued raw media object is inconsistent with its metadata.

# squid/core/media/errors.py:94
media-reload-draft-upload = Reload the draft and upload the attachment again.

# squid/core/media/errors.py:103
media-reload-uploading-attachment = Reload your drafts before uploading the attachment again.

# squid/core/media/domain/models.py:205
media-report-actions-duplicate = Normalization report actions cannot contain duplicates.

# squid/core/media/application/jobs.py:192
media-reports-not-pixel = Normalization reports do not have pixel dimensions.

# squid/core/media/errors.py:143
media-retry-upload-attachment = Retry the upload with a new attachment identifier.

# squid/core/media/errors.py:89
media-submission-draft-changed = The submission draft changed while its attachment was uploading.

# squid/core/media/errors.py:100
media-submission-draft-not-found = Submission draft not found.

# squid/core/media/domain/models.py:215
media-video-format-unsupported = Processed videos must contain a supported video and JPEG thumbnail.

# squid/core/media/application/commands.py:37
media-video-requires-poster = Video processing requires a poster destination.

# squid/core/media/application/jobs.py:195
media-visual-media-artifacts = Visual media artifacts require pixel dimensions.

# squid/core/messages/errors.py:10
messages-tracked-message-not-found = Tracked message not found.

# squid/core/minecraft_auth/errors.py:119
minecraft-auth-account-approve-requested = This account cannot approve the requested Java identity.

# squid/core/minecraft_auth/errors.py:87
minecraft-auth-challenge-awaiting-approval = The authorization challenge is awaiting approval.

# squid/core/minecraft_auth/errors.py:109
minecraft-auth-challenge-exchanged = The authorization challenge was already exchanged.

# squid/core/minecraft_auth/errors.py:99
minecraft-auth-challenge-expired = The authorization challenge has expired.

# squid/core/minecraft_auth/errors.py:77
minecraft-auth-challenge-invalid = The authorization challenge is invalid.

# squid/core/minecraft_auth/errors.py:55
minecraft-auth-current-privacy-required = Current privacy consent is required.

# squid/core/minecraft_auth/errors.py:143
minecraft-auth-fabric-pkce-proof = The Fabric PKCE proof is invalid.

# squid/core/minecraft_auth/application/services.py:565
minecraft-auth-installation-label-length = Installation label must contain 1 to 80 characters.

# squid/core/minecraft_auth/application/services.py:252
minecraft-auth-minecraft-authorization-limits = Minecraft authorization limits must be positive.

# squid/core/minecraft_auth/application/crypto.py:49
minecraft-auth-minecraft-authorization-pepper = Minecraft authorization pepper must not be empty.

# squid/core/minecraft_auth/errors.py:153
minecraft-auth-minecraft-player-token = The Minecraft player token is invalid.

# squid/core/minecraft_auth/errors.py:65
minecraft-auth-paper-installation-credential = The Paper installation credential is invalid.

# squid/core/minecraft_auth/errors.py:45
minecraft-auth-paper-installation-unavailable = The Paper installation is unavailable.

# squid/core/minecraft_auth/domain/models.py:52
minecraft-auth-public-sponsor-opt-in-required = Sponsor opt-in requires an enabled public server profile.

# squid/core/minecraft_auth/domain/models.py:70
minecraft-auth-published-paper-server = A published Paper server must have its public profile enabled.

# squid/core/minecraft_auth/domain/models.py:45
minecraft-auth-server-profile-length = Server profile { $label } must contain 1 to { $maximum } characters.

# squid/core/minecraft_auth/errors.py:131
minecraft-auth-too-many-authorization = Too many authorization challenges are active.

# squid/core/builds/application/moderation.py:72
moderation-approved-pair = Choose two different published builds in the same category.

# squid/bot/moderation.py:57
moderation-attachments = Failed attachments

# squid/bot/moderation.py:253
moderation-cancel = Cancel

# squid/bot/moderation.py:220
moderation-cancelled = Merge cancelled.

# squid/bot/moderation.py:148
moderation-compare = Compare #{ $other }

# squid/bot/moderation.py:250
moderation-confirm = Merge into #{ $keep }

# squid/bot/moderation.py:37
moderation-conflict = Conflicting measurements

# squid/bot/moderation.py:48
moderation-credit = Missing credits

# squid/bot/moderation.py:38
moderation-duplicate = Possible duplicates

# squid/bot/moderation.py:238
moderation-duplicate-open = Open #{ $duplicate }

# squid/bot/moderation.py:137
moderation-edit = Edit

# squid/bot/moderation.py:158
moderation-empty = Nothing to review here.

# squid/bot/moderation.py:46
moderation-evidence = No source, link or schematic

# squid/bot/moderation.py:35
moderation-incomplete = Incomplete builds

# squid/bot/moderation.py:222
moderation-inspect = Open #{ $keep }

# squid/bot/moderation.py:233
moderation-keep = Keep #{ $keep }

# squid/bot/moderation.py:62
moderation-match = Possible match with { $ids }

# squid/bot/moderation.py:36
moderation-media = Media issues

# squid/bot/moderation.py:142
moderation-media-fix = Fix attachments

# squid/bot/moderation.py:228
moderation-merged = Merged #{ $duplicate } into #{ $keep }.

# squid/bot/moderation.py:55
moderation-mirror = Image mirror failed

# squid/core/builds/application/moderation.py:95
moderation-missing = One of these builds no longer exists.

# squid/bot/moderation.py:129
moderation-open = Review

# squid/bot/moderation.py:232
moderation-pair = Compare builds

# squid/bot/moderation.py:34
moderation-pending = Pending builds

# squid/bot/moderation.py:168
moderation-refresh = Refresh

# squid/bot/moderation.py:234
moderation-remove = Withdraw #{ $duplicate }

# squid/bot/moderation.py:171
moderation-reports = Reports

# squid/bot/moderation.py:50
moderation-size = Unknown volume

# squid/bot/moderation.py:252
moderation-swap = Swap builds

# squid/bot/moderation.py:59
moderation-verify = Verify inferred details

# squid/bot/moderation.py:131
moderation-view = Open build

# squid/bot/moderation.py:53
moderation-volume = { $reported } blocks reported, { $calculated } from dimensions

# squid/bot/moderation.py:244
moderation-warning = Copies credits to #{ $keep }, including creator edit access. Files and history stay on each build.

# squid/bot/catalogue/browse.py:1193, squid/bot/catalogue/browse.py:711, squid/bot/catalogue/build_feedback.py:44, squid/bot/catalogue/build_records.py:233, squid/bot/catalogue/build_records.py:399
navigation-build-unavailable = That build is unavailable.

# squid/bot/submission/ui/drafts.py:544, squid/bot/submission/ui/drafts.py:718
navigation-draft-unavailable = That draft is unavailable.

# squid/bot/navigation/cog.py:36
navigation-invalid-address = That screen address is invalid. Try /builds, /drafts, or /account.

# squid/bot/accounts/workspace.py:146
navigation-tab-unavailable = That account tab is unavailable.

# squid/bot/notifications_view.py:314
notification-choose-creator = Choose a creator

# squid/bot/notifications_view.py:327
notification-choose-record = Choose a record

# squid/bot/notifications_view.py:275, squid/bot/notifications_view.py:340
notification-choose-tag = Choose filter tag

# squid/bot/notifications_view.py:280
notification-clear-tag = Clear filter tag

# squid/bot/notifications_view.py:316, squid/bot/notifications_view.py:329
notification-follow = Follow

# squid/bot/notifications_view.py:307
notification-history-follow = Follow

# squid/bot/notifications_view.py:184
notification-history-preferences = Change notification preferences

# squid/bot/notifications_view.py:585
notification-history-read = Change read state

# squid/bot/notifications_view.py:300
notification-history-unfollow = Unfollow

# squid/bot/notifications_view.py:404
notification-tag-false = False

# squid/bot/notifications_view.py:403
notification-tag-true = True

# squid/bot/notifications_view.py:348
notification-tag-unavailable = That tag is no longer available. Choose another tag.

# squid/bot/notification_text.py:12
notifications-build = A build

# squid/bot/notification_text.py:15
notifications-build-number = Build #{ $build_id }

# squid/bot/notifications_cog.py:59
notifications-channel-preferences = Open your inbox, follows, and delivery preferences

# squid/bot/notification_text.py:20
notifications-confirmed-summary = { $build } was approved.

# squid/bot/notification_text.py:26
notifications-creator-summary = { $build } by a creator you follow was approved.

# squid/core/notifications/application.py:345
notifications-delivery-claim-limit = delivery claim limit must be between 1 and 100

# squid/bot/notifications_view.py:150
notifications-delivery-heading = Where notifications arrive

# squid/bot/notifications_view.py:147
notifications-delivery-help = Choose your delivery channels. Changes save immediately.

# squid/bot/notification_text.py:22
notifications-denied-summary = { $build } was rejected.

# squid/bot/notifications_view.py:190
notifications-dm-delivery-suspended = Discord rejected a DM, so DMs are suspended until you re-enable them.

# squid/core/notifications/domain.py:481
notifications-domain-invalid-tag-predicate = invalid tag predicate

# squid/core/notifications/domain.py:405, squid/core/notifications/domain.py:408, squid/core/notifications/domain.py:642
notifications-domain-unsupported = unsupported { $name }: { $value }

# squid/bot/notification_text.py:33
notifications-draft-shared = You were invited to edit a build draft.

# squid/bot/notification_text.py:30
notifications-draft-shared-titled = You were invited to edit the build draft **{ $title }**.

# squid/core/notifications/domain.py:338
notifications-exact-predicate-value-required = exact predicates require a value

# squid/core/notifications/domain.py:591
notifications-filter-build-kind =
    { $kind ->
        [door] Doors
        [entrance] Entrances
        [extender] Extenders
       *[utility] Utilities
    }

# squid/core/notifications/domain.py:602
notifications-filter-criterion =
    { $criterion ->
        [first] First
        [fastest] Fastest
        [smallest] Smallest
        [fastest_smallest] Fastest smallest
        [frontier] Speed-size frontier
       *[smallest_fastest] Smallest fastest
    }

# squid/core/notifications/domain.py:360
notifications-filter-tag-value = { $name }: { $value }

# squid/core/notifications/domain.py:359
notifications-filter-tagged = Tagged { $name }

# squid/core/notifications/domain.py:357
notifications-filter-unknown-tag = Tag #{ $tag_id }

# squid/core/notifications/domain.py:617
notifications-filter-version-scope =
    { $scope ->
        [all_time] All time
       *[up_to_date] Up to date
    }

# squid/bot/notifications_view.py:381
notifications-follow-filter-confirmation = Following records matching that filter.

# squid/bot/notifications_view.py:268
notifications-following-empty = Nothing followed yet. Add your first follow below.

# squid/bot/notifications_view.py:269
notifications-following-heading = Your follows

# squid/bot/notifications_view.py:263
notifications-following-help = Follow creators or records to hear about new builds and records.

# squid/bot/notification_text.py:70
notifications-frontier-attributed = Holder credit updated · { $performance }

# squid/bot/notification_text.py:76
notifications-frontier-displaced = Displaced { $displaced }

# squid/bot/notification_text.py:66
notifications-frontier-improved = New frontier point · { $performance }

# squid/bot/notification_text.py:51
notifications-frontier-performance = { $volume } blocks · { $ticks } gt

# squid/bot/notification_text.py:68
notifications-frontier-restored = Now on the frontier · { $performance }

# squid/bot/notification_text.py:38
notifications-frontier-summary = Record results changed for { $build }.

# squid/bot/notification_text.py:50
notifications-frontier-unknown-timing = { $volume } blocks · Timing unknown

# squid/bot/notification_text.py:48
notifications-frontier-unknown-volume = Volume unknown · { $ticks } gt

# squid/bot/notifications_view.py:500
notifications-inbox-empty = Your inbox is empty

# squid/bot/notifications_view.py:498
notifications-inbox-empty-help = Follow creators or records in Following to get updates.

# squid/bot/notifications_view.py:528
notifications-inbox-heading = Recent notifications

# squid/bot/notifications_view.py:524
notifications-inbox-help = Select a notification to see details and open its build, or select several to change their read state.

# squid/core/notifications/domain.py:483
notifications-invalid-exact-tag-value = invalid exact tag value

# squid/core/notifications/domain.py:628, squid/core/notifications/domain.py:633
notifications-list-nonempty-strings = { $name } must be a list of non-empty strings

# squid/bot/notifications_cog.py:148
notifications-manage-hint = View your inbox and manage updates with `/notifications`.

# squid/bot/notification_text.py:24
notifications-match = { $build } matches a saved search.

# squid/bot/notification_text.py:78
notifications-more-points = …and { $extra } more frontier points.

# squid/bot/notifications_view.py:613
notifications-open-build = Open build

# squid/bot/notifications_view.py:607
notifications-open-draft-button = Open draft

# squid/bot/notifications_cog.py:141
notifications-open-in-discord = Open it in Discord with `/build browse id:{ $build_id }`.

# squid/bot/notifications_view.py:444
notifications-opening = Door opening

# squid/bot/notifications_view.py:445
notifications-opening-examples = Try 3x3, 3-5x3 or square.

# squid/core/notifications/application.py:270
notifications-page-size = page_size must be between 1 and 100

# squid/core/notifications/domain.py:505
notifications-persisted-record-filter = persisted record filter violates the notification contract

# squid/core/notifications/domain.py:488
notifications-persisted-tag-predicate = persisted tag predicate violates the notification contract

# squid/core/notifications/domain.py:333
notifications-presence-predicates-include = presence predicates cannot include a value

# squid/bot/notification_text.py:61
notifications-record-detail = • { $title }

# squid/core/notifications/domain.py:414
notifications-record-filter-door-sizes = door sizes can only be combined with doors

# squid/core/notifications/domain.py:393
notifications-record-filter-predicate-limit = a record filter must contain at least one predicate

# squid/bot/notifications_view.py:367
notifications-record-filter-required = Choose at least one record filter.

# squid/core/notifications/domain.py:418
notifications-record-filter-single-predicate = record filters may contain only one predicate per tag

# squid/bot/notification_text.py:39
notifications-record-holder = { $build } is now a record holder.

# squid/core/notifications/application.py:193
notifications-retention-days-positive = retention_days must be positive

# squid/bot/notification_text.py:41
notifications-retired-titles = No eligible builds remain for the following titles.

# squid/bot/notification_text.py:35
notifications-review-summary = { $build } is awaiting staff review.

# squid/bot/notifications_view.py:55
notifications-saved-search = Saved search

# squid/bot/notifications_view.py:100
notifications-summary = { $unread } unread · { $following } follows

# squid/bot/notifications_view.py:80
notifications-tab-delivery = Delivery

# squid/bot/notifications_view.py:78
notifications-tab-inbox = Inbox

# squid/core/notifications/domain.py:323
notifications-tag-id-positive = tag_id must be positive

# squid/core/notifications/domain.py:328
notifications-tag-predicate-operator = tag predicate operator must be 'present' or 'exact'

# squid/core/notifications/domain.py:475
notifications-tag-predicates-objects = tag predicates must be objects

# squid/core/notifications/domain.py:470
notifications-tags-list = tags must be a list

# squid/bot/diagnostics/permissions.py:88
permission-add-reactions = Add Reactions

# squid/bot/diagnostics/permissions.py:91
permission-channel-missing = Channel { $channel_id }: missing { $missing }.

# squid/bot/diagnostics/permissions.py:95
permission-channel-ready = Channel { $channel_id }: required posting permissions are present.

# squid/bot/diagnostics/permissions.py:74
permission-channel-unavailable = Access could not be checked. Confirm that the channel still exists and the bot can access it.

# squid/bot/diagnostics/permissions.py:67
permission-channel-unset = No channel configured.

# squid/bot/diagnostics/permissions.py:62
permission-diagnostics-heading = Discord permissions

# squid/bot/diagnostics/permissions.py:119
permission-diagnostics-snapshot = Open Diagnostics again after changing roles or channel overrides. Source-channel access and individual member hierarchy may impose additional restrictions.

# squid/bot/diagnostics/permissions.py:82
permission-embed-links = Embed Links

# squid/bot/diagnostics/permissions.py:39
permission-posting-channel = { $key } posting

# squid/bot/diagnostics/permissions.py:81
permission-read-history = Read Message History

# squid/bot/diagnostics/permissions.py:99
permission-redstoner-role = Redstoner role assignment

# squid/bot/utils/permissions.py:93
permission-revoked = You are no longer allowed to do this.

# squid/bot/diagnostics/permissions.py:108
permission-role-hierarchy = Move the bot's highest role above the configured Redstoner role.

# squid/bot/diagnostics/permissions.py:104
permission-role-manage = Missing Manage Roles.

# squid/bot/diagnostics/permissions.py:106
permission-role-managed = Discord manages this role; the bot cannot assign it.

# squid/bot/diagnostics/permissions.py:110
permission-role-ready = The bot can assign the configured role to members below its highest role.

# squid/bot/diagnostics/permissions.py:102
permission-role-unavailable = The configured role or bot membership is unavailable.

# squid/bot/diagnostics/permissions.py:83
permission-send-messages = Send Messages (or Send Messages in Threads)

# squid/bot/diagnostics/permissions.py:48
permission-starboard = Starboard: { $name }

# squid/bot/diagnostics/permissions.py:93
permission-thread-closed = Channel { $channel_id }: the thread is archived or locked.

# squid/bot/diagnostics/permissions.py:80
permission-view-channel = View Channel

# squid/core/permissions/errors.py:37
permissions-action-requirement = This action requires { $node }, but { $detail }.

# squid/core/permissions/domain/catalogue.py:280
permissions-add-alias-restriction = Add an alias for a restriction.

# squid/core/permissions/domain/catalogue.py:310
permissions-approve-creator-alias = Approve a creator alias claim.

# squid/core/permissions/domain/catalogue.py:179
permissions-approve-pending-build = Approve pending build submissions.

# squid/core/permissions/domain/catalogue.py:261
permissions-approve-tag-proposal = Approve a tag proposal.

# squid/core/permissions/domain/catalogue.py:481
permissions-archive-channel-messages = Archive a channel's messages.

# squid/core/permissions/domain/catalogue.py:273
permissions-archive-tag = Archive a tag.

# squid/core/permissions/domain/catalogue.py:545
permissions-browse-permission = Browse the permission catalogue and your own permissions.

# squid/core/permissions/application/administration.py:94
permissions-built-role = Built-in role

# squid/core/permissions/domain/catalogue.py:429
permissions-change-server-bot = Change this server's bot settings.

# squid/core/permissions/domain/catalogue.py:434
permissions-change-server-voting = Change this server's voting emojis and role weights.

# squid/core/permissions/domain/catalogue.py:451
permissions-change-starboard-configuration = Change a starboard's configuration.

# squid/core/permissions/domain/catalogue.py:475
permissions-change-starboard-per = Change a starboard's per-role vote weights.

# squid/core/permissions/domain/catalogue.py:470
permissions-change-which-emojis = Change which emojis count towards a starboard.

# squid/core/permissions/domain/catalogue.py:410
permissions-change-wide-settings = Change application-wide runtime settings.

# squid/core/permissions/domain/catalogue.py:358
permissions-clear-user-public = Clear another user's public profile.

# squid/core/permissions/domain/catalogue.py:524
permissions-close-network-poll = Close or review a network poll you did not create.

# squid/core/permissions/domain/catalogue.py:519
permissions-close-server-poll = Close or review a server poll you did not create.

# squid/core/permissions/domain/catalogue.py:292
permissions-correct-minecraft-version = Correct a registered Minecraft version.

# squid/core/permissions/domain/catalogue.py:370
permissions-create-edit-global = Create and edit global permission roles.

# squid/core/permissions/domain/catalogue.py:569
permissions-create-edit-server = Create and edit this server's permission roles.

# squid/core/permissions/domain/catalogue.py:504
permissions-create-poll = Create a poll.

# squid/core/permissions/domain/catalogue.py:509
permissions-create-poll-carded = Create a poll carded in every server's vote channel.

# squid/core/permissions/domain/catalogue.py:446
permissions-create-starboard = Create a starboard.

# squid/core/permissions/errors.py:81
permissions-credential-scope = This action requires { $node }, but your credential does not include that permission.

# squid/core/permissions/domain/catalogue.py:382
permissions-delete-every-stored = Delete every stored error report.

# squid/core/permissions/domain/catalogue.py:298
permissions-delete-minecraft-version = Delete an unused Minecraft version.

# squid/core/permissions/domain/catalogue.py:456
permissions-delete-starboard-recorded = Delete a starboard and its recorded stars.

# squid/core/permissions/errors.py:15
permissions-deny-reason = an explicit deny rule blocks that permission

# squid/core/permissions/errors.py:101
permissions-discord-membership-information = Discord membership information is temporarily unavailable.

# squid/core/permissions/domain/catalogue.py:202
permissions-download-convert-schematics = Download or convert non-public schematics you did not upload.

# squid/core/permissions/domain/catalogue.py:352
permissions-edit-profile-visibility = Edit your own profile, visibility, linked identities, and merges.

# squid/core/permissions/domain/catalogue.py:168
permissions-edit-unsubmitted-builds = Edit builds you did not submit.

# squid/core/permissions/application/epoch.py:61
permissions-epoch-watcher-built = This watcher was built without a wake listener.

# squid/core/permissions/errors.py:13
permissions-forbid-reason = an explicit forbid rule blocks that permission

# squid/core/permissions/errors.py:16
permissions-grant-reason = your current permissions do not grant it

# squid/core/permissions/domain/catalogue.py:365
permissions-grant-revoke-permissions = Grant or revoke permissions anywhere, including global ones.

# squid/core/permissions/domain/catalogue.py:564
permissions-grant-revoke-server = Grant or revoke this server's permissions.

# squid/core/permissions/domain/catalogue.py:346
permissions-impersonate-account = Act as another account during a debugging session.

# squid/core/permissions/domain/catalogue.py:552
permissions-inspect-explain-user = Inspect and explain another user's permissions.

# squid/core/permissions/domain/catalogue.py:207
permissions-inspect-nonpublic-schematics = Inspect and render schematics that are not publicly downloadable, without receiving the file.

# squid/core/permissions/domain/catalogue.py:223
permissions-inspect-record-gaps = Inspect record gaps, lookups and title issues.

# squid/core/permissions/domain/models.py:98
permissions-invalid-permission-pattern = Invalid permission pattern

# squid/core/permissions/domain/catalogue.py:304
permissions-list-pending-creator = List pending creator alias claims.

# squid/core/permissions/domain/catalogue.py:255
permissions-list-pending-tag = List pending tag proposals.

# squid/core/permissions/domain/catalogue.py:216
permissions-measure-schematic-timing = Measure a schematic's timing.

# squid/core/permissions/domain/models.py:97
permissions-not-valid-permission = That is not a valid permission pattern.

# squid/core/permissions/application/administration.py:82
permissions-outside-authority = Outside your authority

# squid/core/permissions/domain/catalogue.py:487
permissions-post-manage-redstoner = Post and manage the Redstoner self-assign panel.

# squid/core/permissions/domain/catalogue.py:334
permissions-re-read-linked = Re-read your linked Minecraft name after a rename.

# squid/core/permissions/domain/catalogue.py:340
permissions-re-read-user = Re-read another user's linked Minecraft name.

# squid/core/permissions/domain/catalogue.py:327
permissions-read-account-notifications = Read your own account and notifications.

# squid/core/permissions/domain/catalogue.py:558
permissions-read-permission-audit = Read the permission audit log.

# squid/core/permissions/domain/catalogue.py:376
permissions-read-stored-error = Read a stored error report by the reference its user was shown.

# squid/core/permissions/domain/catalogue.py:229
permissions-rebuild-record-table = Rebuild the record table from scratch.

# squid/core/permissions/domain/catalogue.py:173
permissions-reclassify-build = Change a saved build's kind.

# squid/core/permissions/domain/catalogue.py:197
permissions-recompute-build-derived = Recompute a build's derived attributes.

# squid/core/permissions/domain/catalogue.py:529
permissions-recount-network-poll = Inspect and retry an incomplete final count of a network poll.

# squid/core/permissions/domain/catalogue.py:465
permissions-recount-starboard-reactions = Recount a starboard's reactions.

# squid/core/permissions/domain/catalogue.py:287
permissions-register-minecraft-version = Register a new Minecraft version.

# squid/core/permissions/domain/catalogue.py:316
permissions-reject-creator-alias = Reject a creator alias claim.

# squid/core/permissions/domain/catalogue.py:185
permissions-reject-pending-build = Reject pending build submissions.

# squid/core/permissions/domain/catalogue.py:267
permissions-reject-tag-proposal = Reject a tag proposal.

# squid/core/permissions/domain/catalogue.py:322
permissions-relay-account-verification = Relay account verification on another user's behalf.

# squid/core/permissions/domain/catalogue.py:242
permissions-report-list = Read reports against builds.

# squid/core/permissions/domain/catalogue.py:248
permissions-report-resolve = Resolve reports against builds.

# squid/core/permissions/domain/catalogue.py:236
permissions-report-submit = Report a published build.

# squid/core/permissions/errors.py:43
permissions-require-all = This action requires all of these permissions:

# squid/core/permissions/errors.py:41
permissions-require-any = This action requires at least one of these permissions:

# squid/core/permissions/domain/catalogue.py:492
permissions-resynchronise-redstoner-role = Resynchronise Redstoner role membership.

# squid/core/permissions/domain/catalogue.py:514
permissions-review-poll-recount = Inspect and retry an incomplete final poll count.

# squid/core/permissions/application/administration.py:88
permissions-role-not-yours = Role is not yours to manage

# squid/core/permissions/domain/catalogue.py:397
permissions-run-raw-database = Run raw database and error-handling diagnostics against the live bot.

# squid/core/permissions/errors.py:11
permissions-scope-reason = your credential excludes that permission

# squid/core/permissions/domain/catalogue.py:162
permissions-submit-build-review = Submit a build for review.

# squid/core/permissions/domain/catalogue.py:392
permissions-synchronise-command-tree = Synchronise the application command tree with Discord.

# squid/core/permissions/domain/catalogue.py:155
permissions-view-published-builds = View published builds.

# squid/core/permissions/domain/catalogue.py:423
permissions-view-server-bot = View this server's bot settings.

# squid/core/permissions/domain/catalogue.py:440
permissions-view-server-starboards = View this server's starboards.

# squid/core/permissions/domain/catalogue.py:191
permissions-view-unreviewed-builds = View builds that have not been reviewed yet.

# squid/core/permissions/domain/catalogue.py:404
permissions-view-wide-settings = View application-wide runtime settings.

# squid/core/permissions/domain/catalogue.py:534
permissions-vote-build-log = Vote in build log deletion votes.

# squid/core/permissions/domain/catalogue.py:498
permissions-vote-polls = Vote in polls.

# squid/core/permissions/domain/catalogue.py:539
permissions-votes-counted-staff = Have your votes counted at the staff weight.

# squid/bot/settings/personal.py:42
personal-display = Display

# squid/bot/settings/personal.py:108
personal-language = Language for private replies

# squid/bot/settings/personal.py:51, squid/bot/settings/screen.py:171
personal-settings = Personal settings

# squid/bot/settings/personal.py:106
personal-title-custom = Custom selection

# squid/bot/settings/personal.py:100
personal-title-default = Use catalogue default

# squid/bot/settings/personal.py:101
personal-title-full = Show all restrictions

# squid/bot/settings/personal.py:119
personal-title-omitted = By default, titles omit { $names }. This choice applies to private searches.

# squid/bot/settings/personal.py:123
personal-title-ordinary = The catalogue currently shows all restrictions. This choice applies to private searches.

# squid/bot/settings/personal.py:117
personal-titles = Catalogue titles

# squid/bot/voting/cog.py:169
poll-account-changed = Your account changed. Open the poll again.

# squid/bot/voting/poll_wizard.py:400
poll-choice-row-emoji = Emoji (optional)

# squid/bot/voting/poll_wizard.py:398
poll-choice-row-label = Label

# squid/bot/voting/poll_wizard.py:396
poll-choice-row-title = Poll choice

# squid/bot/voting/poll_wizard.py:478
poll-choice-rows-cancel = Cancel

# squid/bot/voting/poll_wizard.py:489
poll-choice-rows-edit = Edit choice rows

# squid/bot/voting/poll_wizard.py:473
poll-choice-rows-save = Use choices

# squid/bot/voting/poll_wizard.py:394
poll-choice-rows-title = Poll choices

# squid/bot/voting/poll_wizard.py:248
poll-choices-empty = Choices cannot be empty.

# squid/bot/voting/poll_wizard.py:245
poll-choices-format = Separate choices with commas or line breaks; quote choices containing commas.

# squid/bot/voting/poll_wizard.py:225
poll-choices-length = Keep the choices within 1000 characters.

# squid/bot/voting/cog.py:117
poll-command-choices = 2-10 choices, separated by commas or \n; default: Yes, No.

# squid/bot/voting/cog.py:116
poll-command-choices-name = choices

# squid/bot/voting/cog.py:121
poll-command-duration = How long to vote: 2h15m, 2 days, etc. Default: 24h.

# squid/bot/voting/cog.py:120
poll-command-duration-name = duration

# squid/bot/voting/cog.py:202
poll-command-network-denied = You do not have permission to publish to every server.

# squid/bot/voting/cog.py:135
poll-command-preview = Review and edit before publishing. Default: publish immediately.

# squid/bot/voting/cog.py:134
poll-command-preview-name = preview

# squid/bot/voting/cog.py:113
poll-command-question = Poll question; omit to open the editor.

# squid/bot/voting/cog.py:112
poll-command-question-name = question

# squid/bot/voting/cog.py:130
poll-command-scope = This server, or every server if you have permission.

# squid/bot/voting/cog.py:129
poll-command-scope-name = scope

# squid/bot/voting/cog.py:125
poll-command-visibility = Who can see votes and when results are shown.

# squid/bot/voting/cog.py:124
poll-command-visibility-name = visibility

# squid/bot/voting/cog.py:212, squid/bot/voting/poll_wizard.py:462
poll-created-in-channel = Poll created in { $published_url }

# squid/bot/voting/controls.py:176
poll-final-count-pending = The final count is pending.

# squid/bot/voting/poll_wizard.py:450
poll-history-edit = Edit poll

# squid/bot/voting/poll_wizard.py:436
poll-publish-final = One vote per person; voting again changes your choice. Publishing is final and cannot be undone here.

# squid/bot/voting/poll_wizard.py:222
poll-question-length = Enter a question between 1 and 300 characters.

# squid/bot/voting/cog.py:234
poll-review-action-finalize = Finalize

# squid/bot/voting/cog.py:230
poll-review-action-help = Review decision to inspect or confirm.

# squid/bot/voting/cog.py:232
poll-review-action-inspect = Inspect

# squid/bot/voting/cog.py:229
poll-review-action-name = action

# squid/bot/voting/cog.py:235
poll-review-action-reopen = Reopen

# squid/bot/voting/cog.py:233
poll-review-action-retry = Retry

# squid/bot/voting/cog.py:236
poll-review-action-void = Void

# squid/bot/voting/cog.py:331
poll-review-changed = The poll changed. Inspect it again before confirming.

# squid/bot/voting/cog.py:249
poll-review-duration-help = Voting time to add when reopening the poll.

# squid/bot/voting/cog.py:248
poll-review-duration-name = duration

# squid/bot/voting/cog.py:302
poll-review-no-ballots = no ballots

# squid/bot/voting/cog.py:280, squid/bot/voting/cog.py:296, squid/bot/voting/cog.py:301
poll-review-none = none

# squid/bot/voting/cog.py:294
poll-review-not-pending = This poll is not awaiting review.

# squid/bot/voting/cog.py:290
poll-review-owning-server-required = Poll management permission in the owning server is required.

# squid/bot/voting/cog.py:281
poll-review-pending = Polls awaiting review: { $ids }

# squid/bot/voting/cog.py:277
poll-review-permission-required = Poll review permission in this server is required.

# squid/bot/voting/cog.py:226
poll-review-poll-id-help = Poll to review. Omit to list paused polls.

# squid/bot/voting/cog.py:225
poll-review-poll-id-name = poll_id

# squid/bot/voting/cog.py:245
poll-review-reason-help = Reason for finalizing, reopening, or voiding the poll.

# squid/bot/voting/cog.py:244
poll-review-reason-name = reason

# squid/bot/voting/cog.py:241
poll-review-revision-help = Count revision shown by the inspection.

# squid/bot/voting/cog.py:240
poll-review-revision-name = revision

# squid/bot/voting/cog.py:264
poll-review-server-required = Use this command in the poll's server.

# squid/bot/voting/cog.py:335
poll-review-status =
    { $status ->
        [open] Poll { $poll_id } is open.
        [counting] Counting votes for poll { $poll_id }.
        [review] Poll { $poll_id } is awaiting review.
        [void] Poll { $poll_id } was voided.
       *[closed] Poll { $poll_id } is closed.
    }

# squid/bot/voting/cog.py:308
poll-review-summary =
    Poll { $poll_id } · { $question }
    Collected weighted totals: { $tallies }
    Readable cards: { $readable }
    Unreadable card IDs: { $missing }. Changes visible only on those cards may be absent.
    Confirm with revision { $count_revision }. Retry reads current reactions. Finalize seals these ballots. Reopen announces a new deadline (supply duration). Void discards the result. Supply a reason for finalize, reopen or void.

# squid/bot/voting/poll_wizard.py:52
poll-setup-ballot-attribution-notice = Reactions stay on the message, so every ballot is attributable.

# squid/bot/voting/poll_wizard.py:163
poll-setup-custom-emoji-unavailable = The custom emoji { $emoji } is not accessible to this bot.

# squid/bot/voting/poll_wizard.py:183
poll-setup-distribution-all-servers = Card the poll in every server's vote channel.

# squid/bot/voting/poll_wizard.py:178
poll-setup-distribution-channel-only = Card the poll in this channel only.

# squid/bot/voting/poll_wizard.py:74
poll-setup-duration-format-help = Use a duration like `30m`, `2h15m`, or `2 days 3 hours`.

# squid/bot/voting/poll_wizard.py:228, squid/bot/voting/poll_wizard.py:78
poll-setup-duration-out-of-range = Poll duration must be between 1 minute and 30 days.

# squid/bot/voting/poll_wizard.py:151
poll-setup-emoji-palette-too-small = The configured generic emoji palette does not have enough entries for these options.

# squid/bot/voting/poll_wizard.py:143
poll-setup-option-count-invalid = Enter between 2 and 10 option lines.

# squid/bot/voting/poll_wizard.py:159
poll-setup-option-emoji-required = Each option needs a non-empty emoji and label.

# squid/bot/voting/poll_wizard.py:170
poll-setup-option-emojis-unique = Poll option emojis must be unique.

# squid/bot/voting/poll_wizard.py:267
poll-setup-option-format-help = Red, Blue or 🔴 | Red, 🔵 | Blue

# squid/bot/voting/poll_wizard.py:57
poll-setup-results-hidden-until-close = No totals at all until the poll closes.

# squid/bot/voting/poll_wizard.py:47
poll-setup-vote-privacy-notice = Running totals are public; who voted for what is not.

# squid/bot/accounts/portfolio.py:199
portfolio-best = Personal bests

# squid/bot/accounts/portfolio.py:233
portfolio-build = Open a build

# squid/bot/accounts/portfolio.py:243
portfolio-collaborator = Open a collaborator

# squid/bot/accounts/portfolio.py:197
portfolio-credit-bests = Best under this name

# squid/bot/accounts/creator_page.py:147, squid/bot/accounts/portfolio.py:155
portfolio-credit-title = Credited as { $credit }

# squid/bot/accounts/portfolio.py:202
portfolio-current = Current records

# squid/bot/accounts/portfolio.py:203
portfolio-former = Former records

# squid/bot/accounts/portfolio.py:246
portfolio-history = Open record history

# squid/bot/accounts/portfolio.py:204
portfolio-people = Collaborators

# squid/bot/accounts/portfolio.py:253
portfolio-until = Until { $end }

# squid/core/posts/errors.py:10
posts-tracked-message-not-found = Tracked message not found.

# squid/bot/submission/cog.py:199
random-empty = No approved builds match that search.

# squid/core/reactions/domain/models.py:36
reactions-role-multiplier-finite = Role multiplier must be finite and greater than zero.

# squid/core/reactions/application/policies.py:33
reactions-staff-multiplier-finite = Staff multiplier must be finite and greater than zero.

# squid/bot/submission/ui/recalculation.py:48
recalculation-applied = Applied to build #{ $build_id }, revision { $revision }.

# squid/bot/submission/ui/recalculation.py:85
recalculation-approve = Approve changes

# squid/bot/submission/ui/recalculation.py:66
recalculation-choose-target = Choose a target build to review the changes.

# squid/bot/submission/ui/recalculation.py:55
recalculation-heading = Review recalculation

# squid/bot/submission/ui/recalculation.py:79
recalculation-no-target = No existing build is linked to this message.

# squid/bot/submission/ui/recalculation.py:86
recalculation-renew = Renew review

# squid/bot/submission/ui/recalculation.py:119
recalculation-renewed = Review the refreshed diff before approving.

# squid/bot/submission/ui/recalculation.py:82
recalculation-reviewed = Build #{ $build_id }, reviewed revision { $revision }.

# squid/bot/submission/ui/recalculation.py:71
recalculation-target = Build #{ $target }

# squid/bot/catalogue/record_browser.py:94
record-browse-changed = Changed { $changed_at }

# squid/bot/catalogue/record_browser.py:132
record-browse-empty = No published records are available.

# squid/bot/catalogue/record_display.py:53, squid/bot/catalogue/record_display.py:94
record-browse-no-holders = No build holds this record yet.

# squid/bot/catalogue/build_records.py:121, squid/bot/catalogue/build_records.py:262, squid/bot/catalogue/build_records.py:322, squid/bot/catalogue/discovery.py:37, squid/bot/catalogue/record_display.py:83
record-browse-open-holder = Open build #{ $build_id }

# squid/bot/catalogue/build_records.py:78, squid/bot/catalogue/record_browser.py:96
record-browse-pending = Newer inputs are waiting to be checked.

# squid/bot/catalogue/record_browser.py:131, squid/bot/catalogue/search/results.py:433
record-browse-title = Records

# squid/bot/catalogue/browse.py:905
record-browser-all = All criteria

# squid/bot/catalogue/build_records.py:33
record-history-action = Record history

# squid/bot/catalogue/build_records.py:84
record-history-current = Current holders

# squid/bot/catalogue/build_records.py:80
record-history-empty = No holder history is available.

# squid/bot/catalogue/build_records.py:105
record-history-hidden = No public build is available for this period.

# squid/bot/catalogue/build_records.py:138
record-history-newer = Newer

# squid/bot/catalogue/build_records.py:144
record-history-older = Older

# squid/bot/accounts/portfolio.py:256, squid/bot/catalogue/build_records.py:92
record-history-since = Since { $start }

# squid/bot/catalogue/build_records.py:62
record-history-unavailable = This record is unavailable.

# squid/bot/catalogue/browse.py:382, squid/bot/submission/ui/build_edit.py:440, squid/bot/submission/ui/drafts.py:915, squid/bot/voting/controls.py:73
record-impact-action = Record impact

# squid/bot/submission/ui/impact.py:40
record-impact-failed = Could not compare records. Reopen to retry.

# squid/bot/submission/ui/impact.py:35
record-impact-heading = If approved

# squid/bot/submission/ui/impact.py:42
record-impact-loading = Comparing records…

# squid/bot/submission/ui/impact.py:57
record-impact-unavailable = This build is no longer pending.

# squid/bot/catalogue/record_display.py:42
record-more-holders = { $remaining } more holders

# squid/bot/catalogue/build_records.py:267
record-result-back = Back

# squid/bot/catalogue/build_records.py:163
record-result-behind = Behind

# squid/bot/catalogue/build_records.py:226
record-result-choose-another = Choose a different build.

# squid/bot/catalogue/build_records.py:307
record-result-coholders = { $candidate } / Current holders

# squid/bot/catalogue/build_records.py:327
record-result-compare = Compare builds

# squid/bot/catalogue/build_records.py:341
record-result-compare-holder = Compare with #{ $build_id }

# squid/bot/catalogue/build_records.py:155
record-result-compare-other = Compare by ID

# squid/bot/catalogue/build_records.py:215
record-result-enters = Enters

# squid/bot/catalogue/build_records.py:314
record-result-holder = Holder { $name }

# squid/bot/catalogue/build_records.py:353
record-result-holder-choice = Choose a holder

# squid/bot/catalogue/build_records.py:160
record-result-holds = Holds

# squid/bot/catalogue/build_records.py:162
record-result-later = Tied, completed later

# squid/bot/catalogue/build_records.py:212
record-result-left = Leaves category

# squid/bot/catalogue/build_records.py:275, squid/bot/catalogue/build_records.py:296
record-result-missing = Missing { $fields }

# squid/bot/catalogue/build_records.py:278
record-result-none = No matching record category.

# squid/bot/catalogue/build_records.py:303
record-result-proposed = Proposed

# squid/bot/catalogue/build_records.py:161
record-result-shares = Shares

# squid/bot/catalogue/build_records.py:434
record-result-size = Size

# squid/bot/catalogue/build_records.py:164
record-result-undecided = Undecided

# squid/bot/catalogue/record_display.py:110
record-rule-fastest = Fastest worst-case timing; earliest completion breaks a tie.

# squid/bot/catalogue/record_display.py:112
record-rule-fastest-smallest = Lowest volume, then fastest timing, then earliest completion.

# squid/bot/catalogue/record_display.py:106
record-rule-first = Earliest known completion date.

# squid/bot/catalogue/record_display.py:102
record-rule-frontier = The frontier shows the best speed-size trade-offs, including the smallest and fastest endpoints when their other measurement is unknown.

# squid/bot/catalogue/record_display.py:108
record-rule-smallest = Lowest volume; earliest completion breaks a tie.

# squid/bot/catalogue/record_display.py:114
record-rule-smallest-fastest = Fastest timing, then lowest volume, then earliest completion.

# squid/bot/submission/cog.py:269
record-search-query-help = Name, keywords, or filters, e.g. kind:door criterion:smallest.

# squid/bot/catalogue/records.py:290, squid/bot/catalogue/records.py:360
records-apply-restrictions = Apply to existing category

# squid/core/records/application/computation/planning.py:435
records-candidate-no-typed = Candidate { $build_id } has no typed category facts.

# squid/core/records/errors.py:24
records-category-not-found-title = Record category not found

# squid/bot/catalogue/records.py:278
records-category-purpose = Choose restrictions, then apply them to an existing category or enter a new door size.

# squid/bot/catalogue/records.py:370, squid/bot/catalogue/records.py:412
records-category-saved = Category saved. Records will update shortly.

# squid/bot/catalogue/records.py:260, squid/bot/catalogue/records.py:351
records-choose-definition = Recompute a category

# squid/bot/catalogue/records.py:284, squid/bot/catalogue/records.py:332
records-choose-restriction = Add restriction

# squid/bot/catalogue/records.py:362
records-confirm-restrictions = Apply restrictions

# squid/bot/catalogue/records.py:441
records-diagnostic-record-id = Record #{ $record_id }

# squid/bot/catalogue/records.py:66
records-diagnostics-failed = Could not load these diagnostics.

# squid/bot/catalogue/records.py:58
records-diagnostics-loading = Loading record diagnostics.

# squid/bot/catalogue/records.py:68
records-diagnostics-retry = Retry

# squid/bot/catalogue/records.py:388
records-door-pattern-ids = Enter door pattern IDs as whole numbers.

# squid/bot/catalogue/records.py:193, squid/core/records/errors.py:10
records-errors-record-not-found = Record not found.

# squid/bot/catalogue/records.py:295
records-exact-category = Look up exact category

# squid/bot/catalogue/records.py:276
records-exact-heading = Category without a record

# squid/bot/catalogue/records.py:405
records-extender-patterns = Enter either pattern IDs or extender type names.

# squid/core/records/domain/models.py:196
records-fixed-volume-positive = Fixed volume must be positive.

# squid/bot/catalogue/records.py:464
records-form-door = Door

# squid/bot/catalogue/records.py:470
records-form-downward = Downward extender

# squid/bot/catalogue/records.py:467
records-form-entrance = Entrance

# squid/bot/catalogue/records.py:471
records-form-horizontal = Horizontal extender

# squid/bot/catalogue/records.py:466
records-form-skydoor = Skydoor

# squid/bot/catalogue/records.py:465
records-form-trapdoor = Trapdoor

# squid/bot/catalogue/records.py:469
records-form-upward = Upward extender

# squid/bot/catalogue/records.py:468
records-form-utility = Utility

# squid/bot/catalogue/records.py:162
records-gap-needs = Needs { $needs } on these builds:

# squid/bot/catalogue/records.py:166
records-gap-open-build = Open build #{ $build_id }

# squid/bot/catalogue/records.py:427
records-gap-summary = { $title } · needs { $needs }

# squid/bot/catalogue/records.py:205
records-gaps-purpose = Missing values could change who holds these records. Add them to the builds, then recompute.

# squid/bot/catalogue/records.py:402
records-invalid-length = Enter the positive extension length in blocks.

# squid/bot/catalogue/records.py:393
records-invalid-opening = Enter a positive opening such as 3x3 or 3x3x2.

# squid/bot/catalogue/records.py:460
records-kind-orientation = Build kind and orientation

# squid/bot/catalogue/records.py:252
records-maintenance-purpose = Recalculate records after fixing builds or record rules. Current-version records follow the latest catalogued release for each edition.

# squid/bot/catalogue/records.py:231
records-maintenance-tools = Recompute

# squid/core/records/application/metrics.py:49
records-metric-blocks = { NUMBER($value) } blocks

# squid/core/records/application/metrics.py:47
records-metric-date = { DATETIME($moment, dateStyle: "medium") }

# squid/bot/catalogue/records.py:379
records-need-pattern = Enter the pattern IDs for this category.

# squid/core/records/errors.py:23
records-no-confirmed-build = No approved build satisfies the requested record category.

# squid/bot/catalogue/records.py:128
records-no-evidence-gaps = Every active record has the evidence it needs.

# squid/bot/catalogue/records.py:249
records-no-maintenance-actions = No maintenance actions are available.

# squid/bot/catalogue/records.py:156
records-no-titles-need-review = Every active record title uses known terms.

# squid/bot/catalogue/records.py:476
records-opening-or-length = Opening size or extender length

# squid/core/door_ranges/application/points.py:76
records-opening-width-invalid = Opening width must be a positive 32-bit integer.

# squid/core/records/application/candidates.py:172
records-parameterized-record-restriction = Parameterized record restriction is missing a category value.

# squid/bot/catalogue/records.py:479
records-patterns = Pattern IDs or extender type names

# squid/bot/catalogue/records.py:145, squid/bot/catalogue/records.py:180, squid/bot/catalogue/records.py:353
records-recompute-category = Recompute category

# squid/bot/catalogue/records.py:26
records-recompute-queued = Queued the record for recomputation.

# squid/core/records/errors.py:11
records-record-not-found-title = Record not found

# squid/bot/catalogue/records.py:421
records-refresh-done = Recomputed records.

# squid/bot/catalogue/records.py:445
records-remove-restriction = Remove { $label }

# squid/core/records/domain/models.py:151
records-timing-variant-minimum-items = A timing variant must contain at least its primary timing method.

# squid/core/records/domain/models.py:240
records-title-holders-forbidden = Only a record with holders can have tied builds or gaps.

# squid/bot/catalogue/records.py:218
records-titles-purpose = These record titles contain unrecognized tags. Correct the build tags, then recompute the records.

# squid/bot/catalogue/records.py:383
records-utility-no-size = Leave size blank for utilities.

# squid/bot/recount_cog.py:137
recount-already-running = That message is already being recounted.

# squid/bot/recount_cog.py:146
recount-message-has-no-starboard = No starboard counts reactions on that message.

# squid/bot/recount_cog.py:172
recount-server-rate-limited = This server ran a recount recently. Try again in { $whole } seconds.

# squid/bot/recount_cog.py:125
recount-votes-already-current = Votes recounted; nothing had been missed.

# squid/bot/give_redstoner_cog.py:163
redstoner-control-bot-only = This is only available in the bot's home server.

# squid/bot/give_redstoner_cog.py:136
redstoner-deploy-forbidden = You are no longer allowed to deploy Redstoner controls.

# squid/bot/give_redstoner_cog.py:176
redstoner-panel-remove = I'm not a redstoner

# squid/bot/give_redstoner_cog.py:173
redstoner-panel-title = Redstoner role controls

# squid/bot/give_redstoner_cog.py:278
redstoner-role-earned = Hi { $member }, you received the { $role } role after reaching 15 upvotes in { $url }.

# squid/bot/give_redstoner_cog.py:266
redstoner-role-restored = { $member } — just kidding, here is your role back.

# squid/bot/give_redstoner_cog.py:261
redstoner-role-self-removed = { $owner }, { $member } has removed their own redstoner role.

# squid/bot/catalogue/report_inbox.py:233
report-inbox-anonymous-reporter = someone anonymous

# squid/bot/catalogue/report_inbox.py:112
report-inbox-back-case = Back to case

# squid/bot/catalogue/report_inbox.py:336
report-inbox-better-build =
    { $count ->
        [one] Another build should hold this, reported once
       *[other] Another build should hold this, reported { $count } times
    }

# squid/bot/catalogue/report_inbox.py:98
report-inbox-build = { $title }

# squid/bot/catalogue/report_inbox.py:183
report-inbox-change-category = Change build kind

# squid/bot/catalogue/report_inbox.py:190, squid/bot/catalogue/report_inbox.py:206
report-inbox-dismiss = Dismiss

# squid/bot/catalogue/report_inbox.py:272
report-inbox-dismissed = Dismissed.

# squid/bot/catalogue/report_inbox.py:92
report-inbox-empty = No reports are waiting.

# squid/bot/catalogue/report_inbox.py:189, squid/bot/catalogue/report_inbox.py:205
report-inbox-fixed = Mark fixed

# squid/bot/catalogue/report_inbox.py:268
report-inbox-fixed-done = Marked fixed and closed its reports.

# squid/bot/catalogue/report_inbox.py:87
report-inbox-heading = Reports

# squid/bot/catalogue/report_inbox.py:306
report-inbox-holder = Held by { $holder }

# squid/bot/catalogue/report_inbox.py:315
report-inbox-incorrect-data =
    { $count ->
        [one] Incorrect data, reported once
       *[other] Incorrect data, reported { $count } times
    }

# squid/bot/catalogue/report_inbox.py:329
report-inbox-invalid =
    { $count ->
        [one] Not a real build, reported once
       *[other] Not a real build, reported { $count } times
    }

# squid/bot/catalogue/report_inbox.py:248
report-inbox-line = No details — { $reporter }, { $when }

# squid/bot/catalogue/report_inbox.py:244
report-inbox-line-category = **{ $category }** — { $reporter }, { $when }

# squid/bot/catalogue/report_inbox.py:242
report-inbox-line-category-note = **{ $category }**: { $note } — { $reporter }, { $when }

# squid/bot/catalogue/report_inbox.py:246
report-inbox-line-note = { $note } — { $reporter }, { $when }

# squid/bot/catalogue/report_inbox.py:127
report-inbox-more = …and { $hidden } more.

# squid/bot/catalogue/report_inbox.py:151
report-inbox-next = Next

# squid/bot/catalogue/report_inbox.py:192
report-inbox-open-build = Open build

# squid/bot/catalogue/report_inbox.py:209
report-inbox-open-record = Open record

# squid/bot/catalogue/report_inbox.py:146
report-inbox-previous = Previous

# squid/bot/catalogue/report_inbox.py:132
report-inbox-read-reports = Read full reports

# squid/bot/catalogue/report_inbox.py:298
report-inbox-record = { $title }

# squid/bot/catalogue/report_inbox.py:300
report-inbox-record-subtitle = { $subtitle }

# squid/bot/catalogue/report_inbox.py:173
report-inbox-take-down = Take down

# squid/bot/catalogue/report_inbox.py:163
report-inbox-take-down-reason = Reason for its maintainers

# squid/bot/catalogue/report_inbox.py:159
report-inbox-take-down-title = Take this build down

# squid/bot/catalogue/report_inbox.py:288
report-inbox-taken-down = Taken down. Its maintainers were told, and its reports are closed.

# squid/bot/catalogue/report_inbox.py:237
report-inbox-unknown-reporter = a member without Discord

# squid/bot/catalogue/report_inbox.py:322
report-inbox-wrong-category =
    { $count ->
        [one] Wrong build kind, reported once
       *[other] Wrong build kind, reported { $count } times
    }

# squid/core/reports/application.py:145
reports-better-build-required = Say which build should hold this record.

# squid/core/reports/application.py:132
reports-category-required = Choose the correct build kind.

# squid/core/reports/application.py:273
reports-human-check-failed = Show that you're a person, or sign in to report.

# squid/core/reports/application.py:290
reports-note-length = Keep the note under 2000 characters.

# squid/core/reports/application.py:129
reports-note-required = Say what is wrong so it can be fixed.

# squid/bot/admin_cog.py:286
runtime-settings-account-required = Create your account with /account before changing runtime settings.

# squid/bot/admin_cog.py:247
runtime-settings-choose = Choose a setting to change.

# squid/bot/admin_cog.py:263
runtime-settings-current = Current value: { $baseline } (revision { $current_revision })

# squid/bot/admin_cog.py:302
runtime-settings-invalid = Invalid setting: { $exc }

# squid/bot/admin_cog.py:264
runtime-settings-no-baseline = [] · No baseline

# squid/bot/admin_cog.py:291
runtime-settings-revision-positive = Revision must be positive.

# squid/bot/admin_cog.py:306
runtime-settings-saved = Saved { $setting }: { $saved } (revision { $new_revision })

# squid/bot/admin_cog.py:272
runtime-settings-schema =
    { $setting }: { $current } (revision { $current_revision })
    JSON value schema (default is an example):
    { $schema_json }

# squid/bot/admin_cog.py:255
runtime-settings-unknown = Unknown runtime setting. Run runtime-settings to list available names.

# squid/bot/catalogue/schematics/presentation.py:77
schematic-block-count-disclaimer = -# Read by { $analyzer }. Block count is not the Door Rules cumulative volume.

# squid/bot/catalogue/schematics/presentation.py:45
schematic-build-measured-size =
    ### Schematic for build { $id }
    { "*" }*Measured size**: { $size } (bounding volume { $volume })
    { "*" }*Non-air blocks**: { $blocks }
    { "*" }*Distinct block states**: { $states }

# squid/bot/catalogue/schematics/presentation.py:29
schematic-caption-size = { $size } blocks

# squid/bot/catalogue/schematics/tools.py:118, squid/bot/catalogue/schematics/tools.py:377
schematic-conversion-maintenance = Conversion maintenance

# squid/bot/catalogue/schematics/tools.py:365
schematic-convert-format-help = litematic for Litematica; schem for WorldEdit; mcstructure for Bedrock.

# squid/bot/catalogue/schematics/tools.py:113
schematic-convert-original = Keep original version

# squid/bot/catalogue/schematics/tools.py:107, squid/bot/catalogue/schematics/tools.py:319
schematic-convert-release = Choose conversion release

# squid/bot/catalogue/schematics/tools.py:85
schematic-convert-selected = Conversion release: { $label }

# squid/bot/catalogue/schematics/presentation.py:25
schematic-download-label = Download schematic

# squid/bot/catalogue/schematics/presentation.py:108
schematic-inputs-heading = **Inputs found in this schematic**:

# squid/bot/catalogue/schematics/presentation.py:151
schematic-moderator-evidence-disclaimer = -# Moderator evidence only. This does not alter the human-declared or official record timing.

# squid/bot/catalogue/schematics/presentation.py:64
schematic-simulated-piston-evidence = **Simulated piston activity**: { $ticks } gt (moderator evidence only)

# squid/bot/catalogue/schematics/presentation.py:140
schematic-simulated-timing-evidence =
    ### Simulated timing evidence
    { "*" }*Input**: ({ $x }, { $y }, { $z }) ({ $source })
    { "*" }*Last piston movement**: { $movement }
    { "*" }*Settled**: { $settled }
    { "*" }*Evidence**: { $changes } block changes; { $pistons } piston events; { $redstone } redstone events
    { "*" }*Integrity checks**: { $status }

# squid/bot/catalogue/schematics/presentation.py:104
schematic-simulation-input-unresolved = ### Simulation input not resolved

# squid/bot/catalogue/schematics/tools.py:130
schematic-video-action = Render video

# squid/bot/catalogue/schematics/tools.py:413
schematic-video-crashed = The rendering process stopped unexpectedly. Ask an administrator to check the worker logs using this video number.

# squid/bot/catalogue/schematics/tools.py:390
schematic-video-expired = The stored video has expired. Request a new render.

# squid/bot/catalogue/schematics/tools.py:287
schematic-video-failure-detail = Video #{ $job_id }: { $reason }

# squid/bot/catalogue/schematics/tools.py:417
schematic-video-internal-failure = Rendering failed. Ask an administrator to check the worker logs using this video number.

# squid/bot/catalogue/schematics/tools.py:409
schematic-video-invalid-failure = The renderer could not process this schematic. Ask an administrator to check the worker logs using this video number.

# squid/bot/catalogue/schematics/tools.py:405
schematic-video-no-input = No usable simulation input was selected. Specify a lever or button position, or keep the build static.

# squid/bot/catalogue/schematics/tools.py:252
schematic-video-pending = The video is still rendering.

# squid/bot/catalogue/schematics/tools.py:234
schematic-video-queued = Video #{ $job_id } queued. I'll attach it here when it is ready.

# squid/bot/catalogue/schematics/tools.py:308
schematic-video-ready = Your schematic video is ready.

# squid/bot/catalogue/schematics/tools.py:135
schematic-video-refresh = Check video

# squid/bot/catalogue/schematics/tools.py:397
schematic-video-timeout = Rendering exceeded its time limit. Try a shorter clip or a smaller schematic.

# squid/bot/catalogue/schematics/tools.py:299
schematic-video-too-large = This video exceeds Discord's attachment limit. Download it while signed in: { $url }

# squid/bot/catalogue/schematics/tools.py:401
schematic-video-too-large-failure = The schematic or output exceeded the rendering limits. Try a smaller schematic or shorter clip.

# squid/bot/catalogue/schematics/tools.py:393
schematic-video-unavailable = Video rendering is unavailable on the worker. Ask an administrator to check the video helper and FFmpeg installation.

# squid/bot/catalogue/schematics/tools.py:381
schematic-world-format-help = Minecraft world-format number, such as 3953; this is not a database version ID.

# squid/bot/catalogue/schematics/tools.py:380
schematic-world-format-version = World-format data version

# squid/core/schematics/application/previews.py:52
schematics-build-no-primary = This build has no primary schematic to preview.

# squid/core/schematics/errors.py:133
schematics-build-schematic-previewed = This build's schematic cannot be previewed.

# squid/core/schematics/application/render_jobs.py:64
schematics-claim-limit = Render claim limit must be between 1 and 32.

# squid/core/schematics/errors.py:81
schematics-crop-schematic-build = Crop the schematic to the build itself and try again.

# squid/core/schematics/errors.py:60
schematics-errors-add-an-io-input-sign-or-use = Add an @io.* input sign, or use a schematic with an interactable input.

# squid/core/schematics/errors.py:112
schematics-errors-schematic-not-found = Schematic not found.

# squid/core/schematics/errors.py:21
schematics-file-not-readable = The file is not a readable Minecraft schematic.

# squid/core/schematics/errors.py:44
schematics-input-coordinate-gave = The input coordinate you gave is not a lever or button in this schematic.

# squid/core/schematics/application/render_jobs.py:54
schematics-max-attempts-positive = Render max_attempts must be positive.

# squid/core/schematics/errors.py:48
schematics-pick-coordinates-listed = Pick one of the coordinates listed below.

# squid/core/schematics/application/commands.py:61
schematics-pixels = Render { $axis } must be between { $minimum } and { $maximum } pixels.

# squid/core/schematics/application/attachments.py:46
schematics-public-schematic-downloads = public schematic downloads require a license and rights attestation

# squid/core/schematics/domain/values.py:75
schematics-resource-pack-bytes = Resource-pack bytes do not match their SHA-256 digest.

# squid/core/schematics/domain/values.py:67
schematics-resource-pack-data = Resource-pack data must be immutable bytes.

# squid/core/schematics/domain/values.py:71
schematics-resource-packs-use = Resource packs must use { $media_type }.

# squid/core/schematics/domain/values.py:30
schematics-rgba-channels-finite = RGBA channels must be finite numbers between 0 and 1.

# squid/core/schematics/domain/values.py:42
schematics-rgba-channels-numbers = RGBA channels must be numbers.

# squid/core/schematics/domain/values.py:37
schematics-rgba-four-channels-required = RGBA colours require exactly four channels.

# squid/core/schematics/errors.py:54
schematics-run-command = Run the command again with one of the coordinates listed below.

# squid/core/schematics/errors.py:180
schematics-schematic-engine-failed = The schematic engine failed while reading this file.

# squid/core/schematics/application/previews.py:55
schematics-schematic-file-crashed = This schematic file already crashed the engine on this instance.

# squid/core/schematics/application/jobs.py:174
schematics-schematic-job-claim = Schematic job claim limit must be between 1 and 32.

# squid/core/schematics/application/jobs.py:247
schematics-schematic-job-cleanup = Schematic job cleanup limit must be between 1 and 500.

# squid/core/schematics/application/jobs.py:143
schematics-schematic-job-retry = Schematic job retry and retention settings must be positive.

# squid/core/schematics/errors.py:56
schematics-schematic-no-input = This schematic has no input annotation and no lever or button to actuate.

# squid/core/schematics/application/previews.py:49
schematics-schematic-not-enabled = Schematic previews are not enabled on this instance.

# squid/core/schematics/errors.py:158
schematics-schematic-operation-took = The schematic operation took too long and was cancelled.

# squid/core/schematics/errors.py:50
schematics-schematic-several-possible = This schematic has several possible inputs, so choosing one for you would be unsafe.

# squid/core/schematics/application/previews.py:61
schematics-schematic-too-large = This schematic is too large to preview.

# squid/core/schematics/application/previews.py:58
schematics-schematic-too-many = This schematic has too many blocks to preview.

# squid/core/schematics/errors.py:145
schematics-schematic-unavailable = Schematic rendering is unavailable.

# squid/core/schematics/application/previews.py:64
schematics-stored-schematic-file = The stored schematic file is missing, so it cannot be previewed.

# squid/core/schematics/errors.py:120
schematics-support-unavailable = Schematic support is not available on this instance.

# squid/core/schematics/errors.py:87
schematics-too-large-limit = The schematic is too large: { $measure } is { $actual }, limit is { $limit }.

# squid/core/schematics/errors.py:78
schematics-too-large-process = The schematic is too large to process.

# squid/core/schematics/errors.py:24
schematics-upload-litematic-schem = Upload a .litematic, .schem, .schematic, .nbt, or .mcstructure file.

# squid/core/schematics/application/commands.py:66
schematics-zoom-positive = Render zoom must be positive.

# squid/core/search/application/fields.py:490
search-align-increments = { $field_name } must align to increments of { $step }

# squid/bot/catalogue/search/help.py:48
search-baseline-help = Search ignores your title preference. Leave “{ $opposite }” out of the name you type. Add `{ $query }` for { $name }, or `NOT { $query }` for the others.

# squid/core/search/domain/query.py:131
search-boolean-minimum-operands = Boolean expressions require at least two operands

# squid/core/search/application/ranking.py:75
search-branch-limit-positive = branch_limit must be positive

# squid/bot/catalogue/browse.py:260, squid/bot/catalogue/search/results.py:234, squid/bot/submission/ui/build_edit.py:311
search-build-load-failed = Could not load this build.

# squid/bot/catalogue/search/results.py:688
search-close-match = close spelling

# squid/core/search/application/fields.py:61
search-duplicate-search-field = duplicate search field or alias: { $name }

# squid/core/search/application/embeddings.py:121
search-embeddings-configured-embedding = The configured embedding provider did not return a vector.

# squid/core/search/application/embeddings.py:88
search-embeddings-embedding-claim = Embedding claim limit must be between 1 and 32.

# squid/core/search/application/embeddings.py:68
search-embeddings-embedding-max = Embedding max_attempts must be positive.

# squid/bot/catalogue/search/help.py:36
search-example-combined = Combined record titles

# squid/bot/catalogue/search/help.py:21
search-example-compact = Compact doors

# squid/bot/catalogue/search/help.py:24
search-example-dates = Completion date range

# squid/bot/catalogue/search/help.py:23
search-example-exclude = Exclude a restriction

# squid/bot/catalogue/search/help.py:28
search-example-fastest-tall-doors = All-time fastest doors at least 3 blocks tall

# squid/bot/catalogue/search/help.py:32
search-example-long-extenders = Current smallest extenders reaching at least 4 blocks

# squid/bot/catalogue/search/help.py:22
search-example-tags = Narrow builds with either tag

# squid/core/search/application/fields.py:180
search-expects-boolean = { $field_name } expects a boolean

# squid/core/search/application/fields.py:170
search-expects-iso-date = { $field_name } expects an ISO-8601 date or timestamp

# squid/core/search/application/fields.py:162
search-expects-number = { $field_name } expects a number

# squid/core/search/application/fields.py:153
search-field-expects-choice = { $field_name } expects one of { $choices }.

# squid/bot/catalogue/search/labels.py:95
search-filter-contains = { $name } has “{ $shown }”

# squid/bot/catalogue/search/labels.py:79, squid/bot/catalogue/search/labels.py:96
search-filter-equals = { $name } is { $shown }

# squid/bot/catalogue/search/labels.py:73
search-filter-is-not-set = { $name } is not set

# squid/bot/catalogue/search/labels.py:72
search-filter-is-set = { $name } is set

# squid/bot/catalogue/search/labels.py:68
search-filter-keywords = Keywords: { $words }

# squid/bot/catalogue/search/labels.py:65
search-filter-not = Not: { $inner }

# squid/bot/catalogue/search/labels.py:91
search-filter-range = { $name } { $lower } to { $upper }

# squid/bot/catalogue/search/results.py:575
search-grouped-build-count = { $total } builds

# squid/bot/catalogue/search/results.py:337
search-grouped-build-details = Build details

# squid/bot/catalogue/search/results.py:327
search-grouped-loading-build = Loading build…

# squid/bot/catalogue/search/results.py:266
search-grouped-matching-records = Matching records

# squid/bot/catalogue/search/results.py:268
search-grouped-records = Records

# squid/bot/catalogue/search/results.py:577
search-grouped-result-count = { $total } results

# squid/bot/catalogue/record_display.py:77
search-grouped-tied-holders = Builds sharing this record

# squid/core/search/application/ranking.py:73
search-k-positive = k must be positive

# squid/bot/catalogue/search/results.py:677
search-match-holder = Record-holding build

# squid/core/search/domain/query.py:197
search-query-incompatible-scope = This query contains filters that cannot be used in { $scope }.

# squid/bot/catalogue/search/results.py:580
search-records-indexing = Records are still being indexed.

# squid/bot/catalogue/search/help.py:196
search-reference-and = - Everything you type must match: `door width<=5`.

# squid/bot/catalogue/search/help.py:121
search-reference-build-kind = `kind:door` · { $categories }

# squid/bot/catalogue/search/help.py:83
search-reference-category-features = `orientation:trapdoor`, `type:"full seamless"`, `restriction:observerless`. Quote names with spaces.

# squid/bot/catalogue/search/help.py:76
search-reference-category-size = `door_width`, `door_height>=3`, and `door_depth` measure the opening in blocks. Use `extender_length>=4` for an extender's reach.

# squid/bot/catalogue/search/help.py:132
search-reference-credit = `creator:Steve`, `version:"Java 1.20"`

# squid/bot/catalogue/search/help.py:143
search-reference-dates = `completion_at>=2025-01-01`. Also `created_at` (submitted) and `updated_at`.

# squid/bot/catalogue/search/help.py:214
search-reference-empty = - No results? Remove filters one at a time. Filters never reveal hidden builds.

# squid/bot/catalogue/search/help.py:156
search-reference-example-description = **{ $title }** — `{ $query }`

# squid/bot/catalogue/search/help.py:180
search-reference-example-reset = Running an example replaces your current query, type buttons and sort.

# squid/bot/catalogue/search/help.py:177
search-reference-examples = Examples

# squid/bot/catalogue/search/help.py:172, squid/bot/catalogue/search/help.py:173
search-reference-fields = What you can search

# squid/bot/catalogue/search/help.py:90
search-reference-holder-measurements = `volume<=100 opening_time<=10gt` matches when one holder meets both limits. Use `gt` for game ticks or `s` for seconds.

# squid/bot/catalogue/search/help.py:114
search-reference-intro = Type words to match titles and descriptions. Add filter lists every field and its known values, or type filters yourself, like `width<=5`.

# squid/bot/catalogue/search/help.py:72
search-reference-kind = `kind:` { $kinds }

# squid/bot/catalogue/search/help.py:82
search-reference-label-category-features = Category features

# squid/bot/catalogue/search/help.py:75
search-reference-label-category-size = Category dimensions

# squid/bot/catalogue/search/help.py:131
search-reference-label-credit = Creator and version

# squid/bot/catalogue/search/help.py:142
search-reference-label-dates = Dates

# squid/bot/catalogue/search/help.py:89
search-reference-label-holder-measurements = Record-holding build measurements

# squid/bot/catalogue/search/help.py:120, squid/bot/catalogue/search/help.py:71
search-reference-label-kind = Kind

# squid/bot/catalogue/search/help.py:67
search-reference-label-record-type = Record criterion

# squid/bot/catalogue/search/help.py:124
search-reference-label-size = Size

# squid/bot/catalogue/search/help.py:135
search-reference-label-tags = Restrictions, patterns and tags

# squid/bot/catalogue/search/help.py:100
search-reference-label-title = Title words

# squid/bot/catalogue/search/help.py:96
search-reference-label-version-scope = Version scope

# squid/bot/catalogue/search/help.py:201
search-reference-not = - `NOT` leaves matches out: `door NOT restriction:observerless`.

# squid/bot/catalogue/search/help.py:205
search-reference-operators = - Quote phrases: `title:"vault door"`. Compare numbers and dates with `<`, `<=`, `>`, `>=` or a range like `[3 TO 5]`.

# squid/bot/catalogue/search/help.py:197
search-reference-or = - `OR` matches either side. Group with brackets: `(door OR extender) width<=5`.

# squid/bot/catalogue/search/help.py:209
search-reference-presence = - Use `volume IS SET` for a known volume or `volume IS NOT SET` for a missing one.

# squid/bot/catalogue/search/help.py:101
search-reference-record-title = `title:door`

# squid/bot/catalogue/search/help.py:68
search-reference-record-type = `criterion:` { $criteria }

# squid/bot/catalogue/search/help.py:104
search-reference-record-types = The Smallest, Fastest and First buttons match records of any selected type, together with your query.

# squid/bot/catalogue/search/help.py:125
search-reference-size = `width<=5`, `height:[3 TO 5]`, `depth`, `volume`. The whole build in blocks, not the door opening.

# squid/bot/catalogue/search/help.py:213
search-reference-sort = - Order results with Sort, not in the query.

# squid/bot/catalogue/search/help.py:190, squid/bot/catalogue/search/help.py:221
search-reference-syntax = Combining filters

# squid/bot/catalogue/search/help.py:136
search-reference-tags = `restriction:observerless`, `pattern:"full seamless"`, `tag:`. Quote names with spaces.

# squid/bot/catalogue/search/help.py:97
search-reference-version-scope = `version_scope:` { $scopes }

# squid/core/search/application/fields.py:485
search-search-numbers-finite = Search numbers must be finite

# squid/core/search/application/services.py:119
search-search-results-sorted = Search results cannot be sorted by { $field_name }.

# squid/core/search/application/fields.py:105
search-sort-ascending = { $field }, smallest first

# squid/core/search/application/fields.py:94
search-sort-default = Default order

# squid/core/search/application/fields.py:104
search-sort-descending = { $field }, largest first

# squid/core/search/application/fields.py:101
search-sort-newest = { $field }, newest first

# squid/core/search/application/fields.py:102
search-sort-oldest = { $field }, oldest first

# squid/core/search/application/ranking.py:82
search-weight-negative = weight for { $branch_name } cannot be negative

# squid/bot/settings/personal.py:186
server-settings-unavailable = Open server settings in a server where Squid is installed.

# squid/bot/settings/screen.py:316
settings-channel-invalid = That channel selection is invalid.

# squid/bot/settings/screen.py:553
settings-custom-emoji-unavailable = The custom emoji { $emoji } is inaccessible.

# squid/core/settings/application/discord.py:54
settings-discord-unavailable = Discord is unavailable, so names cannot be looked up.

# squid/bot/settings/screen.py:536
settings-emoji-format-error = Each line must read `choice | emoji`.

# squid/bot/settings/screen.py:353
settings-follow-server-language = Following this server's Discord language

# squid/bot/settings/screen.py:650
settings-review-weighting-explained = Build reviews are weighted by the network's own server, so these multipliers do not apply here.

# squid/bot/settings/screen.py:663
settings-role-multiplier-help = Multiplier; leave empty to remove this role's weight

# squid/bot/settings/screen.py:153
settings-tab-diagnostics = Diagnostics

# squid/bot/settings/screen.py:151
settings-tab-server = Server

# squid/bot/settings/screen.py:525
settings-vote-multiplier-invalid = A vote multiplier must be a positive number, such as 1.5.

# squid/bot/submission/ui/showcase_tags.py:51
showcase-tags-needs-value = { $label }: ⚠️ *Needs a value*

# squid/bot/submission/ui/showcase_tags.py:85
showcase-tags-needs-value-short = Needs a value

# squid/bot/submission/ui/showcase_tags.py:135
showcase-tags-number-help = A number, such as 1.5.

# squid/bot/submission/ui/showcase_tags.py:93
showcase-tags-set-value = Set a tag's value…

# squid/bot/submission/ui/showcase_tags.py:120
showcase-tags-value = Value

# squid/bot/catalogue/discovery.py:56
similar-empty = No similar builds yet.

# squid/bot/catalogue/discovery.py:58
similar-title = Similar to #{ $build_id }

# squid/bot/accounts/portfolio.py:73
specialists-empty = No creators credited yet.

# squid/bot/accounts/portfolio.py:65
specialists-heading = { $category } creators and designers

# squid/bot/accounts/portfolio.py:92
specialists-open = Open a creator or credited name

# squid/bot/starboard/screen.py:182
starboard-add-emoji = Add or replace emoji

# squid/bot/starboard/cog.py:224
starboard-channel-permissions-required = I need View Channel, Send Messages, and Read Message History there.

# squid/bot/starboard/screen.py:147
starboard-create-heading = Highlight community favourites

# squid/bot/starboard/screen.py:142
starboard-create-help = Create a starboard, then choose which reactions count and where highlighted messages appear.

# squid/bot/starboard/screen.py:342
starboard-delete-audit-retention = Deleting a starboard cannot be undone from this session.

# squid/bot/starboard/screen.py:126
starboard-delete-confirmation = Delete **{ $board_name }** and stop mirroring new entries?

# squid/bot/starboard/screen.py:410
starboard-destination-channel = Destination channel

# squid/bot/starboard/cog.py:219
starboard-destination-must-be-text = That destination is not a text channel in this server.

# squid/bot/starboard/screen.py:418
starboard-emoji-editor-title = Add or remove starboard emoji

# squid/bot/starboard/screen.py:287
starboard-history-create = Create starboard

# squid/bot/starboard/screen.py:303
starboard-history-edit = Edit starboard

# squid/core/starboard/models.py:130
starboard-minimum-message-age = The minimum message age cannot exceed the maximum.

# squid/bot/starboard/screen.py:101
starboard-none-configured = No starboards are configured.

# squid/core/starboard/models.py:124
starboard-post-threshold-exceed = The post threshold must exceed the removal threshold.

# squid/bot/starboard/screen.py:242
starboard-read-only = Read only

# squid/bot/starboard/screen.py:194
starboard-remove-emoji = Remove emoji

# squid/bot/starboard/screen.py:227
starboard-remove-weight = Remove weight

# squid/bot/starboard/screen.py:435
starboard-role = Role

# squid/bot/starboard/screen.py:433
starboard-role-multiplier-action = Set or remove role multiplier

# squid/core/starboard/models.py:133
starboard-starboard-colour-valid = Starboard colour must be a valid RGB value.

# squid/core/starboard/models.py:136
starboard-starboard-display-emoji = Starboard display emoji cannot be empty.

# squid/core/starboard/models.py:173
starboard-starboard-emoji-empty = Starboard emoji cannot be empty.

# squid/core/starboard/models.py:176
starboard-starboard-emoji-multiplier = Starboard emoji multiplier must be finite and greater than zero.

# squid/core/starboard/models.py:182
starboard-starboard-emoji-position = Starboard emoji position cannot be negative.

# squid/core/starboard/models.py:140
starboard-starboard-emojis-unique = Starboard emojis must be unique.

# squid/core/starboard/models.py:127
starboard-starboard-message-ages = Starboard message ages cannot be negative.

# squid/core/starboard/models.py:118
starboard-starboard-name-empty = Starboard name cannot be empty.

# squid/core/starboard/models.py:121
starboard-starboard-thresholds-finite = Starboard thresholds must be finite.

# squid/bot/starboard/cog.py:242, squid/bot/starboard/screen.py:74
starboard-unknown-role = Deleted role

# squid/core/builds/form/manifest.py:592
submissions-about-submission = About this submission

# squid/core/builds/form/manifest.py:503
submissions-ai-generated-ai = AI-generated or AI-assisted

# squid/core/builds/form/manifest.py:185
submissions-application-forms-build-depth = Build depth

# squid/core/builds/form/manifest.py:184
submissions-application-forms-build-height = Build height

# squid/core/builds/form/manifest.py:572
submissions-application-forms-build-identity = Name and creators

# squid/core/builds/form/manifest.py:183
submissions-application-forms-build-width = Build width

# squid/core/builds/form/manifest.py:1070
submissions-application-forms-cc = CC0 1.0

# squid/core/builds/form/manifest.py:1071
submissions-application-forms-cc-by = CC BY 4.0

# squid/core/builds/form/manifest.py:759
submissions-application-forms-closing-time = Closing time

# squid/core/builds/form/manifest.py:170
submissions-application-forms-creators = Creators

# squid/core/builds/form/manifest.py:160
submissions-application-forms-description = Description

# squid/core/builds/form/manifest.py:146
submissions-application-forms-display-name = Build name

# squid/core/builds/form/manifest.py:683, squid/core/builds/form/manifest.py:707
submissions-application-forms-door = Door

# squid/core/builds/form/manifest.py:714
submissions-application-forms-door-geometry = Door size and door type

# squid/bot/submission/ui/category_change.py:164, squid/core/builds/form/manifest.py:677
submissions-application-forms-door-orientation = Door type

# squid/core/builds/form/manifest.py:636
submissions-application-forms-entrance = Entrance

# squid/core/builds/form/manifest.py:823
submissions-application-forms-extender = Extender

# squid/core/builds/form/manifest.py:827
submissions-application-forms-extender-movement = Extender size and direction

# squid/bot/submission/ui/category_change.py:206, squid/core/builds/form/manifest.py:852
submissions-application-forms-extension-length = Extension length

# squid/core/builds/form/manifest.py:865
submissions-application-forms-extension-time = Extension time

# squid/core/builds/form/manifest.py:838
submissions-application-forms-horizontal = Horizontal

# squid/core/builds/form/manifest.py:981
submissions-application-forms-known-patterns = Patterns

# squid/core/builds/form/manifest.py:314
submissions-application-forms-known-restrictions = Restrictions

# squid/core/builds/form/manifest.py:977
submissions-application-forms-mechanism-patterns = Patterns

# squid/bot/submission/ui/category_change.py:197, squid/core/builds/form/manifest.py:831
submissions-application-forms-movement-orientation = Direction

# squid/core/builds/form/manifest.py:661
submissions-application-forms-opening-depth = Opening depth

# squid/core/builds/form/manifest.py:656
submissions-application-forms-opening-height = Opening height

# squid/core/builds/form/manifest.py:753
submissions-application-forms-opening-time = Opening time

# squid/core/builds/form/manifest.py:651
submissions-application-forms-opening-width = Opening width

# squid/core/builds/form/manifest.py:590
submissions-application-forms-origin = About this submission

# squid/core/builds/form/manifest.py:637
submissions-application-forms-other = Other

# squid/core/builds/form/manifest.py:401
submissions-application-forms-public-download = Anyone

# squid/core/builds/form/manifest.py:869
submissions-application-forms-retraction-time = Retraction time

# squid/core/builds/form/manifest.py:398
submissions-application-forms-reviewer-only = Staff reviewers only

# squid/core/builds/form/manifest.py:387
submissions-application-forms-schematic-visibility = Who can download the schematic

# squid/core/builds/form/manifest.py:358
submissions-application-forms-showcase-tags = Tags

# squid/core/builds/form/manifest.py:684
submissions-application-forms-skydoor = Skydoor

# squid/core/builds/form/manifest.py:685
submissions-application-forms-trapdoor = Trapdoor

# squid/core/builds/form/manifest.py:635
submissions-application-forms-utility = Utility

# squid/core/builds/form/manifest.py:846
submissions-application-forms-vertical-downward = Vertical downward

# squid/core/builds/form/manifest.py:842
submissions-application-forms-vertical-upward = Vertical upward

# squid/core/submissions/application/attachments.py:82
submissions-attachment-upload-authority = The draft attachment upload authority is no longer available.

# squid/core/submissions/application/finalization.py:262
submissions-attention-retention-positive = finalization attention retention must be positive

# squid/core/submissions/domain/drafts.py:130
submissions-base-revision-negative = base_revision cannot be negative

# squid/core/builds/form/manifest.py:561
submissions-before-submitting = Before you submit

# squid/core/builds/form/fields.py:467
submissions-category-blank-label = category { $category } has a blank label

# squid/core/builds/form/fields.py:536
submissions-category-duplicates-common = category { $category_code } duplicates common fields: { $fields }

# squid/core/builds/form/manifest.py:1074
submissions-cc-by-nc = CC BY-NC 4.0

# squid/core/builds/form/manifest.py:1076
submissions-cc-by-nc-nd = CC BY-NC-ND 4.0

# squid/core/builds/form/manifest.py:1075
submissions-cc-by-nc-sa = CC BY-NC-SA 4.0

# squid/core/builds/form/manifest.py:1073
submissions-cc-by-nd = CC BY-ND 4.0

# squid/core/builds/form/manifest.py:1072
submissions-cc-by-sa = CC BY-SA 4.0

# squid/core/builds/form/fields.py:147
submissions-choice-characters-without = choice values must be 1-120 characters without surrounding whitespace

# squid/core/builds/form/fields.py:153
submissions-choice-labels-blank = choice labels cannot be blank

# squid/core/builds/form/fields.py:328
submissions-choice-options-required = choice field { $field_id } requires options

# squid/core/builds/form/fields.py:156
submissions-choice-value-type = choice value types must be text, numeric, boolean, or absent

# squid/core/builds/form/manifest.py:389
submissions-choose-explicitly-publication = Nothing is published unless you choose Anyone.

# squid/core/submissions/application/finalization.py:482
submissions-claim-limit = finalization claim limit must be between 1 and { $maximum }

# squid/core/submissions/application/finalization.py:85
submissions-claimed-finalization-metadata-invalid = claimed submission finalization metadata is invalid

# squid/core/builds/form/manifest.py:663
submissions-clear-opening-depth = Clear opening depth

# squid/core/builds/form/manifest.py:658
submissions-clear-opening-height = Clear opening height

# squid/core/builds/form/manifest.py:653
submissions-clear-opening-width = Clear opening width

# squid/core/submissions/domain/drafts.py:135
submissions-client-instance-id = client_instance_id has an invalid format

# squid/core/builds/form/manifest.py:773
submissions-closing-reset-time = Closing reset time

# squid/core/builds/form/manifest.py:794
submissions-closing-reset-time-approximate = Closing reset time is approximate

# squid/core/builds/form/manifest.py:792
submissions-closing-time-approximate = Closing time is approximate

# squid/core/builds/form/manifest.py:261
submissions-compatibility-attestation = Confirm the build works in

# squid/core/builds/form/manifest.py:266
submissions-compatibility-attestation-help = Choose a release or a server you know the build works on.

# squid/core/builds/form/manifest.py:434, squid/core/builds/form/manifest.py:445
submissions-completion-date-context = When it was finished

# squid/core/builds/form/manifest.py:447
submissions-completion-date-help = A year, month or day, such as 2019, 2019-03 or 2019-03-14.

# squid/core/builds/form/manifest.py:454
submissions-completion-evidence = How you know

# squid/core/builds/form/manifest.py:456
submissions-completion-evidence-help = Such as the video or message it was first shown in.

# squid/core/builds/form/manifest.py:466
submissions-completion-note = Earlier note on when it was finished

# squid/core/builds/form/manifest.py:467
submissions-completion-note-help = Giving the date above replaces this note.

# squid/core/builds/form/manifest.py:142
submissions-credit-minecraft-server = Credit the Minecraft server this submission came from

# squid/core/builds/form/manifest.py:168
submissions-credits = Credits

# squid/core/builds/form/manifest.py:279
submissions-declared-version-compatibility = Works in versions

# squid/core/builds/form/manifest.py:192
submissions-dimensions-approximate = Dimensions are approximate

# squid/core/builds/form/manifest.py:578
submissions-dimensions-versions = Size and version

# squid/core/builds/form/manifest.py:692
submissions-door-expansion = Other sizes

# squid/core/builds/form/manifest.py:694
submissions-door-expansion-help = For a design that can be built wider, taller or deeper than your schematic.

# squid/core/builds/form/manifest.py:712
submissions-door-type-opening = Door type and size

# squid/core/submissions/errors.py:34
submissions-draft-account-required = No linked account was found for this request.

# squid/core/submissions/domain/drafts.py:228
submissions-draft-answers-exceed = The draft answers exceed the retained data limit.

# squid/core/submissions/application/attachments.py:76
submissions-draft-attachment-upload = Draft attachment upload authority is invalid.

# squid/core/submissions/application/drafts.py:364
submissions-draft-capacity-positive = draft capacity must be positive

# squid/core/submissions/domain/drafts.py:156
submissions-draft-change-duplicate-field = a draft change may mutate each field at most once

# squid/core/submissions/domain/drafts.py:68
submissions-draft-change-keys = draft change keys must be 8-255 visible ASCII characters

# squid/core/submissions/domain/drafts.py:145
submissions-draft-changes-exceed = draft changes cannot exceed { $limit } operations

# squid/core/submissions/application/drafts.py:652
submissions-draft-expiry-limit = draft expiry limit must be between 1 and 1000

# squid/core/submissions/domain/drafts.py:306, squid/core/submissions/domain/drafts.py:314
submissions-draft-json-compatible = draft values must be JSON-compatible

# squid/core/submissions/domain/drafts.py:324
submissions-draft-json-cycle-invalid = draft JSON values cannot contain cycles or shared containers

# squid/core/submissions/domain/drafts.py:309, squid/core/submissions/domain/drafts.py:317
submissions-draft-json-exceed = draft JSON values exceed the retained byte limit

# squid/core/submissions/domain/drafts.py:284
submissions-draft-json-integers = draft JSON integers are too large

# squid/core/submissions/domain/drafts.py:276
submissions-draft-json-nested = draft JSON values are nested too deeply

# squid/core/submissions/domain/drafts.py:289
submissions-draft-json-numbers = draft JSON numbers must be finite

# squid/core/submissions/domain/drafts.py:297
submissions-draft-json-object = draft JSON object keys must be strings

# squid/core/submissions/domain/drafts.py:140
submissions-draft-operation-required = draft changes require at least one operation

# squid/core/submissions/errors.py:40
submissions-draft-owner-required = Only the account that owns this draft can perform this action.

# squid/core/submissions/application/drafts.py:502
submissions-draft-page-size = Draft page size must be between 1 and 50.

# squid/core/submissions/application/drafts.py:406
submissions-draft-retention-positive = draft retention must be positive

# squid/core/submissions/errors.py:36
submissions-draft-staff-unconfigured = Staff access to submission drafts is not configured for this service. Contact the service operator.

# squid/core/submissions/domain/drafts.py:251
submissions-draft-transition = draft cannot transition from { $current } to { $next_status }

# squid/core/builds/form/manifest.py:480
submissions-earlier-version = Earlier version

# squid/core/builds/form/manifest.py:482
submissions-earlier-version-help = The published build this one improves on, if any.

# squid/core/builds/form/manifest.py:1058
submissions-enter-game-ticks = Include a unit: 30gt, 15rt, or 1.5s.

# squid/core/builds/form/manifest.py:219
submissions-exact-source-minecraft = Minecraft version

# squid/core/builds/form/manifest.py:960
submissions-external-links = External links

# squid/core/builds/form/fields.py:349
submissions-field-apply = field { $field_id } must apply to at least one origin

# squid/core/builds/form/fields.py:312
submissions-field-blank-label = field { $field_id } has a blank label

# squid/core/builds/form/fields.py:320
submissions-field-inline-dynamic = field { $field_id } cannot have inline and dynamic options

# squid/core/builds/form/fields.py:879
submissions-field-name-format = { $label } must start with a letter and contain only lowercase letters, digits, or underscores

# squid/core/submissions/domain/normalization.py:101, squid/core/submissions/domain/normalization.py:114
submissions-field-not-string = validated field { $field_id } is not a string

# squid/core/builds/form/fields.py:343
submissions-field-purpose = field { $field_id } must apply to at least one purpose

# squid/core/submissions/application/finalization.py:308
submissions-finalization-job-missing = processing draft has no active finalization job

# squid/core/submissions/application/finalization.py:314
submissions-finalization-result-missing = submitted draft has no retained finalization result

# squid/core/submissions/domain/finalization.py:289
submissions-finalized-build-identity = finalized build identity is invalid

# squid/core/builds/form/fields.py:519
submissions-form-revision-protocol = form revision and protocol bounds must be positive and ordered

# squid/core/builds/form/manifest.py:418
submissions-i-permission-distribute = I have permission to distribute this schematic under the selected license.

# squid/core/submissions/domain/drafts.py:96
submissions-invalid-draft-field-id = invalid draft field ID: { $field_id }

# squid/core/submissions/domain/finalization.py:116
submissions-invalid-submission-attention = invalid submission attention field ID: { $field_id }

# squid/core/builds/form/manifest.py:492
submissions-iteration-note = What changed since then

# squid/core/submissions/domain/drafts.py:273
submissions-json-contain-too = draft JSON values contain too many nodes

# squid/core/submissions/domain/finalization.py:313
submissions-keys-stable-lowercase = { $label } keys must be stable lowercase identifiers

# squid/core/submissions/domain/finalization.py:310
submissions-keys-unique = { $label } keys must be unique

# squid/core/builds/form/manifest.py:940
submissions-links = Links

# squid/core/builds/form/manifest.py:942
submissions-links-help = Videos, pictures and world downloads hosted elsewhere.

# squid/core/builds/form/fields.py:224
submissions-min-items-exceed = min_items cannot exceed max_items

# squid/core/builds/form/fields.py:221
submissions-min-length-exceed = min_length cannot exceed max_length

# squid/core/builds/form/manifest.py:290
submissions-minecraft-compatibility = Minecraft compatibility

# squid/core/builds/form/fields.py:214
submissions-minimum-exceed-maximum = minimum cannot exceed maximum

# squid/core/builds/form/manifest.py:544, squid/core/builds/form/manifest.py:570
submissions-name-and-credits = Name and credits

# squid/core/builds/form/manifest.py:148
submissions-name-shown = Shown next to the title generated from the build's details.

# squid/core/builds/form/fields.py:219
submissions-negative = { $name } cannot be negative

# squid/core/submissions/domain/finalization.py:185
submissions-normalized-media-upload = normalized media upload identifiers must be unique

# squid/core/submissions/domain/finalization.py:250
submissions-normalized-submission-origin = normalized submission origin is invalid

# squid/core/submissions/domain/finalization.py:253
submissions-normalized-submission-schema = normalized submission schema origin is invalid

# squid/core/submissions/domain/normalization.py:140
submissions-not-string-list = validated field { $field_id } is not a string list

# squid/core/builds/form/manifest.py:770
submissions-opening-reset-time = Opening reset time

# squid/core/builds/form/manifest.py:791
submissions-opening-reset-time-approximate = Opening reset time is approximate

# squid/core/builds/form/manifest.py:789
submissions-opening-time-approximate = Opening time is approximate

# squid/core/submissions/domain/drafts.py:152
submissions-operation-ids-unique = operation IDs must be unique within a draft change

# squid/core/submissions/application/forms.py:40
submissions-option-revisions-positive = option revisions must be positive

# squid/core/builds/form/manifest.py:746, squid/core/builds/form/manifest.py:862
submissions-optional-default-timing = Timings

# squid/core/builds/form/manifest.py:150
submissions-optional-name-shown = Optional. Shown next to the title generated from the build's details.

# squid/core/builds/form/manifest.py:549
submissions-overall-size = Overall size

# squid/core/submissions/domain/drafts.py:184
submissions-owner-account-id = owner_account_id must be positive

# squid/core/submissions/domain/finalization.py:259
submissions-paper-installation-only = Only Paper submissions may retain an installation ID.

# squid/core/submissions/application/drafts.py:443
submissions-paper-installation-origin-required = Paper drafts require server-derived installation identity.

# squid/core/submissions/application/drafts.py:137
submissions-paper-may-retain = Only Paper drafts may retain an installation ID.

# squid/core/builds/form/manifest.py:345
submissions-propose-animation-restrictions = Other animation restrictions

# squid/core/builds/form/manifest.py:349
submissions-propose-component-restrictions = Other component restrictions

# squid/core/builds/form/manifest.py:991
submissions-propose-missing-patterns = Other patterns

# squid/core/builds/form/manifest.py:324
submissions-propose-missing-restrictions = Other restrictions

# squid/core/builds/form/manifest.py:372
submissions-propose-showcase-tags = Other tags

# squid/core/builds/form/manifest.py:341
submissions-propose-wiring-restrictions = Other wiring restrictions

# squid/core/builds/form/manifest.py:407
submissions-public-schematic-license = Schematic license

# squid/core/submissions/domain/finalization.py:154
submissions-public-schematic-rights-required = public schematics require a license and rights attestation

# squid/core/submissions/domain/finalization.py:200
submissions-ready-schematic-assessment = only a ready schematic assessment may expose an artifact ID

# squid/core/submissions/domain/finalization.py:301
submissions-rejected-build-submission = rejected build submission requires at least one issue

# squid/core/submissions/application/preparation.py:47
submissions-rejected-preparation-requirement = rejected submission preparation requires at least one issue

# squid/core/builds/form/fields.py:337
submissions-repeatable-field-use = repeatable field { $field_id } must use string_list values

# squid/core/builds/form/manifest.py:199
submissions-reported-volume = Reported volume

# squid/core/builds/form/manifest.py:211
submissions-reported-volume-approximate = Reported volume is approximate

# squid/core/builds/form/manifest.py:201
submissions-reported-volume-help = Enclosing volume in cubic blocks, if the author gave one.

# squid/core/builds/form/manifest.py:310
submissions-restrictions-tags = Restrictions and tags

# squid/core/submissions/application/finalization.py:462
submissions-retry-retention-limits = finalization retry and retention limits must be positive

# squid/core/submissions/domain/finalization.py:160
submissions-reviewer-schematics-carry = reviewer-only schematics cannot carry a public distribution grant

# squid/core/builds/form/fields.py:516
submissions-schema-id-stable = schema_id must be a stable lowercase identifier

# squid/core/submissions/domain/drafts.py:187
submissions-schema-revision-positive = schema_revision must be positive and revision cannot be negative

# squid/core/builds/form/manifest.py:584
submissions-schematic-rights-privacy = Schematic sharing

# squid/core/builds/form/fields.py:446
submissions-section-blank-title = section { $section_id } has a blank title

# squid/core/builds/form/manifest.py:140
submissions-show-sponsoring-server = Show the sponsoring server on this build

# squid/core/builds/form/manifest.py:222
submissions-source-version-help = The version the schematic or world capture was exported from.

# squid/core/submissions/domain/finalization.py:268
submissions-sponsor-installation-match-required = Sponsor attribution requires a matching Paper installation projection.

# squid/core/submissions/application/attachments.py:105
submissions-staged-attachment-unavailable = The staged attachment is no longer available.

# squid/core/submissions/domain/drafts.py:209
submissions-state-edited = drafts in { $current_status } state cannot be edited

# squid/core/submissions/application/drafts.py:304
submissions-submission-form-revisions = submission form revisions must be upgraded one checked-in revision at a time

# squid/core/submissions/domain/finalization.py:274
submissions-submission-retain-sponsor = A submission cannot retain a sponsor projection when attribution was not requested.

# squid/core/builds/form/manifest.py:1018
submissions-suggestions-unofficial = Not in the list? Add them here, one per line. Staff review new ones.

# squid/core/builds/form/manifest.py:300
submissions-tested-server = Tested on server

# squid/core/builds/form/manifest.py:733
submissions-timing-convention = Timing convention

# squid/core/builds/form/manifest.py:739
submissions-timing-mid = New or mid terms

# squid/core/builds/form/manifest.py:740
submissions-timing-newest = Newest terms

# squid/core/builds/form/manifest.py:738
submissions-timing-oldest = Oldest terms

# squid/core/builds/form/fields.py:889
submissions-unique = { $label } must be unique

# squid/core/builds/form/fields.py:593
submissions-unknown-submission-category = unknown submission category: { $category }

# squid/core/submissions/domain/drafts.py:102
submissions-unset-operations-carry = unset operations cannot carry a value

# squid/core/builds/form/manifest.py:106
submissions-unsupported-checked-submission = unsupported checked-in submission form revision

# squid/core/submissions/domain/normalization.py:125
submissions-validated-field-not = validated field { $field_id } is not a boolean

# squid/core/submissions/domain/finalization.py:182
submissions-verified-artifact-identifiers = verified artifact identifiers cannot be nil UUIDs

# squid/core/builds/form/manifest.py:554
submissions-versions = Minecraft version

# squid/core/builds/form/manifest.py:762
submissions-visible-closing-time = Visible closing time

# squid/core/builds/form/manifest.py:793
submissions-visible-closing-time-approximate = Visible closing time is approximate

# squid/core/builds/form/manifest.py:756
submissions-visible-opening-time = Visible opening time

# squid/core/builds/form/manifest.py:790
submissions-visible-opening-time-approximate = Visible opening time is approximate

# squid/core/builds/form/manifest.py:259
submissions-works-in = Works in

# squid/core/builds/form/manifest.py:264
submissions-works-in-help = A release you tested it in, or a server it runs on.

# squid/bot/submission/cog.py:415, squid/bot/submission/cog.py:419, squid/bot/submission/cog.py:423
submit-another-attachment-help = Another schematic, image, or video.

# squid/bot/submission/cog.py:411
submit-attachment-types-help = Your schematic, an image, or a video.

# squid/bot/submission/message_intake.py:123
submit-author-indexing-off = Automatic indexing is off

# squid/bot/submission/message_intake.py:124
submit-author-indexing-required = The author of this message ({ $user_mention }) has automatic indexing turned off. They can enable it before this build can be ingested.

# squid/bot/submission/message_intake.py:102
submit-build-log-channel-required = Builds are only read out of messages posted in a build log channel.

# squid/bot/submission/form.py:162
submit-build-size-format = Write it as width x height x depth, such as `5x7x4`.

# squid/bot/submission/cog.py:343
submit-category-help = The kind of build to submit.

# squid/bot/submission/form.py:196
submit-check-minecraft-version = Check the Minecraft version

# squid/bot/submission/form.py:197
submit-choose-known-edition-release = Enter Java, Bedrock, or a release from the catalogue.

# squid/bot/submission/cog.py:400
submit-comma-separated-examples-help = Restrictions, comma separated, e.g. `seamless, observerless`.

# squid/bot/submission/cog.py:386
submit-confirmed-version-prompt = Minecraft edition or release, e.g. Bedrock or Java 1.21.4.

# squid/bot/submission/cog.py:379
submit-credit-reference-prompt = Credits, comma separated: Name, discord:@user, java:IGN, bedrock:Name.

# squid/bot/submission/cog.py:358
submit-door-dimensions-help = Door size as width x height x depth, e.g. `2x2x1`. Depth is optional.

# squid/bot/submission/form.py:133
submit-door-options-only = Door size and orientation can only be supplied for doors.

# squid/bot/submission/form.py:150
submit-door-size-format = Write it as width x height x depth, such as `2x2x1` or `2x2`.

# squid/bot/submission/form.py:132, squid/bot/submission/form.py:137
submit-inapplicable-options = Options do not apply

# squid/bot/submission/cog.py:354
submit-name-help = An optional name for the build.

# squid/bot/submission/form.py:138
submit-pattern-options-only = Patterns can only be supplied for doors and extenders.

# squid/bot/submission/cog.py:393
submit-pattern-type-examples-help = Patterns, comma separated, e.g. `full lamp, funnel`.

# squid/bot/submission/cog.py:407
submit-staff-notes-prompt = A short description of the build.

# squid/core/notifications/domain.py:534
subscription-query-length = Use a search between 1 and 400 characters.

# squid/core/suggestions/application/registry.py:82
suggestions-duplicate-suggestion-source = duplicate suggestion source: { $source_id }

# squid/core/suggestions/application/services.py:118
suggestions-enumerated = { $source_id } cannot be enumerated

# squid/core/suggestions/application/registry.py:55
suggestions-invalid-suggestion-source = invalid suggestion source id: { $source_id }

# squid/core/suggestions/application/registry.py:24
suggestions-no-such-suggestion = No such suggestion source.

# squid/core/suggestions/application/registry.py:61
suggestions-required-node-set = { $source_id }: required_node must be set exactly when visibility is requires_node

# squid/core/suggestions/application/registry.py:25
suggestions-unknown-suggestion-source = Unknown suggestion source

# squid/core/sync/application.py:104
sync-claim-limit-between = claim limit must be between 1 and 100

# squid/core/sync/application.py:95
sync-max-attempts-positive = max_attempts must be positive

# squid/bot/tags_view.py:399
tags-account-consent-required = A linked, consented account is required.

# squid/bot/tags_view.py:392
tags-alias-already-exists = That alias is already on this restriction.

# squid/bot/tags_view.py:539
tags-all-editions = All editions

# squid/bot/tags_view.py:266, squid/bot/tags_view.py:376
tags-choose-restriction = Choose restriction

# squid/core/tags/domain/values.py:24
tags-does-not-accept-value = { $display_name } does not accept a value.

# squid/core/tags/errors.py:10
tags-errors-tag-not-found = Tag not found.

# squid/core/tags/domain/values.py:58
tags-expects-finite-number = { $display_name } expects a finite number.

# squid/core/tags/domain/values.py:51
tags-expects-number-canonical = { $display_name } expects a number in its canonical unit.

# squid/core/tags/domain/values.py:44
tags-expects-true-false = { $display_name } expects true or false.

# squid/bot/tags_view.py:389
tags-history-alias = Add restriction alias

# squid/bot/tags_view.py:414
tags-history-proposal = Propose showcase tag

# squid/bot/tags_view.py:234
tags-link-account-instructions = Link and consent an account in `/account` before proposing tags.

# squid/core/tags/application/services.py:118
tags-names-start-letter = query names must start with a letter and contain only lowercase letters, digits, or underscores

# squid/bot/tags_view.py:159
tags-no-proposals-awaiting-review = No tag proposals are awaiting review.

# squid/bot/tags_view.py:429
tags-public-catalogue-warning = This changes the public tag catalogue and cannot be undone here.

# squid/core/tags/domain/values.py:31
tags-requires-value = { $display_name } requires a { $value_type } value.

# squid/core/tags/application/services.py:114
tags-tag-name-length = Tag names must contain between 1 and 80 characters.

# squid/core/tags/errors.py:11
tags-tag-not-found-title = Tag not found

# squid/bot/tags_view.py:224
tags-workspace-heading = Tags

# squid/bot/tags_view.py:219
tags-workspace-help = Browse the tag library and propose new tags. To tag one of your builds, open the build and choose **Edit**.

# squid/bot/chrome.py:299
ui-chrome-approve = Approve

# squid/bot/chrome.py:44
ui-chrome-approved-count = Approved: { $count }/{ $total }

# squid/bot/chrome.py:24
ui-chrome-approximate-total-footer = { $first }–{ $last } of ~{ $total }

# squid/bot/chrome.py:284
ui-chrome-changed-elsewhere = Someone else changed this while you were working. Try again.

# squid/bot/chrome.py:289
ui-chrome-continue = Continue

# squid/bot/chrome.py:270
ui-chrome-end-of-entries = No more entries in this direction.

# squid/bot/chrome.py:269
ui-chrome-entry-removed = That item is no longer in these results.

# squid/bot/chrome.py:297
ui-chrome-full = Full

# squid/bot/chrome.py:294
ui-chrome-jump-to-page = Jump to a page

# squid/bot/chrome.py:267
ui-chrome-load-failed = Could not load entries.

# squid/bot/chrome.py:266
ui-chrome-loading = Loading…

# squid/bot/chrome.py:286
ui-chrome-newer = Newer

# squid/bot/chrome.py:265
ui-chrome-no-entries = No entries

# squid/bot/chrome.py:285
ui-chrome-older = Older

# squid/bot/chrome.py:32
ui-chrome-page-option = Page { $page }

# squid/bot/chrome.py:20
ui-chrome-range-footer = { $first }–{ $last }

# squid/bot/chrome.py:288
ui-chrome-redo = Redo

# squid/bot/chrome.py:39
ui-chrome-slot-capacity = { $count }/{ $capacity }

# squid/bot/chrome.py:37
ui-chrome-slot-count = { $count }

# squid/bot/chrome.py:16
ui-chrome-step-progress = Step { $step } of { $steps }

# squid/bot/chrome.py:28
ui-chrome-total-range-footer = { $first }–{ $last } of { $total }

# squid/bot/chrome.py:287
ui-chrome-undo = Undo

# squid/bot/chrome.py:296
ui-chrome-waitlist = Waitlist

# squid/bot/chrome.py:300
ui-chrome-withdraw = Withdraw

# squid/bot/chrome.py:217
ui-form-date-format = Enter a date as YYYY-MM-DD.

# squid/bot/chrome.py:76
ui-form-date-maximum = Enter a date on or before { $value }.

# squid/bot/chrome.py:72
ui-form-date-minimum = Enter a date on or after { $value }.

# squid/bot/chrome.py:219
ui-form-datetime-format = Enter a date and time as YYYY-MM-DD HH:MM.

# squid/bot/chrome.py:92
ui-form-datetime-maximum = Enter a date and time on or before { $value }.

# squid/bot/chrome.py:88
ui-form-datetime-minimum = Enter a date and time on or after { $value }.

# squid/bot/chrome.py:216
ui-form-duration-format = Enter a duration such as 30m, 12h, or 7d.

# squid/bot/chrome.py:68
ui-form-duration-maximum = Enter a duration no longer than { $maximum } seconds.

# squid/bot/chrome.py:64
ui-form-duration-minimum = Enter a duration of at least { $minimum } seconds.

# squid/bot/chrome.py:214
ui-form-integer-format = Enter a whole number.

# squid/bot/chrome.py:194
ui-form-invalid-boolean = Choose yes or no.

# squid/bot/chrome.py:210
ui-form-invalid-choice = Choose one of the available options.

# squid/bot/chrome.py:211
ui-form-invalid-choices = Choose only from the available options.

# squid/bot/chrome.py:200
ui-form-number-finite = Enter a finite number.

# squid/bot/chrome.py:215
ui-form-number-format = Enter a number.

# squid/bot/chrome.py:60
ui-form-number-maximum = Enter a value no greater than { $maximum }.

# squid/bot/chrome.py:56
ui-form-number-minimum = Enter a value of at least { $minimum }.

# squid/bot/chrome.py:195
ui-form-required = This field is required.

# squid/bot/chrome.py:108
ui-form-scale-integer = Choose a whole number from { $minimum } to { $maximum }.

# squid/bot/chrome.py:96
ui-form-scale-range = Choose a value from { $minimum } to { $maximum }.

# squid/bot/chrome.py:104
ui-form-selection-maximum = Choose no more than { $maximum } options.

# squid/bot/chrome.py:100
ui-form-selection-minimum = Choose at least { $minimum } options.

# squid/bot/chrome.py:52
ui-form-text-maximum = Enter no more than { $maximum } characters.

# squid/bot/chrome.py:48
ui-form-text-minimum = Enter at least { $minimum } characters.

# squid/bot/chrome.py:220
ui-form-time-ambiguous = This local time occurs twice in the selected timezone. Enter a date and time with an explicit UTC offset.

# squid/bot/chrome.py:218
ui-form-time-format = Enter a time as HH:MM.

# squid/bot/chrome.py:84
ui-form-time-maximum = Enter a time at or before { $value }.

# squid/bot/chrome.py:80
ui-form-time-minimum = Enter a time at or after { $value }.

# squid/bot/chrome.py:223
ui-form-time-nonexistent = This local time does not exist in the selected timezone.

# squid/bot/chrome.py:224
ui-form-timezone-offset-mismatch = The UTC offset does not match this local time in the selected timezone.

# squid/bot/chrome.py:229
ui-items-per-page = Items per page

# squid/bot/chrome.py:234
ui-list-controls-not-owned = These list controls belong to someone else.

# squid/bot/chrome.py:230
ui-page-jump-number = Page number

# squid/bot/chrome.py:112
ui-page-jump-range = Enter a page from 1 to { $pages }.

# squid/bot/chrome.py:228
ui-page-jump-unavailable = This pager is no longer available.

# squid/bot/chrome.py:116
ui-tally-option = { $label } — { NUMBER($count) }

# squid/bot/submission/form.py:49
variation-created = Draft created. Reopen it with /build drafts.

# squid/bot/submission/form.py:52
variation-describe = Describe your changes

# squid/bot/submission/form.py:56
variation-details = Review the copied measurements and credits in your new draft. Add your own evidence and completion date.

# squid/bot/submission/ui/drafts.py:1362
variation-draft = Based on #{ $predecessor } · { $note }

# squid/bot/submission/form.py:67
variation-note = What changed from the original?

# squid/bot/submission/form.py:54
variation-title = Variation of #{ $identifier } · { $label }

# squid/bot/submission/form.py:84
variation-unavailable = Variations are unavailable.

# squid/bot/accounts/creator_page.py:70
verify-creator-page-hidden = This creator has hidden their page.

# squid/bot/version_tracking_cog.py:78
versions-add-permission-denied = You are no longer allowed to add versions.

# squid/bot/version_tracking_cog.py:170
versions-breaking-release = Require new compatibility evidence

# squid/bot/version_tracking_cog.py:163
versions-breaks-compatibility = Contains breaking changes

# squid/bot/version_tracking_cog.py:167
versions-compatible-release = Carry build compatibility forward

# squid/core/versions/errors.py:45
versions-entry-exists = That Minecraft version is already in the catalogue.

# squid/core/versions/errors.py:57
versions-entry-in-use = Builds or records still use that Minecraft version. Correct it instead of deleting it.

# squid/core/versions/errors.py:34
versions-entry-not-found = That Minecraft version is not in the catalogue.

# squid/core/versions/errors.py:46
versions-errors-entry-exists = Version already exists

# squid/core/versions/errors.py:60
versions-errors-entry-in-use = Version in use

# squid/core/versions/errors.py:21
versions-minecraft-version-catalog = The Minecraft version catalog is empty.

# squid/core/versions/errors.py:10
versions-minecraft-version-invalid = The Minecraft version is invalid.

# squid/bot/version_tracking_cog.py:56
versions-none-recognized = No Minecraft versions are recognized yet.

# squid/bot/version_tracking_cog.py:55
versions-recognized-list-title = Recognized Minecraft versions

# squid/core/versions/infrastructure/repository.py:99
versions-record-alias-edition-conflict = Move this release's record aliases before changing its edition.

# squid/core/versions/errors.py:13
versions-use-supported-minecraft = Use a supported Minecraft version format and try again.

# squid/bot/catalogue/schematics/video.py:203
video-activation-outside-clip = Every activation must be before the end of the clip. Increase the duration or remove late activations.

# squid/bot/catalogue/schematics/video.py:96
video-activation-position = Tick { $tick }: { $position }

# squid/bot/catalogue/schematics/video.py:110, squid/bot/catalogue/schematics/video.py:112
video-add-activation = Add activation

# squid/bot/catalogue/schematics/video.py:90
video-automatic-input = Automatic input

# squid/bot/catalogue/schematics/video.py:146
video-cancel = Cancel

# squid/bot/catalogue/schematics/video.py:126
video-coordinate-help = Leave all coordinates blank for automatic input detection.

# squid/bot/catalogue/schematics/video.py:175
video-coordinates-required = Enter all three coordinates, or leave all three blank.

# squid/bot/catalogue/schematics/video.py:47
video-detected-inputs = Detected input positions

# squid/bot/catalogue/schematics/video.py:57
video-editor-title = Video recipe

# squid/bot/catalogue/schematics/video.py:48
video-no-candidates = No detected input positions are available.

# squid/bot/catalogue/schematics/video.py:76
video-orbit = Camera orbit in degrees

# squid/bot/catalogue/schematics/video.py:99
video-remove-activation = Remove activation

# squid/bot/catalogue/schematics/video.py:145
video-render = Render video

# squid/bot/catalogue/schematics/video.py:69
video-seconds = Duration in seconds

# squid/bot/catalogue/schematics/video.py:140
video-select-detected = Choose a detected input below to replace automatic activations.

# squid/bot/catalogue/schematics/video.py:60, squid/bot/catalogue/schematics/video.py:62
video-settings = Clip settings

# squid/bot/catalogue/schematics/video.py:65
video-simulate = Simulate the circuit

# squid/bot/catalogue/schematics/video.py:116
video-tick = Tick (20 ticks per second)

# squid/bot/catalogue/schematics/video.py:179
video-too-many-activations = A video can contain at most 16 activations.

# squid/bot/catalogue/schematics/video.py:155
video-use-input = Use this input

# squid/core/vocabulary.py:34
vocabulary-build-kind-door = Door

# squid/core/vocabulary.py:35
vocabulary-build-kind-entrance = Entrance

# squid/core/vocabulary.py:36
vocabulary-build-kind-extender = Piston extender

# squid/core/vocabulary.py:37
vocabulary-build-kind-utility = Utility

# squid/core/vocabulary.py:97
vocabulary-build-status-approved = Approved

# squid/core/vocabulary.py:96
vocabulary-build-status-pending = Pending

# squid/core/vocabulary.py:98
vocabulary-build-status-rejected = Rejected

# squid/core/vocabulary.py:105
vocabulary-credit-role-contributor = Contributor

# squid/core/vocabulary.py:102
vocabulary-credit-role-creator = Creator

# squid/core/vocabulary.py:103
vocabulary-credit-role-designer = Designer

# squid/core/vocabulary.py:104
vocabulary-credit-role-layout = Layout

# squid/core/vocabulary.py:26
vocabulary-criterion-fastest = Fastest

# squid/core/vocabulary.py:28
vocabulary-criterion-fastest-smallest = Fastest Smallest

# squid/core/vocabulary.py:25
vocabulary-criterion-first = First

# squid/core/vocabulary.py:29
vocabulary-criterion-frontier = Speed-Size Frontier

# squid/core/vocabulary.py:27
vocabulary-criterion-smallest = Smallest

# squid/core/vocabulary.py:30
vocabulary-criterion-smallest-fastest = Smallest Fastest

# squid/core/vocabulary.py:52
vocabulary-door-orientation-door = Door

# squid/core/vocabulary.py:53
vocabulary-door-orientation-skydoor = Skydoor

# squid/core/vocabulary.py:54
vocabulary-door-orientation-trapdoor = Trapdoor

# squid/core/vocabulary.py:60
vocabulary-extender-direction-downward = Downward

# squid/core/vocabulary.py:58
vocabulary-extender-direction-horizontal = Horizontal

# squid/core/vocabulary.py:59
vocabulary-extender-direction-upward = Upward

# squid/core/vocabulary.py:46
vocabulary-opening-shape-square = Square

# squid/core/vocabulary.py:48
vocabulary-opening-shape-tall = Tall

# squid/core/vocabulary.py:47
vocabulary-opening-shape-wide = Wide

# squid/core/vocabulary.py:71
vocabulary-pattern-group-door-block-arrangement = Door block arrangement

# squid/core/vocabulary.py:74
vocabulary-pattern-group-door-block-composition = Door block material

# squid/core/vocabulary.py:75
vocabulary-pattern-group-hallway-arrangement = Hallway shape

# squid/core/vocabulary.py:76
vocabulary-pattern-group-hallway-composition = Hallway material

# squid/core/vocabulary.py:77
vocabulary-pattern-group-modifier = Modifiers

# squid/core/vocabulary.py:85
vocabulary-record-fact-closing = Closing time

# squid/core/vocabulary.py:88
vocabulary-record-fact-closing-reset = Closing reset time

# squid/core/vocabulary.py:86
vocabulary-record-fact-closing-visible = Visible closing time

# squid/core/vocabulary.py:81
vocabulary-record-fact-completion = Completion date

# squid/core/vocabulary.py:90
vocabulary-record-fact-extension = Extension time

# squid/core/builds/form/manifest.py:876, squid/core/vocabulary.py:92
vocabulary-record-fact-extension-reset = Extension reset time

# squid/core/vocabulary.py:83
vocabulary-record-fact-opening = Opening time

# squid/core/vocabulary.py:87
vocabulary-record-fact-opening-reset = Opening reset time

# squid/core/vocabulary.py:84
vocabulary-record-fact-opening-visible = Visible opening time

# squid/core/vocabulary.py:89
vocabulary-record-fact-retraction = Retraction time

# squid/core/builds/form/manifest.py:881, squid/core/vocabulary.py:91
vocabulary-record-fact-retraction-reset = Retraction reset time

# squid/core/vocabulary.py:82
vocabulary-record-fact-volume = Volume

# squid/core/vocabulary.py:123
vocabulary-record-state-current = Current

# squid/core/vocabulary.py:124
vocabulary-record-state-retired = Retired

# squid/core/vocabulary.py:65
vocabulary-restriction-type-animated = Animation

# squid/core/vocabulary.py:66
vocabulary-restriction-type-component = Components

# squid/core/vocabulary.py:67
vocabulary-restriction-type-miscellaneous = Miscellaneous

# squid/core/vocabulary.py:64
vocabulary-restriction-type-wiring-placement = Wiring placement

# squid/core/vocabulary.py:118
vocabulary-search-build-kind-other = Other

# squid/core/vocabulary.py:157
vocabulary-search-field-created-at = Submitted

# squid/core/vocabulary.py:137
vocabulary-search-field-creator = Creator

# squid/core/vocabulary.py:141
vocabulary-search-field-criterion = Record criterion

# squid/core/vocabulary.py:150
vocabulary-search-field-depth = Depth

# squid/core/vocabulary.py:132
vocabulary-search-field-description = Description

# squid/core/vocabulary.py:231
vocabulary-search-field-description-closing-reset-time = Ticks after closing until the door accepts input again.

# squid/core/vocabulary.py:222
vocabulary-search-field-description-closing-time = Ticks from input until the door is closed.

# squid/core/vocabulary.py:215
vocabulary-search-field-description-completion-at = When the creators finished the build.

# squid/core/vocabulary.py:216
vocabulary-search-field-description-created-at = When the build was submitted.

# squid/core/vocabulary.py:182
vocabulary-search-field-description-creator = A credited creator's name or public creator ID.

# squid/core/vocabulary.py:186
vocabulary-search-field-description-criterion = What the record measures, such as fastest or smallest.

# squid/core/vocabulary.py:205
vocabulary-search-field-description-depth = The build's depth in blocks.

# squid/core/vocabulary.py:175
vocabulary-search-field-description-description = Words in the build's description.

# squid/core/vocabulary.py:208
vocabulary-search-field-description-door-depth = The depth of the doorway in blocks.

# squid/core/vocabulary.py:207
vocabulary-search-field-description-door-height = The height of the doorway in blocks.

# squid/core/vocabulary.py:206
vocabulary-search-field-description-door-width = The width of the doorway in blocks.

# squid/core/vocabulary.py:212
vocabulary-search-field-description-extender-length = How many blocks the extender reaches.

# squid/core/vocabulary.py:240
vocabulary-search-field-description-extension-reset-time = Ticks after extending until the extender accepts input again.

# squid/core/vocabulary.py:234
vocabulary-search-field-description-extension-time = Ticks from input until the extender is extended.

# squid/core/vocabulary.py:198
vocabulary-search-field-description-former-holder = The ID of a build that used to hold the record.

# squid/core/vocabulary.py:204
vocabulary-search-field-description-height = The build's height in blocks.

# squid/core/vocabulary.py:185
vocabulary-search-field-description-kind = What the build is: a door, entrance, extender or utility.

# squid/core/vocabulary.py:173
vocabulary-search-field-description-name = Words in the build's own name.

# squid/core/vocabulary.py:228
vocabulary-search-field-description-opening-reset-time = Ticks after opening until the door accepts input again.

# squid/core/vocabulary.py:218
vocabulary-search-field-description-opening-time = Ticks from input until the door is open.

# squid/core/vocabulary.py:209
vocabulary-search-field-description-orientation = How the door is placed, such as door, trapdoor or skydoor.

# squid/core/vocabulary.py:181
vocabulary-search-field-description-pattern = The door's opening pattern.

# squid/core/vocabulary.py:195
vocabulary-search-field-description-record-state = Whether a record is current or retired. Retired records only appear when asked for.

# squid/core/vocabulary.py:192
vocabulary-search-field-description-record-version = All time, a release ID, or an alias such as up_to_date.

# squid/core/vocabulary.py:177
vocabulary-search-field-description-restriction = A component or design restriction the build follows.

# squid/core/vocabulary.py:243
vocabulary-search-field-description-retraction-reset-time = Ticks after retracting until the extender accepts input again.

# squid/core/vocabulary.py:237
vocabulary-search-field-description-retraction-time = Ticks from input until the extender is retracted.

# squid/core/vocabulary.py:184
vocabulary-search-field-description-status = The build's review status.

# squid/core/vocabulary.py:174
vocabulary-search-field-description-subtitle = Words in the line shown under the title.

# squid/core/vocabulary.py:176
vocabulary-search-field-description-tag = A showcase tag on the build.

# squid/core/vocabulary.py:201
vocabulary-search-field-description-tied = The ID of a build that shares the record.

# squid/core/vocabulary.py:172
vocabulary-search-field-description-title = Words in the build or record title.

# squid/core/vocabulary.py:180
vocabulary-search-field-description-type = The build's type, such as flush or seamless.

# squid/core/vocabulary.py:217
vocabulary-search-field-description-updated-at = When the build was last changed.

# squid/core/vocabulary.py:183
vocabulary-search-field-description-version = A Minecraft version the build works in.

# squid/core/vocabulary.py:189
vocabulary-search-field-description-version-scope = Whether the record compares builds from every version or only those that work today.

# squid/core/vocabulary.py:225
vocabulary-search-field-description-visible-closing-time = Ticks from input until the door looks closed.

# squid/core/vocabulary.py:219
vocabulary-search-field-description-visible-opening-time = Ticks from input until the door looks open.

# squid/core/vocabulary.py:202
vocabulary-search-field-description-volume = The number of blocks in the build's bounding box.

# squid/core/vocabulary.py:203
vocabulary-search-field-description-width = The build's width in blocks.

# squid/core/vocabulary.py:153
vocabulary-search-field-door-depth = Door depth

# squid/core/vocabulary.py:152
vocabulary-search-field-door-height = Door height

# squid/core/vocabulary.py:151
vocabulary-search-field-door-width = Door width

# squid/core/vocabulary.py:155
vocabulary-search-field-extender-length = Extender length

# squid/core/vocabulary.py:145
vocabulary-search-field-former-holder = Former holder

# squid/core/vocabulary.py:149
vocabulary-search-field-height = Height

# squid/core/vocabulary.py:140
vocabulary-search-field-kind = Kind

# squid/core/vocabulary.py:130
vocabulary-search-field-name = Name

# squid/core/vocabulary.py:154
vocabulary-search-field-orientation = Orientation

# squid/core/vocabulary.py:136
vocabulary-search-field-pattern = Pattern

# squid/core/vocabulary.py:144
vocabulary-search-field-record-state = Record state

# squid/core/vocabulary.py:143
vocabulary-search-field-record-version = Record version

# squid/core/vocabulary.py:134
vocabulary-search-field-restriction = Restriction

# squid/core/vocabulary.py:139
vocabulary-search-field-status = Status

# squid/core/vocabulary.py:131
vocabulary-search-field-subtitle = Subtitle

# squid/core/vocabulary.py:133
vocabulary-search-field-tag = Tag

# squid/core/vocabulary.py:146
vocabulary-search-field-tied = Tied build

# squid/core/vocabulary.py:129
vocabulary-search-field-title = Title

# squid/core/vocabulary.py:135
vocabulary-search-field-type = Type

# squid/core/vocabulary.py:158
vocabulary-search-field-updated-at = Updated

# squid/core/vocabulary.py:138
vocabulary-search-field-version = Version

# squid/core/vocabulary.py:142
vocabulary-search-field-version-scope = Version scope

# squid/core/vocabulary.py:148
vocabulary-search-field-width = Width

# squid/core/vocabulary.py:111
vocabulary-submission-origin-cli = Command line

# squid/core/vocabulary.py:109
vocabulary-submission-origin-discord = Discord

# squid/core/vocabulary.py:113
vocabulary-submission-origin-fabric = Fabric mod

# squid/core/vocabulary.py:112
vocabulary-submission-origin-paper = Paper plugin

# squid/core/vocabulary.py:110
vocabulary-submission-origin-web = Website

# squid/core/vocabulary.py:41
vocabulary-version-scope-all-time = All time

# squid/core/vocabulary.py:42
vocabulary-version-scope-up-to-date = Current version

# squid/bot/submission/ui/sections.py:227
volume-action = Measure volume

# squid/bot/submission/ui/volume.py:83
volume-apply = Apply measurement

# squid/bot/submission/ui/volume.py:59
volume-closed = Closed wiring

# squid/bot/submission/ui/volume.py:26
volume-done = Check the dimensions in the editor.

# squid/bot/submission/ui/volume.py:62
volume-entities = Required entity bounds in decimal XYZ

# squid/bot/submission/ui/volume.py:30
volume-guide = Enter opposite block corners in one coordinate system, one box per line. For example, 0 0 0 4 2 1 spans 5 x 3 x 2 blocks.

# squid/bot/submission/ui/volume.py:61
volume-hallway = Hallway contents while open

# squid/bot/submission/ui/volume.py:40
volume-hitboxes = For entities, enter only required protrusions. Omit floating parts where a block could be placed.

# squid/bot/submission/ui/volume.py:97
volume-invalid = Enter six coordinates per line. Only entity bounds can use decimals and must span all three axes.

# squid/bot/submission/ui/volume.py:64
volume-measure = Enter bounds

# squid/bot/submission/ui/volume.py:60
volume-motion = Wiring during both movements

# squid/bot/submission/ui/volume.py:58
volume-open = Open wiring

# squid/bot/submission/ui/volume.py:52
volume-replace = Applying replaces dimensions and reported volume. Fractional spans show as approximate whole blocks.

# squid/bot/submission/ui/volume.py:49
volume-result = { $dimensions } · { $volume } cubic blocks

# squid/bot/submission/ui/volume.py:35
volume-rules = Exclude the frame and input. Omit door and surface blocks unless needed for the open hallway. Measure wiring outside the passage during both movements. Count contents inside it only while open.

# squid/bot/submission/ui/volume.py:28
volume-title = Measure cumulative volume

# squid/bot/voting/rendering.py:55
vote-card-anonymous-reactions = Your reaction is removed once counted. Use My vote to check or withdraw it.

# squid/bot/voting/rendering.py:78
vote-card-approved = Approved

# squid/bot/voting/controls.py:45, squid/bot/voting/controls.py:49
vote-card-choice-accept = accept

# squid/bot/voting/controls.py:53
vote-card-choice-delete = delete

# squid/bot/voting/controls.py:46, squid/bot/voting/controls.py:50
vote-card-choice-deny = deny

# squid/bot/voting/controls.py:54
vote-card-choice-keep = keep

# squid/bot/voting/rendering.py:230
vote-card-delete-question = Delete this log?

# squid/bot/voting/rendering.py:79
vote-card-denied = Denied

# squid/bot/voting/rendering.py:224
vote-card-log-content = **Log content**
    { $content }

# squid/bot/voting/rendering.py:236
vote-card-log-deleted = Log deleted by vote

# squid/bot/voting/rendering.py:240
vote-card-log-final-score = **Final score { $final_score }**

# squid/bot/voting/rendering.py:237
vote-card-log-kept = Log kept by vote

# squid/bot/voting/rendering.py:238
vote-card-log-no-decision = Deletion vote closed without a decision

# squid/bot/voting/rendering.py:170
vote-card-no = No

# squid/bot/voting/rendering.py:80, squid/bot/voting/rendering.py:81
vote-card-no-decision = Closed without a decision

# squid/bot/voting/rendering.py:352
vote-card-poll-closed = Poll closed — { $outcome }

# squid/bot/voting/rendering.py:281
vote-card-poll-counting = Voting paused · Counting votes

# squid/bot/voting/rendering.py:360
vote-card-poll-due = { $closed } Scheduled for { $due }.

# squid/bot/voting/rendering.py:345
vote-card-poll-empty = No votes

# squid/bot/voting/rendering.py:356
vote-card-poll-ended = Closed { $ended }.

# squid/bot/voting/rendering.py:275
vote-card-poll-paused = Voting paused · Awaiting review. Staff can use /poll-review with poll ID { $poll_id }.

# squid/bot/voting/rendering.py:290
vote-card-poll-reveal = Results are revealed when the poll closes. { $anonymous }

# squid/bot/voting/rendering.py:347
vote-card-poll-tie = Tie: { $nominees }

# squid/bot/voting/rendering.py:271
vote-card-poll-void = Poll voided.

# squid/bot/voting/rendering.py:293, squid/bot/voting/rendering.py:336
vote-card-poll-vote =
    React with an option's emoji to vote. { $how }
    Closes { $closes }.

# squid/bot/voting/rendering.py:311
vote-card-poll-vote-count =
    { $count ->
        [one] 1 vote
       *[other] { $count } votes
    }

# squid/bot/voting/rendering.py:331
vote-card-poll-voters-visible = Voters are shown by name.

# squid/bot/voting/rendering.py:320
vote-card-poll-weighted = **{ $weighted_score } weighted** · { $votes } · { $percent }

# squid/bot/voting/rendering.py:349
vote-card-poll-winner = Winner: { $winner }

# squid/bot/voting/rendering.py:89
vote-card-result = ### { $result_label } · final score { $final_score }

# squid/bot/voting/rendering.py:93
vote-card-review-heading =
    ### Review vote
    { $score }

# squid/bot/voting/rendering.py:86
vote-card-staff-result = ### { $result_label } by staff · score { $final_score }

# squid/bot/voting/rendering.py:95
vote-card-submission-link = [View submission]({ $submission_url })

# squid/bot/voting/rendering.py:211
vote-card-threshold-instructions = React with { $approve } to { $approve_verb } or { $deny } to { $deny_verb }. { $anonymous }

# squid/bot/voting/rendering.py:206
vote-card-threshold-score = **Score { $net }** · passes at { $pass_score }, fails at { $fail_score } · { $upvotes } { $approve_verb }, { $downvotes } { $deny_verb }

# squid/bot/voting/rendering.py:170
vote-card-yes = Yes

# squid/bot/voting/controls.py:68
vote-controls-mine = My vote

# squid/bot/voting/cog.py:354
vote-message-guild-mismatch = The message is not from this guild.

# squid/bot/voting/actors.py:25
vote-message-not-open = That message is not an open vote.

# squid/bot/voting/controls.py:124
vote-mine-cast = You voted { $emoji } **{ $choice }**.

# squid/bot/voting/controls.py:125
vote-mine-change = React with another option to change your vote.

# squid/bot/voting/controls.py:110
vote-mine-none = You have not voted on this. React to the card to vote.

# squid/bot/voting/controls.py:117
vote-mine-withdraw = Withdraw vote

# squid/bot/voting/controls.py:145, squid/bot/voting/controls.py:152
vote-mine-withdrawn = Your vote was withdrawn.

# squid/bot/voting/actors.py:30
vote-option-unavailable = That option is not available on this vote.

# squid/bot/voting/actors.py:32
vote-poll-action-permission-denied = Only the poll creator or staff can do that.

# squid/bot/settings/vote_emoji_editor.py:82
vote-row-add = Add emoji

# squid/bot/settings/vote_emoji_editor.py:52
vote-row-approve = Approve

# squid/bot/settings/vote_emoji_editor.py:49
vote-row-choice = Choice

# squid/bot/settings/vote_emoji_editor.py:53
vote-row-deny = Deny

# squid/bot/settings/vote_emoji_editor.py:68
vote-row-edit = Edit

# squid/bot/settings/vote_emoji_editor.py:31
vote-row-emoji = Emoji

# squid/bot/settings/vote_emoji_editor.py:97
vote-row-emoji-unavailable = That custom emoji is inaccessible.

# squid/bot/settings/vote_emoji_editor.py:40
vote-row-label = Option label

# squid/bot/settings/vote_emoji_editor.py:73
vote-row-remove = Remove

# squid/bot/settings/vote_emoji_editor.py:57
vote-row-title = Vote emoji

# squid/bot/settings/vote_emoji_editor.py:85
vote-rows-cancel = Cancel

# squid/bot/settings/vote_emoji_editor.py:84
vote-rows-save = Save emojis

# squid/bot/settings/vote_emoji_editor.py:62
vote-rows-title = Vote emojis

# squid/bot/voting/actors.py:31
vote-server-mismatch = That vote belongs to a different server.

# squid/core/voting/errors.py:11
voting-session-not-found-title = Vote session not found

# squid/core/voting/errors.py:26
voting-vote-configuration-invalid = Vote configuration is invalid.

# squid/core/voting/errors.py:10
voting-vote-session-not-found = Vote session not found.

# squid/bot/welcome_relay_cog.py:80
welcome-relay-greeting = Welcome, { $member }!

# squid/bot/chrome.py:120
widgets-agreement-participant = { $mark } { $display }

# squid/bot/chrome.py:124
widgets-collection-too-few =
    { NUMBER($minimum) ->
        [one] Add at least { NUMBER($minimum) } entry.
       *[other] Add at least { NUMBER($minimum) } entries.
    }

# squid/bot/chrome.py:135
widgets-collection-too-many =
    { NUMBER($maximum) ->
        [one] Keep no more than { NUMBER($maximum) } entry.
       *[other] Keep no more than { NUMBER($maximum) } entries.
    }

# squid/bot/chrome.py:192
widgets-multi-choice-empty = No available options.

# squid/bot/chrome.py:172
widgets-multi-choice-exclusive = { $group_label } cannot be combined with an exclusive group.

# squid/bot/chrome.py:191
widgets-multi-choice-limit = Selection limit reached in another group.

# squid/bot/chrome.py:193
widgets-multi-choice-options = Options

# squid/bot/chrome.py:183
widgets-multi-choice-select-options = Select options

# squid/bot/chrome.py:146
widgets-multi-choice-selected = { NUMBER($count) } selected

# squid/bot/chrome.py:150
widgets-multi-choice-too-few =
    { NUMBER($minimum) ->
        [one] Select at least { NUMBER($minimum) } option.
       *[other] Select at least { NUMBER($minimum) } options.
    }

# squid/bot/chrome.py:161
widgets-multi-choice-too-many =
    { NUMBER($maximum) ->
        [one] Select no more than { NUMBER($maximum) } option.
       *[other] Select no more than { NUMBER($maximum) } options.
    }

# squid/bot/chrome.py:186
widgets-multi-choice-unavailable = One or more selected options are no longer available.
