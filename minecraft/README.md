# Redstone Squid Minecraft clients

This workspace contains the shared submission client and its Paper and Fabric
adapters. Commands use Brigadier, and the backend validates and stores submitted
schematics while preserving their original bytes.

## Building

The build needs JDK 25. With [mise](https://mise.jdx.dev/), run `mise install` in this directory, then
`./gradlew build`. Without mise, install any JDK 25 and Gradle will find it; it does not download one.

## Modules

- `protocol`: bounded JSON parsing and versioned form, draft, and device-auth
  DTOs.
- `schematic-snapshot`: capture values, selection/budget validation, and a
  deterministic write-only Sponge Schematic v3 encoder.
- `core`: platform-neutral submission services and the shared Brigadier tree.
- `platform:paper`: a Paper 26.1.2 plugin entrypoint using lifecycle command
  registration.
- `platform:fabric-common`: version-independent client submission routing.
- `platform:fabric-26_1`: the Fabric 26.1.2 entrypoint and first version adapter.

The shared core now contains a real JDK HTTP transport, Paper installation and
player authorization, Fabric S256 PKCE authorization, and synchronized-draft
operations. The transport accepts a base URI ending at the backend's `/v1/`
prefix, refuses plaintext remote HTTP, never follows redirects, applies bounded
timeouts/body sizes, and requires `no-store` on successful auth responses.

Secret persistence is deliberately a port instead of a plaintext config file.
Both entrypoints use a bounded ephemeral store for player grants, pending device
codes, and Fabric PKCE verifiers; everything is lost on restart. Paper reads its
installation ID and secret only from an environment variable or JVM system
property and keeps them in memory. An audited OS-vault adapter remains required
before either platform may persist credentials.

The platform entrypoints wire `/squid link`, bounded server-side draft discovery,
category draft creation/resume, status, cancellation, and manifest-aware `set`/`unset`
edits. Device polling runs off the game thread, and results return to the game
thread.

## Runtime configuration

The clients refuse to construct a transport unless both public endpoints are
explicit, absolute HTTPS URLs. The API base must end in `/v1/`. A backend-provided
`verification_uri_complete` is shown first, then `verification_uri`, with the
configured approval URI serving only as the compatibility fallback.

| Purpose | JVM system property | Environment variable |
| --- | --- | --- |
| API base | `redstonesquid.apiBaseUri` | `SQUID_MINECRAFT_API_BASE_URI` |
| Public approval page | `redstonesquid.approvalUri` | `SQUID_MINECRAFT_APPROVAL_URI` |
| Paper installation ID | `redstonesquid.installationId` | `SQUID_MINECRAFT_INSTALLATION_ID` |
| Paper installation secret | *(not accepted)* | `SQUID_MINECRAFT_INSTALLATION_SECRET` |

System properties take precedence where offered. The Paper secret is
environment-only because JVM `-D` arguments are commonly exposed by process
listings and start scripts. Do not put it in `plugin.yml`, a checked-in server
configuration, command arguments, or process logs. Fabric does not use the two
Paper-only settings.

Available synchronized-draft commands are:

- `/squid link`
- `/squid submit`, `/squid submit <category>`, and `/squid submit <draft-id>`
- `/squid set <field> <value>` and `/squid unset <field>`
- `/squid status` and `/squid cancel`

List values use comma-separated stable values. Durations require an explicit
unit such as `20t`, `10rt`, or `1.5s`. Use `/squid set compatibility Bedrock`
to select an edition with no known release. For multiple editions or ranges, use
`/squid set compatibility Java 1.20.0..1.20.4, !1.20.1; Bedrock 1.20.0+`.

`/squid submit` reads at most ten compact active-draft summaries from the backend.
It resumes a sole compatible editable draft, lists multiple drafts without guessing,
and accepts a full draft UUID for an unambiguous choice. Category submission resumes
the only active draft in that category or creates a new one when none exists. Creation
retries first reconcile the authoritative list, then reuse the exact request body and
idempotency key only while the original grant and 24-hour replay window remain valid.
This recovers draft sessions after restart once the player links again; credential
persistence still requires the planned OS-vault adapter.

## Schematic uploads

Open a draft with `/squid submit` before uploading.

- **Paper.** Stand at one corner and run `/squid select`. Stand at the opposite
  corner and run `/squid pos2`. Use `/squid pos1` to move the first corner and
  `/squid selection` to check the size. `/squid upload` captures both corners and
  everything between them as a Java structure `.nbt`. The region must be in the
  player's current world, with all chunks loaded, at most 512 blocks per axis,
  and at most 262,144 blocks total. The capture includes entities and block
  entity data as saved by Paper's structure API.
- **Fabric.** Save the area in Litematica, then run `/squid upload My Build.litematic`.
  Give the filename, including the extension, directly inside this instance's
  `schematics` folder. For a custom Litematica directory or subfolder, copy the
  export into the instance's `schematics` folder or attach it on the web.

Uploads have a 16 MiB limit. The game reports the backend's validation result
when available. Use the web draft to choose the primary schematic, remove
attachments, or finalize the submission.

## Build

Install JDK 25, then run:

```shell
./gradlew check
./gradlew assemble
```

Dependency versions are centralized in `gradle/libs.versions.toml`, Gradle
dependency locking is enabled for every module, and dependency verification is
strict. When intentionally changing dependencies, regenerate both lockfiles and
verification metadata and review their diff.

Paper's runnable shaded JAR is produced in `platform/paper/build/libs`. The
Fabric JAR is produced in `platform/fabric-26_1/build/libs` and requires Fabric
Loader, Fabric API, and Fabric Language Kotlin at runtime.

## Safety invariants

- The standalone snapshot module limits selections to 512 blocks on an axis
  and 20 million cells. Its Sponge v3 writer preserves supplied block and entity
  NBT and produces identical bytes for identical snapshots.
- Paper draft calls send both the installation credential and the short-lived
  player bearer; Fabric sends only its PKCE-issued player bearer. Draft origin is
  derived from that authenticated session, and client APIs never accept account
  IDs.

## Global runtime settings

After `/squid link`, global administrators can use `/squid settings` to read settings,
`/squid settings welcome_forward_chance` to inspect one, and
`/squid settings welcome_forward_chance 0.25` to change it. Values use JSON syntax;
quote Discord IDs, for example `/squid settings welcome_channel_id "1356094722531393680"`.
The API checks the linked account's global permissions and records its internal account ID.
Minecraft operator status and Paper installation credentials alone do not grant this authority.
