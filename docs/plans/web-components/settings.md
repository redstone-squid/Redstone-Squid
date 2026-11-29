# Settings

The account area of the website. It replaces the single `/settings` page and screens A2–A4 and
A7–A9 in [screens.md](screens.md).

## Why redesign

`/settings` was one page of unrelated forms: the title convention, Discord indexing, and credit
claims. The API already has about 25 account endpoints without a web screen. These cover the
profile, identities, merges, browser sessions, CLI devices, Minecraft grants, Paper servers,
notifications, export, and deletion. More are planned: per-event notification channels, email,
web push, more sign-in providers, API tokens, and webhooks. One page cannot hold all of that,
and neither can a row of tabs. The area needs a structure that can grow to 20 pages without
reorganizing what already exists.

## Principles

- **One page per thing the user manages.** A page is named after a noun, such as Profile,
  Connections, or Servers, and never after a mechanism like "Discord settings". When a page grows
  a second unrelated list, split it.
- **A setting lives next to what it changes.** An identity's "Show on profile" switch belongs on
  the identity's row, and Discord indexing belongs on the Discord connection. No page collects
  privacy switches from other pages.
- **The registry is the map.** The sidebar, the overview, the command palette, and the route
  tests all read `features/settings/sections.ts`. Adding a page takes one registry entry and one
  route file.
- **Every page works without JavaScript.** Forms post to their own page and redirect back
  (303). Islands improve the page: instant switches, in-place rows, and dialogs. Destructive
  actions fall back to a confirmation page.
- **Device settings are labeled.** Theme, contrast, and language are stored in cookies, not on the
  account. Wherever they appear, they are labeled "On this device".

## Map

| Group    | Page             | Route                     | Holds                                                                                                     |
| -------- | ---------------- | ------------------------- | --------------------------------------------------------------------------------------------------------- |
|          | Overview         | `/settings`               | Every page as a card with a description. Later, a status line for each card, such as "DMs paused".       |
| Profile  | Profile          | `/settings/profile`       | Display name, pronouns, bio, links, avatar, "Hide my profile", and a link to the public page.             |
|          | Credits          | `/settings/credits`       | Credit claims and their status. Later, the creator names linked to the account and contested names.      |
| Site     | Preferences      | `/settings/preferences`   | Title convention. Later: language, theme, and contrast ("On this device"), and the default record scope.  |
|          | Notifications    | `/settings/notifications` | Delivery channels (inbox and Discord DMs, later email and push), and what the user follows.               |
| Access   | Connections      | `/settings/connections`   | Discord, Java, and Bedrock identities, including visibility, linking, unlinking, and merges. Discord indexing. |
|          | Sign-ins         | `/settings/security`      | Browser sessions. Later: sign-in providers, passkeys, and a security activity log.                        |
|          | Apps and devices | `/settings/apps`          | CLI devices and Minecraft grants (the Fabric mod and Paper servers acting for the user). Later: API tokens. |
|          | Servers          | `/settings/servers`       | Paper server installations: add, profile, rotate, and revoke. Shown to everyone; the empty state explains the plugin. |
| Account  | Account          | `/settings/account`       | Account ID and creation date, merging with a code, data export, and deletion.                             |

The groups follow what the user is doing: deciding what others see (Profile), changing how
the site behaves for them (Site), controlling who and what can act as them (Access), and
managing the account itself (Account).

### Where future features go

| Feature                                   | Home                                                          |
| ----------------------------------------- | ------------------------------------------------------------- |
| Email address, web push                   | Notifications channels. A verified email is also listed in Connections. |
| Google or another sign-in provider        | Connections lists the identity; Sign-ins lists the provider.  |
| Passkeys, two-factor                      | Sign-ins                                                      |
| API tokens, webhooks, OAuth apps          | Apps and devices, until it holds more than three lists; then a Developer page in Access. |
| Per-event notification choices            | Notifications, as an event-by-channel table                   |
| Blocked users, who may share drafts       | A new Privacy page in Profile                                 |
| Discord guild configuration               | The admin area, not here                                      |
| Units, time zone, date format             | Preferences                                                   |

## Shell

`SettingsLayout.astro` wraps every page except the overview. It calls `requireSession`, then
renders:

- Breadcrumbs: "Settings / Page".
- A `PageHeader` with the page title and an optional description.
- A `SplitLayout` with a sticky, grouped `NavList` built from the registry. Below the
  `@3xl` breakpoint, the nav collapses into a sheet opened by a "Settings menu" button. The sheet
  is a native popover, so it needs no JavaScript.

The overview at `/settings` does not show the sidebar because its card grid is the navigation.
On phones it serves as the list in a list-and-detail pattern, and the breadcrumb on every page
links back to it. A row of tabs would stop working at about six items; this pattern does not.

The header's account menu still links to `/settings`, and sign-out stays in that menu.
Signed-in visitors also see one command palette entry per settings page.

### Registry

`SETTINGS_GROUPS` in `features/settings/sections.ts` lists the groups in order. Each section
has an `id`, which is also its route segment, plus an icon, a label, and a description.
`SettingsLayout` uses the route to find which section is current, so a page passes nothing.
A unit test checks that the registry and the route files under `src/pages/settings/` match.

When the first page appears that only some visitors can use, add a `visible(session)`
predicate to its entry. Do not add one before then.

## Page anatomy and saving

A page is a stack of `Section`s. Each section saves on its own using one of four patterns.
Choose the pattern by what the change does:

| Pattern       | Use for                                                       | Without JS                     | With JS                                              |
| ------------- | ------------------------------------------------------------- | ------------------------------ | ---------------------------------------------------- |
| Instant       | Independent switches, such as DMs, identity visibility, or indexing | Form with a Save button        | `SettingsList` + `Switch`, saved per row with `SaveStatus` |
| Form          | Related fields that make sense together, such as a profile    | Form with a Save button        | Same form, plus a dirty-state guard and inline errors |
| Confirm       | Revoking, unlinking, rotating, or deleting                    | A `?confirm=<id>` page state   | `ConfirmDialog`, with typed text when the change cannot be undone |
| One-time secret | New server secrets                                          | The POST response renders it   | `OneTimeSecret`                                      |

Each form posts an `intent` field that names its action. The page handles the POST and then
redirects to `<page>#<section>`.

Every write sends the resource's ETag as `If-Match`. On a 412, the page reloads the current
values and shows a notice that the setting changed somewhere else.

Actions that need a recent sign-in send the user to `/sign-in?reauth=1&redirect_to=<page>`.
These actions are merging, deleting, and unlinking the last identity of a provider.
`SessionSnapshot.signed_in_at` lets the page show the warning before the user starts.

## Admin

Site administration (`/admin/*`: runtime settings, permissions, versions, error reports, and
later guild settings) is a separate area. It uses the same shell with its own registry and
groups. It does not share the user's sidebar: one person's preferences and the site's
configuration are different audiences. When the session has an `admin.*` permission, the
settings sidebar ends with a link to it.

## Phases

1. **Shell.** Registry, layout, overview, and palette entries. The existing settings move to
   their pages: the title convention to Preferences, indexing to Connections, and claims to
   Credits. The other pages render the rebuilding placeholder inside the shell.
2. **Read-only lists.** Connections, Sign-ins, and Apps and devices, all of whose APIs exist,
   with their revoke and sign-out confirmations.
3. **Profile and Notifications.** The profile form with ETags, and the notification
   preferences and follows.
4. **Servers and Account.** Installations with one-time secrets; then export, merge, and
   deletion, with re-authentication.
5. **Linking flows.** Linking another Discord account or a Java account from Connections, with the
   merge preview when the identity belongs to another account.

## API gaps

- Notification preferences are only `web_enabled` and `dm_enabled`. Per-event choices need a
  matrix of kinds and channels.
- Language, theme, and contrast exist only as cookies. Saving them on the account would make them
  follow the user between devices.
- The overview's status lines would each need a call per page. One `GET /v1/accounts/me/summary`
  could replace those calls when the overview gets status lines.
