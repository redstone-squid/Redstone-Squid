package com.redstonesquid.minecraft.core.submission

import com.redstonesquid.minecraft.core.auth.AuthorizedPlayer
import com.redstonesquid.minecraft.core.auth.ExpiredMinecraftGrantException
import com.redstonesquid.minecraft.core.auth.MinecraftDeviceAuthorizationClient
import com.redstonesquid.minecraft.core.auth.MinecraftSecretStore
import com.redstonesquid.minecraft.core.auth.MissingMinecraftCredentialException
import com.redstonesquid.minecraft.core.auth.PaperInstallationKey
import com.redstonesquid.minecraft.core.auth.PendingFabricAuthorization
import com.redstonesquid.minecraft.core.auth.PendingPaperAuthorization
import com.redstonesquid.minecraft.core.auth.PendingPlayerAuthorization
import com.redstonesquid.minecraft.core.auth.PlayerGrantKey
import com.redstonesquid.minecraft.core.command.SquidSuggestion
import com.redstonesquid.minecraft.core.command.SuggestionSlot
import com.redstonesquid.minecraft.core.http.BackendApiException
import com.redstonesquid.minecraft.core.http.BackendProtocolException
import com.redstonesquid.minecraft.core.http.BackendTransport
import com.redstonesquid.minecraft.core.http.BackendTransportException
import com.redstonesquid.minecraft.core.settings.RuntimeSettingsClient
import com.redstonesquid.minecraft.protocol.ClientCapabilities
import com.redstonesquid.minecraft.protocol.CURRENT_PROTOCOL_VERSION
import com.redstonesquid.minecraft.protocol.DraftListResponse
import com.redstonesquid.minecraft.protocol.DraftSchematicResponse
import com.redstonesquid.minecraft.protocol.DraftSchematicState
import com.redstonesquid.minecraft.protocol.DraftSummary
import com.redstonesquid.minecraft.protocol.FormCapabilityNegotiator
import com.redstonesquid.minecraft.protocol.FormField
import com.redstonesquid.minecraft.protocol.FormManifest
import com.redstonesquid.minecraft.protocol.MinecraftOrigin
import com.redstonesquid.minecraft.protocol.StoredDraft
import java.net.URI
import java.time.Clock
import java.util.UUID
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CompletionException
import java.util.concurrent.Executor
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.Semaphore
import java.util.concurrent.TimeUnit
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.JsonElement

/**
 * Connects in-game commands to account linking and backend submission drafts.
 *
 * Players link their account through browser approval, then use `/squid submit` to create or resume
 * a draft and `set`/`unset` to save individual answers. Each bounded in-memory player session caches
 * the selected draft and its form; the backend retains the draft across client restarts.
 * Use `/squid upload` to attach a schematic to the open draft.
 *
 * Invoke commands and suggestions on the platform's game thread, and provide a callback executor
 * that returns asynchronous results to that thread. Immediate notifications run on the caller's
 * thread. The workflow owns its scheduler, including one supplied by the caller; [close] stops it.
 */
public class MinecraftSubmissionWorkflow(
    private val origin: MinecraftOrigin,
    private val transport: BackendTransport,
    private val secretStore: MinecraftSecretStore,
    private val approvalFallbackUri: URI,
    private val callbackExecutor: Executor,
    private val paperInstallationKey: PaperInstallationKey? = null,
    private val clock: Clock = Clock.systemUTC(),
    private val scheduler: ScheduledExecutorService = daemonScheduler(),
    private val maxPlayerSessions: Int = 1_024,
) : AutoCloseable {
    private val authorization = MinecraftDeviceAuthorizationClient(transport, secretStore, clock)
    private val sessions = LinkedHashMap<UUID, PlayerSession>()
    private val instanceId = UUID.randomUUID().toString()
    private val schematicWorker = Executors.newSingleThreadExecutor(
        Thread.ofPlatform().daemon().name("redstone-squid-schematic").factory(),
    )
    private val schematicSlots = Semaphore(2)

    init {
        require(approvalFallbackUri.scheme.equals("https", ignoreCase = true) && approvalFallbackUri.host != null) {
            "approval fallback URI must use HTTPS"
        }
        require((origin == MinecraftOrigin.PAPER) == (paperInstallationKey != null)) {
            "Paper workflows require an installation key and Fabric workflows must not have one"
        }
        require(maxPlayerSessions in 1..100_000) { "max player sessions is outside the supported range" }
    }

    /** The backend checks global-administrator permissions, independently of Minecraft operator status. */
    public fun settings(playerId: UUID, name: String?, value: String?, notify: (String) -> Unit) {
        if (!requireGrant(playerId, notify)) return
        val future = runCatching {
            RuntimeSettingsClient(transport, secretStore, grantKey(playerId), paperInstallationKey, clock)
                .request(name, value)
        }.getOrElse { error ->
            notify(if (error is IllegalArgumentException) "Use /squid settings [name] [JSON value]. Quote Discord IDs." else safeFailure(error))
            return
        }
        future.whenComplete { settings, failure ->
            dispatch {
                if (failure != null) {
                    notify(safeFailure(failure))
                } else {
                    val visible = checkNotNull(settings).filterKeys { name == null || it == name }
                    if (visible.isEmpty()) notify("Unknown runtime setting.")
                    visible.forEach { (key, entry) -> notify("$key: $entry") }
                }
            }
        }
    }

    public fun link(playerId: UUID, notify: (String) -> Unit) {
        val session = session(playerId, notify) ?: return
        synchronized(session) {
            if (session.linking || session.pendingAuthorization != null) {
                notify("Redstone Squid linking is already waiting for approval. Use /squid status for details.")
                return
            }
            session.linking = true
        }
        val future = runCatching {
            when (origin) {
                MinecraftOrigin.PAPER -> authorization.beginPaper(playerId, checkNotNull(paperInstallationKey))
                MinecraftOrigin.FABRIC -> authorization.beginFabric(playerId)
            }
        }.getOrElse { error ->
            synchronized(session) { session.linking = false }
            removeIfIdle(playerId, session)
            notify(safeFailure(error))
            return
        }
        future.whenComplete { pending, failure ->
            dispatch {
                if (failure != null) {
                    synchronized(session) { session.linking = false }
                    removeIfIdle(playerId, session)
                    notify(safeFailure(failure))
                    return@dispatch
                }
                val authorization = checkNotNull(pending)
                synchronized(session) {
                    session.linking = false
                    session.pendingAuthorization = authorization
                }
                val verification = authorization.verificationUriComplete
                    ?: authorization.verificationUri
                    ?: approvalFallbackUri.toString()
                notify("Authorize Redstone Squid at $verification")
                notify("Enter code ${authorization.userCode}. It expires at ${authorization.expiresAt}.")
                schedulePoll(playerId, session, authorization, notify, authorization.pollingIntervalSeconds.toLong())
            }
        }
    }

    /**
     * Discovers drafts, resumes a matching ID or category, or creates a draft for an unused category.
     * With no target, resumes the sole editable draft or lists the available drafts and categories.
     */
    public fun submit(playerId: UUID, locale: String, target: String?, notify: (String) -> Unit) {
        val session = session(playerId, notify) ?: return
        if (!requireGrant(playerId, notify)) {
            removeIfIdle(playerId, session)
            return
        }
        synchronized(session) {
            if (session.busy) {
                notify("A Redstone Squid draft operation is already in progress.")
                return
            }
            session.busy = true
        }
        val client = draftClient(playerId, locale)
        val discovery = runCatching {
            client.currentForm().thenCombine(client.listDrafts()) { manifest, drafts -> manifest to drafts }
        }.getOrElse { error ->
            synchronized(session) { session.busy = false }
            removeIfIdle(playerId, session)
            notify(safeFailure(error))
            return
        }
        discovery.whenComplete { result, failure ->
            dispatch {
                if (failure != null) {
                    synchronized(session) { session.busy = false }
                    removeIfIdle(playerId, session)
                    notify(safeFailure(failure))
                    return@dispatch
                }
                val (manifest, drafts) = checkNotNull(result)
                continueSubmit(playerId, session, client, manifest, drafts, target, notify)
            }
        }
    }

    /** Reports cached authorization and draft state without contacting the backend. */
    public fun status(playerId: UUID, notify: (String) -> Unit) {
        val session = synchronized(sessions) { sessions[playerId] }
        val key = runCatching { grantKey(playerId) }.getOrNull()
        val grant = key?.let(secretStore::loadPlayerGrant)
        if (grant?.isUsable(clock.instant()) == true) {
            notify("Redstone Squid account linked until ${grant.expiresAt}.")
        } else {
            notify("Redstone Squid account is not linked. Use /squid link.")
        }
        if (session == null) {
            notify("No synchronized draft is active on this client.")
            return
        }
        synchronized(session) {
            session.pendingAuthorization?.let {
                notify("Authorization code ${it.userCode} is waiting for approval until ${it.expiresAt}.")
            }
            session.pendingCreate?.let {
                notify("Draft creation for '${it.category}' is awaiting confirmation; /squid submit will retry it.")
            }
            val draft = session.draft
            if (draft == null) {
                notify("No synchronized draft is active on this client.")
            } else {
                val missing = session.manifest?.let { missingRequiredFields(it, draft) }.orEmpty()
                val suffix = if (missing.isEmpty()) {
                    "No required field is visibly missing."
                } else {
                    "Missing required fields: ${missing.take(8).joinToString()}${if (missing.size > 8) ", …" else ""}."
                }
                notify(
                    "Draft ${draft.id}: ${draft.category}, revision ${draft.revision}, " +
                        "${draft.answers.size} answers. $suffix",
                )
            }
        }
    }

    /** Deletes the active synchronized draft from the backend. It does not cancel account linking. */
    public fun cancel(playerId: UUID, locale: String, notify: (String) -> Unit) {
        val session = synchronized(sessions) { sessions[playerId] }
        if (session == null) {
            notify("No synchronized draft is active on this client.")
            return
        }
        val draft = synchronized(session) {
            if (session.busy) {
                notify("A Redstone Squid draft operation is already in progress.")
                return
            }
            val current = session.draft
            if (current == null) {
                notify("No synchronized draft is active on this client.")
                return
            }
            session.busy = true
            current
        }
        // An expired grant throws before the request is sent.
        val deletion = runCatching { draftClient(playerId, locale).deleteDraft(UUID.fromString(draft.id)) }
            .getOrElse { error -> CompletableFuture.failedFuture(error) }
        deletion.whenComplete { _, error ->
            // The draft may already be gone if an earlier deletion lost its response.
            val failure = error?.takeUnless { (unwrap(it) as? BackendApiException)?.statusCode == 404 }
            dispatch {
                synchronized(session) {
                    session.busy = false
                    if (failure == null && session.draft?.id == draft.id) {
                        session.draft = null
                        session.manifest = null
                    }
                }
                if (failure == null) {
                    removeIfIdle(playerId, session)
                }
                notify(if (failure == null) "Synchronized draft deleted." else safeFailure(failure))
            }
        }
    }

    public fun setField(
        playerId: UUID,
        locale: String,
        fieldId: String,
        rawValue: String,
        notify: (String) -> Unit,
    ) {
        mutateField(playerId, locale, fieldId, rawValue, notify)
    }

    public fun unsetField(playerId: UUID, locale: String, fieldId: String, notify: (String) -> Unit) {
        mutateField(playerId, locale, fieldId, null, notify)
    }

    /** Runs [prepare] on the game thread after checking the active draft and upload capacity. */
    public fun uploadSchematic(
        playerId: UUID,
        locale: String,
        notify: (String) -> Unit,
        prepare: () -> SchematicExport,
    ) {
        if (!requireGrant(playerId, notify)) return
        val session = synchronized(sessions) { sessions[playerId] }
        val draft = session?.draft
        if (session == null || draft == null || draft.status !in EDITABLE_DRAFT_STATUSES) {
            notify("Open an editable draft with /squid submit first.")
            return
        }
        val client = draftClient(playerId, locale)
        synchronized(session) {
            if (session.busy) {
                notify("A Redstone Squid draft operation is already in progress.")
                return
            }
            if (!schematicSlots.tryAcquire()) {
                notify("Redstone Squid is already handling two schematic uploads. Try again shortly.")
                return
            }
            session.busy = true
        }
        val draftId = UUID.fromString(draft.id)
        val uploadId = UUID.randomUUID()
        val prepared = runCatching { CompletableFuture.supplyAsync(prepare()::read, schematicWorker) }
            .getOrElse { error -> CompletableFuture.failedFuture(error) }
        val upload = prepared.thenCompose { file ->
            check(!scheduler.isShutdown)
            sendSchematicAndRefreshDraft(client, draftId, uploadId, file)
        }

        upload.whenComplete { result, failure ->
            schematicSlots.release()
            dispatch {
                if (scheduler.isShutdown) return@dispatch
                if (failure != null) {
                    finishSubmit(playerId, session)
                    notify(safeFailure(failure))
                    return@dispatch
                }
                val (source, refreshed, uploadFailure) = checkNotNull(result)
                if (refreshed != null && refreshed.schemaId == draft.schemaId &&
                    refreshed.schemaRevision == draft.schemaRevision && refreshed.category == draft.category &&
                    refreshed.status in EDITABLE_DRAFT_STATUSES
                ) {
                    synchronized(session) { session.draft = refreshed }
                } else {
                    clearCurrentDraft(session, draft.id)
                    notify("Use /squid submit to reopen the draft before editing it again.")
                }
                finishSubmit(playerId, session)
                if (uploadFailure != null) notify(safeFailure(uploadFailure))
                else reportSchematic(client, draftId, checkNotNull(source), notify)
            }
        }
    }

    /**
     * Offers the current draft ID, fields, and inline choices from this player's cached session.
     * Brigadier requests these as the player types on the game thread, so suggestions use only
     * cached state and never fetch options. Returns no candidates without an active session.
     */
    public fun suggestions(playerId: UUID, slot: SuggestionSlot, field: String?): List<SquidSuggestion> {
        val session = synchronized(sessions) { sessions[playerId] } ?: return emptyList()
        val manifest = session.manifest
        val draft = session.draft
        return when (slot) {
            SuggestionSlot.SUBMIT_TARGET -> draft?.let { listOf(SquidSuggestion(it.id, it.category)) }.orEmpty()
            SuggestionSlot.SET_FIELD -> settableFields(manifest, draft)
            SuggestionSlot.UNSET_FIELD ->
                // Only what the draft actually answers: unsetting anything else is a no-op.
                draft?.answers?.keys?.map { SquidSuggestion(it) }.orEmpty()
            SuggestionSlot.SET_VALUE -> fieldValues(manifest, draft, field)
        }
    }

    private fun settableFields(manifest: FormManifest?, draft: StoredDraft?): List<SquidSuggestion> {
        if (manifest == null || draft == null) return emptyList()
        return manifest.fieldsFor(draft.category, origin.wireValue)
            .filter { visible(it, draft.answers) }
            .map { field ->
                val required = if (field.required && field.id !in draft.answers) "required" else field.valueKind
                SquidSuggestion(field.id, "${field.label} ($required)")
            }
    }

    private fun fieldValues(manifest: FormManifest?, draft: StoredDraft?, fieldId: String?): List<SquidSuggestion> {
        if (manifest == null || draft == null || fieldId == null) return emptyList()
        val field = manifest.fieldsFor(draft.category, origin.wireValue).singleOrNull { it.id == fieldId }
            ?: return emptyList()
        // Dynamic option sources need a network request, which would block game-thread completion.
        return field.options.map { SquidSuggestion(it.value, it.label) }
    }

    /**
     * Stops scheduled work and drops cached sessions. In-flight HTTP requests and queued callbacks
     * may still complete; this does not clear the supplied credential store. Stop issuing commands first.
     */
    override fun close() {
        scheduler.shutdownNow()
        schematicWorker.shutdownNow()
        synchronized(sessions) { sessions.clear() }
    }

    private fun sendSchematicAndRefreshDraft(
        client: SubmissionDraftClient,
        draftId: UUID,
        uploadId: UUID,
        file: SchematicFile,
    ): CompletableFuture<SchematicUploadResult> = sendSchematic(client, draftId, uploadId, file)
        .handle { source, failure ->
            // Reserving the upload advances the draft revision even if storing the bytes fails.
            val refresh = runCatching { client.getDraft(draftId) }
                .getOrElse { error -> CompletableFuture.failedFuture(error) }
            refresh.handle { refreshed, _ -> SchematicUploadResult(source, refreshed, failure) }
        }.thenCompose { it }

    private fun sendSchematic(
        client: SubmissionDraftClient,
        draftId: UUID,
        uploadId: UUID,
        file: SchematicFile,
        attempt: Int = 1,
    ): CompletableFuture<DraftSchematicResponse> = client.uploadSchematic(draftId, uploadId, file.filename, file.bytes)
        .exceptionallyCompose { failure ->
            val cause = unwrap(failure)
            val retryable = when (cause) {
                is BackendApiException -> cause.statusCode in 500..599
                is BackendTransportException -> cause !is BackendProtocolException
                else -> false
            }
            if (!retryable || attempt >= 3 || scheduler.isShutdown) {
                CompletableFuture.failedFuture(failure)
            } else {
                CompletableFuture.runAsync({}, CompletableFuture.delayedExecutor(1, TimeUnit.SECONDS, scheduler))
                    .thenCompose { sendSchematic(client, draftId, uploadId, file, attempt + 1) }
            }
        }

    private fun reportSchematic(
        client: SubmissionDraftClient,
        draftId: UUID,
        source: DraftSchematicResponse,
        notify: (String) -> Unit,
        pollsRemaining: Int = 8,
    ) {
        if (scheduler.isShutdown) return
        val name = safeChatText(source.filename)
        when {
            source.discarded -> notify("Schematic '$name' was removed from the draft.")
            source.state == DraftSchematicState.READY -> {
                notify("Schematic '$name' passed validation.")
                if (!source.primary) notify("You can choose the primary schematic in the web draft.")
            }
            source.state in setOf(DraftSchematicState.UPLOADING, DraftSchematicState.PENDING) -> {
                if (pollsRemaining == 0) {
                    notify("Schematic '$name' is still validating. Check the web draft for its status.")
                    return
                }
                if (pollsRemaining == 8) notify("Uploaded '$name'. Redstone Squid is validating it.")
                scheduler.schedule({
                    val poll = runCatching { client.listSchematics(draftId) }
                        .getOrElse { error -> CompletableFuture.failedFuture(error) }
                    poll.whenComplete { sources, failure ->
                        dispatch {
                            if (failure != null) {
                                notify("Check the web draft for the validation status of '$name'.")
                            } else {
                                val current = sources?.singleOrNull { it.id == source.id }
                                if (current == null) notify("Schematic '$name' was removed from the draft.")
                                else reportSchematic(client, draftId, current, notify, pollsRemaining - 1)
                            }
                        }
                    }
                }, 2, TimeUnit.SECONDS)
            }
            else -> notify("Schematic '$name' could not be validated. Check the web draft for details.")
        }
    }

    private fun continueSubmit(
        playerId: UUID,
        session: PlayerSession,
        client: SubmissionDraftClient,
        manifest: FormManifest,
        discovery: DraftListResponse,
        target: String?,
        notify: (String) -> Unit,
    ) {
        val summaries = discovery.drafts
        synchronized(session) {
            val current = session.draft
            val currentSummary = current?.let { draft ->
                val draftId = UUID.fromString(draft.id)
                summaries.singleOrNull { UUID.fromString(it.id) == draftId }
            }
            if (current != null && (currentSummary == null || !matchesCurrent(session.manifest ?: manifest, current, currentSummary))) {
                session.draft = null
                session.manifest = null
            }
        }
        // A lost response may still have created a draft. Reconcile discovery before sending another POST.
        val unresolvedCreate = synchronized(session) { session.pendingCreate }
        if (unresolvedCreate != null) {
            val matching = summaries.filter { it.category == unresolvedCreate.category }
            if (matching.size > 1) {
                clearPendingCreate(session, unresolvedCreate)
                finishSubmit(playerId, session)
                notify(
                    "Draft creation for '${unresolvedCreate.category}' completed ambiguously; " +
                        "choose the intended draft by its full ID.",
                )
                showDrafts(matching, notify)
                notify("Use /squid submit <draft-id> to resume exactly one draft.")
                return
            }
            if (matching.size == 1) {
                clearPendingCreate(session, unresolvedCreate)
                val resolved = matching.single()
                val requestedId = target?.let(::canonicalUuid)
                if (
                    target == null ||
                    target == unresolvedCreate.category ||
                    requestedId == UUID.fromString(resolved.id)
                ) {
                    resumeDraft(playerId, session, client, manifest, resolved, notify)
                    return
                }
            } else if (target == null || target == unresolvedCreate.category) {
                if (!client.canSafelyReplay(unresolvedCreate)) {
                    clearPendingCreate(session, unresolvedCreate)
                    finishSubmit(playerId, session)
                    notify(
                        "The earlier draft creation was not found and its authenticated replay window changed. " +
                            "Run /squid submit ${unresolvedCreate.category} again to start a new request.",
                    )
                    return
                }
                val label = manifest.categories.singleOrNull { it.code == unresolvedCreate.category }?.label
                    ?: unresolvedCreate.category
                submitPreparedCreate(
                    playerId,
                    session,
                    client,
                    manifest,
                    label,
                    unresolvedCreate,
                    notify,
                    attempt = 1,
                )
                return
            } else {
                finishSubmit(playerId, session)
                notify(
                    "Draft creation for '${unresolvedCreate.category}' is still unresolved. " +
                        "Use /squid submit ${unresolvedCreate.category} to reconcile it first.",
                )
                return
            }
        }
        if (target == null) {
            if (summaries.size == 1 && summaries.single().status in EDITABLE_DRAFT_STATUSES) {
                resumeDraft(playerId, session, client, manifest, summaries.single(), notify)
                return
            }
            finishDiscovery(playerId, session, manifest, summaries, notify)
            return
        }
        val requestedId = canonicalUuid(target)
        if (requestedId != null) {
            val selected = summaries.singleOrNull { UUID.fromString(it.id) == requestedId }
            if (selected == null) {
                finishSubmit(playerId, session)
                notify("No active synchronized draft matches '$target'. Run /squid submit to refresh the list.")
                return
            }
            resumeDraft(playerId, session, client, manifest, selected, notify)
            return
        }
        val categoryForm = manifest.categories.singleOrNull { it.code == target }
        if (categoryForm == null) {
            finishSubmit(playerId, session)
            notify(
                "Unknown build category or draft ID '$target'. " +
                    "Use /squid submit to list active drafts and categories.",
            )
            return
        }
        val matching = summaries.filter { it.category == target }
        if (matching.size > 1) {
            finishSubmit(playerId, session)
            notify("More than one active '${categoryForm.label}' draft exists; choose one by its full ID.")
            showDrafts(matching, notify)
            notify("Use /squid submit <draft-id> to resume exactly one draft.")
            return
        }
        if (matching.size == 1) {
            resumeDraft(playerId, session, client, manifest, matching.single(), notify)
            return
        }
        val negotiation = FormCapabilityNegotiator.negotiate(
            manifest,
            target,
            origin.wireValue,
            clientCapabilities(),
        )
        if (!negotiation.compatible) {
            finishSubmit(playerId, session)
            notify("This Minecraft client cannot safely edit all required fields in the current form.")
            return
        }
        val pending = runCatching { client.prepareCreate(target, CLIENT_CAPABILITIES) }.getOrElse { error ->
            finishSubmit(playerId, session)
            notify(safeFailure(error))
            return
        }
        synchronized(session) { session.pendingCreate = pending }
        submitPreparedCreate(
            playerId,
            session,
            client,
            manifest,
            categoryForm.label,
            pending,
            notify,
            attempt = 1,
        )
    }

    private fun resumeDraft(
        playerId: UUID,
        session: PlayerSession,
        client: SubmissionDraftClient,
        manifest: FormManifest,
        summary: DraftSummary,
        notify: (String) -> Unit,
    ) {
        if (summary.status == "processing") {
            finishSubmit(playerId, session)
            notify("Draft ${summary.id} is still processing and cannot be edited.")
            return
        }
        if (summary.schemaId == manifest.schemaId && summary.schemaRevision != manifest.revision) {
            client.pinnedForm(summary).whenComplete { pinned, failure ->
                dispatch {
                    if (failure != null) {
                        finishSubmit(playerId, session)
                        notify(safeFailure(failure))
                    } else {
                        resumeDraft(playerId, session, client, checkNotNull(pinned), summary, notify)
                    }
                }
            }
            return
        }
        if (!canEdit(manifest, summary)) {
            finishSubmit(playerId, session)
            notify("Draft ${summary.id} uses a form or required feature this client cannot safely edit.")
            return
        }
        val operation = runCatching { client.getDraft(UUID.fromString(summary.id)) }.getOrElse { error ->
            finishSubmit(playerId, session)
            notify(safeFailure(error))
            return
        }
        operation.whenComplete { draft, failure ->
            dispatch {
                if (failure != null) {
                    finishSubmit(playerId, session)
                    notify(safeFailure(failure))
                    return@dispatch
                }
                val stored = checkNotNull(draft)
                if (
                    stored.schemaId != summary.schemaId ||
                    stored.schemaRevision != summary.schemaRevision ||
                    stored.category != summary.category ||
                    stored.revision != summary.revision ||
                    stored.status != summary.status ||
                    stored.status !in EDITABLE_DRAFT_STATUSES
                ) {
                    clearCurrentDraft(session, summary.id)
                    finishSubmit(playerId, session)
                    notify("The draft changed state while it was being resumed. Run /squid submit to refresh.")
                    return@dispatch
                }
                synchronized(session) {
                    session.manifest = manifest
                    session.draft = stored
                    session.busy = false
                }
                val label = manifest.categories.single { it.code == stored.category }.label
                notify("Resumed $label draft ${stored.id} at revision ${stored.revision}.")
                notify("Use /squid set <field> <value>, /squid unset <field>, and /squid status.")
            }
        }
    }

    private fun submitPreparedCreate(
        playerId: UUID,
        session: PlayerSession,
        client: SubmissionDraftClient,
        manifest: FormManifest,
        categoryLabel: String,
        pending: PendingDraftCreate,
        notify: (String) -> Unit,
        attempt: Int,
    ) {
        val operation = runCatching { client.submitCreate(pending) }.getOrElse { error ->
            finishSubmit(playerId, session)
            notify(safeFailure(error))
            return
        }
        operation.whenComplete { draft, failure ->
            if (failure != null && retryableCreateFailure(failure) && attempt < MAX_CREATE_ATTEMPTS) {
                scheduler.schedule(
                    {
                        dispatch {
                            submitPreparedCreate(
                                playerId,
                                session,
                                client,
                                manifest,
                                categoryLabel,
                                pending,
                                notify,
                                attempt = attempt + 1,
                            )
                        }
                    },
                    createRetryDelaySeconds(failure),
                    TimeUnit.SECONDS,
                )
                return@whenComplete
            }
            dispatch {
                if (failure != null) {
                    // Keep uncertain creations so the next command can reconcile or replay the same request.
                    if (!retryableCreateFailure(failure)) {
                        clearPendingCreate(session, pending)
                    }
                    finishSubmit(playerId, session)
                    if (retryableCreateFailure(failure)) {
                        notify(
                            "Draft creation could not be confirmed after bounded retries. " +
                                "Run /squid submit ${pending.category} to retry the same request safely.",
                        )
                    } else {
                        notify(safeFailure(failure))
                    }
                    return@dispatch
                }
                val stored = checkNotNull(draft)
                clearPendingCreate(session, pending)
                if (
                    stored.schemaId != manifest.schemaId ||
                    stored.schemaRevision != manifest.revision ||
                    stored.status !in EDITABLE_DRAFT_STATUSES
                ) {
                    finishSubmit(playerId, session)
                    notify("The created draft uses a form or state this client cannot safely edit.")
                    return@dispatch
                }
                synchronized(session) {
                    session.manifest = manifest
                    session.draft = stored
                    session.busy = false
                }
                notify("Created $categoryLabel draft ${stored.id} at revision ${stored.revision}.")
                notify("Use /squid set <field> <value>, /squid unset <field>, and /squid status.")
            }
        }
    }

    private fun finishDiscovery(
        playerId: UUID,
        session: PlayerSession,
        manifest: FormManifest,
        summaries: List<DraftSummary>,
        notify: (String) -> Unit,
    ) {
        finishSubmit(playerId, session)
        if (summaries.isNotEmpty()) {
            showDrafts(summaries, notify)
            notify("Use /squid submit <draft-id> to resume one, or choose a category without an active draft.")
        }
        notify("Build categories: ${manifest.categories.joinToString { "${it.code} (${it.label})" }}")
        notify("Use /squid submit <category> to create or resume a synchronized draft.")
    }

    private fun finishSubmit(playerId: UUID, session: PlayerSession) {
        synchronized(session) { session.busy = false }
        removeIfIdle(playerId, session)
    }

    private fun clearPendingCreate(session: PlayerSession, pending: PendingDraftCreate) {
        synchronized(session) {
            if (session.pendingCreate === pending) {
                session.pendingCreate = null
            }
        }
    }

    private fun clearCurrentDraft(session: PlayerSession, draftId: String) {
        val expectedId = UUID.fromString(draftId)
        synchronized(session) {
            if (session.draft?.let { UUID.fromString(it.id) == expectedId } == true) {
                session.draft = null
                session.manifest = null
            }
        }
    }

    private fun showDrafts(summaries: List<DraftSummary>, notify: (String) -> Unit) {
        notify("Active synchronized drafts:")
        summaries.forEach { summary ->
            val name = summary.displayName?.let(::safeChatText)?.takeIf(String::isNotBlank)?.let { " “$it”" }.orEmpty()
            notify("${summary.id} — ${summary.category}$name, ${summary.status}, revision ${summary.revision}.")
        }
    }

    private fun canEdit(manifest: FormManifest, summary: DraftSummary): Boolean =
        summary.status in EDITABLE_DRAFT_STATUSES &&
            summary.schemaId == manifest.schemaId &&
            summary.schemaRevision == manifest.revision &&
            manifest.categories.any { it.code == summary.category } &&
            FormCapabilityNegotiator.negotiate(
                manifest,
                summary.category,
                origin.wireValue,
                clientCapabilities(),
            ).compatible

    private fun matchesCurrent(manifest: FormManifest, draft: StoredDraft, summary: DraftSummary): Boolean =
        canEdit(manifest, summary) &&
            draft.schemaId == summary.schemaId &&
            draft.schemaRevision == summary.schemaRevision &&
            draft.category == summary.category &&
            draft.revision == summary.revision &&
            draft.status == summary.status &&
            draft.origin == summary.origin

    private fun retryableCreateFailure(error: Throwable): Boolean = when (val cause = unwrap(error)) {
        is BackendTransportException -> true
        is BackendApiException -> cause.code.equals(IDEMPOTENCY_IN_PROGRESS_CODE, ignoreCase = true)
        else -> false
    }

    private fun createRetryDelaySeconds(error: Throwable): Long =
        (unwrap(error) as? BackendApiException)?.retryAfterSeconds?.coerceIn(1, MAX_CREATE_RETRY_DELAY_SECONDS)
            ?: DEFAULT_CREATE_RETRY_DELAY_SECONDS

    private fun mutateField(
        playerId: UUID,
        locale: String,
        fieldId: String,
        rawValue: String?,
        notify: (String) -> Unit,
    ) {
        val session = synchronized(sessions) { sessions[playerId] }
        if (session == null) {
            notify("No synchronized draft is active. Use /squid submit <category> first.")
            return
        }
        val pair = synchronized(session) {
            if (session.busy) {
                notify("A Redstone Squid draft operation is already in progress.")
                return
            }
            val draft = session.draft
            val manifest = session.manifest
            if (draft == null || manifest == null) {
                notify("No synchronized draft is active. Use /squid submit <category> first.")
                return
            }
            session.busy = true
            draft to manifest
        }
        val (draft, manifest) = pair
        val field = runCatching {
            manifest.fieldsFor(draft.category, origin.wireValue).single { it.id == fieldId }
        }.getOrElse {
            synchronized(session) { session.busy = false }
            notify("Unknown field '$fieldId' for this draft. Use /squid status to see missing required fields.")
            return
        }
        val client = draftClient(playerId, locale)
        if (rawValue == null) {
            applyMutation(session, client, draft, DraftFieldMutation.Unset(field.id), notify)
            return
        }
        val optionSource = field.optionSource
        if (optionSource == null) {
            parseAndApply(session, client, draft, field, rawValue, null, notify)
            return
        }
        val declaration = draft.answers["compatibility"] as? JsonObject
        val editions = declaration?.get("editions") as? JsonArray
        val entry = editions?.singleOrNull() as? JsonObject
        val compatibility = if (editions == null) {
            (draft.answers["version_compatibility"] as? JsonPrimitive)?.contentOrNull
        } else {
            (entry?.get("edition") as? JsonPrimitive)?.contentOrNull
        }
        client.options(optionSource, draft.category, compatibility).whenComplete { optionSet, failure ->
            dispatch {
                if (failure != null) {
                    synchronized(session) { session.busy = false }
                    notify(safeFailure(failure))
                } else {
                    parseAndApply(session, client, draft, field, rawValue, optionSet?.options, notify)
                }
            }
        }
    }

    private fun parseAndApply(
        session: PlayerSession,
        client: SubmissionDraftClient,
        draft: StoredDraft,
        field: FormField,
        rawValue: String,
        dynamicOptions: List<com.redstonesquid.minecraft.protocol.ChoiceOption>?,
        notify: (String) -> Unit,
    ) {
        val value = runCatching { DraftFieldValueParser.parse(field, rawValue, dynamicOptions) }.getOrElse { error ->
            synchronized(session) { session.busy = false }
            notify(error.message ?: "That value is not valid for ${field.id}.")
            return
        }
        applyMutation(session, client, draft, DraftFieldMutation.Set(field.id, value), notify)
    }

    private fun applyMutation(
        session: PlayerSession,
        client: SubmissionDraftClient,
        draft: StoredDraft,
        mutation: DraftFieldMutation,
        notify: (String) -> Unit,
    ) {
        val pending = runCatching { client.prepareChange(draft, listOf(mutation)) }.getOrElse { error ->
            synchronized(session) { session.busy = false }
            notify(safeFailure(error))
            return
        }
        submitPreparedChange(session, client, pending, mutation.fieldId, notify, retryTransport = true)
    }

    private fun submitPreparedChange(
        session: PlayerSession,
        client: SubmissionDraftClient,
        pending: PendingDraftChange,
        fieldId: String,
        notify: (String) -> Unit,
        retryTransport: Boolean,
    ) {
        // An expired grant throws before the request is sent.
        val change = runCatching { client.submitChange(pending) }
            .getOrElse { error -> CompletableFuture.failedFuture(error) }
        change.whenComplete { response, failure ->
            // Retry the same operation once after transport failure; a revision conflict must reach the player.
            if (failure != null && retryTransport && unwrap(failure) is BackendTransportException) {
                scheduler.schedule(
                    { submitPreparedChange(session, client, pending, fieldId, notify, retryTransport = false) },
                    1,
                    TimeUnit.SECONDS,
                )
                return@whenComplete
            }
            dispatch {
                synchronized(session) {
                    session.busy = false
                    if (response != null) {
                        session.draft = response.draft
                    }
                }
                if (failure == null) {
                    notify("Saved '$fieldId' at draft revision ${checkNotNull(response).draft.revision}.")
                } else {
                    notify(safeFailure(failure))
                }
            }
        }
    }

    private fun schedulePoll(
        playerId: UUID,
        session: PlayerSession,
        pending: PendingPlayerAuthorization,
        notify: (String) -> Unit,
        delaySeconds: Long,
    ) {
        val remaining = pending.expiresAt.epochSecond - clock.instant().epochSecond
        if (remaining <= 0) {
            dispatch { finishExpired(playerId, session, pending, notify) }
            return
        }
        scheduler.schedule(
            { poll(playerId, session, pending, notify) },
            delaySeconds.coerceAtMost(remaining).coerceAtLeast(1),
            TimeUnit.SECONDS,
        )
    }

    private fun poll(
        playerId: UUID,
        session: PlayerSession,
        pending: PendingPlayerAuthorization,
        notify: (String) -> Unit,
    ) {
        if (clock.instant() >= pending.expiresAt) {
            dispatch { finishExpired(playerId, session, pending, notify) }
            return
        }
        val stillCurrent = synchronized(session) { session.pendingAuthorization?.challengeId == pending.challengeId }
        if (!stillCurrent) {
            return
        }
        val exchange: CompletableFuture<AuthorizedPlayer> = when (pending) {
            is PendingPaperAuthorization -> authorization.exchangePaper(pending)
            is PendingFabricAuthorization -> authorization.exchangeFabric(pending)
        }
        exchange.whenComplete { authorized, failure ->
            if (failure == null) {
                dispatch {
                    synchronized(session) { session.pendingAuthorization = null }
                    removeIfIdle(playerId, session)
                    notify("Redstone Squid account linked for $playerId until ${authorized.expiresAt}.")
                }
                return@whenComplete
            }
            val cause = unwrap(failure)
            val api = cause as? BackendApiException
            val retryable = cause is BackendTransportException ||
                api?.minecraftAuthCode == "authorization_pending" || api?.statusCode == 429
            if (retryable) {
                val retryAfter = maxOf(
                    api?.retryAfterSeconds ?: 0,
                    pending.pollingIntervalSeconds.toLong(),
                )
                schedulePoll(playerId, session, pending, notify, retryAfter)
            } else {
                dispatch {
                    synchronized(session) { session.pendingAuthorization = null }
                    removeIfIdle(playerId, session)
                    notify(safeFailure(cause))
                }
            }
        }
    }

    private fun finishExpired(
        playerId: UUID,
        session: PlayerSession,
        pending: PendingPlayerAuthorization,
        notify: (String) -> Unit,
    ) {
        synchronized(session) {
            if (session.pendingAuthorization?.challengeId == pending.challengeId) {
                session.pendingAuthorization = null
            }
        }
        removeIfIdle(playerId, session)
        notify("Redstone Squid authorization expired. Use /squid link to start again.")
    }

    private fun requireGrant(playerId: UUID, notify: (String) -> Unit): Boolean {
        val grant = runCatching { secretStore.loadPlayerGrant(grantKey(playerId)) }.getOrNull()
        if (grant == null || !grant.isUsable(clock.instant())) {
            notify("Redstone Squid account is not linked. Use /squid link first.")
            return false
        }
        return true
    }

    private fun draftClient(playerId: UUID, locale: String): SubmissionDraftClient = SubmissionDraftClient(
        transport = transport,
        secretStore = secretStore,
        grantKey = grantKey(playerId),
        clientInstanceId = "minecraft-${origin.wireValue}:$instanceId",
        locale = locale.take(64).ifBlank { "en-US" },
        paperInstallationKey = paperInstallationKey,
        clock = clock,
    )

    private fun grantKey(playerId: UUID): PlayerGrantKey {
        val installationId = paperInstallationKey?.let { key ->
            secretStore.loadInstallation(key)?.installationId
                ?: throw MissingMinecraftCredentialException("Paper installation")
        }
        return PlayerGrantKey(playerId, origin, installationId)
    }

    private fun clientCapabilities(): ClientCapabilities = ClientCapabilities(
        protocolVersion = CURRENT_PROTOCOL_VERSION,
        clientInstanceId = "minecraft-${origin.wireValue}:$instanceId",
        locale = "en-US",
        supportedControls = SUPPORTED_CONTROLS,
        capabilities = CLIENT_CAPABILITIES,
    )

    private fun session(playerId: UUID, notify: (String) -> Unit): PlayerSession? = synchronized(sessions) {
        sessions[playerId]?.let { return@synchronized it }
        if (sessions.size >= maxPlayerSessions) {
            notify("This server has reached its bounded Redstone Squid session limit. Try again later.")
            return@synchronized null
        }
        PlayerSession().also { sessions[playerId] = it }
    }

    private fun removeIfIdle(playerId: UUID, session: PlayerSession) {
        synchronized(sessions) {
            if (sessions[playerId] !== session) {
                return
            }
            val idle = synchronized(session) {
                !session.linking &&
                    !session.busy &&
                    session.pendingAuthorization == null &&
                    session.pendingCreate == null &&
                    session.draft == null
            }
            if (idle) {
                sessions.remove(playerId)
            }
        }
    }

    internal fun activeSessionCount(): Int = synchronized(sessions) { sessions.size }

    private fun dispatch(action: () -> Unit) {
        runCatching { callbackExecutor.execute { action() } }
    }

    private fun safeFailure(error: Throwable): String = when (val cause = unwrap(error)) {
        is MissingMinecraftCredentialException, is ExpiredMinecraftGrantException ->
            "Redstone Squid authorization is unavailable or expired. Use /squid link."
        is BackendApiException -> when {
            cause.minecraftAuthCode == "challenge_expired" ->
                "Redstone Squid authorization expired. Use /squid link to start again."
            cause.statusCode == 401 || cause.statusCode == 403 ->
                "Redstone Squid rejected these credentials. Link the account again or contact the server operator."
            cause.statusCode == 409 || cause.statusCode == 412 ->
                "The synchronized draft changed elsewhere. Run /squid submit to refresh the active draft list."
            cause.statusCode == 429 -> "Redstone Squid is rate limiting requests. Try again shortly."
            else -> "Redstone Squid rejected the request (HTTP ${cause.statusCode})."
        }
        is IllegalArgumentException -> cause.message ?: "Redstone Squid rejected an invalid local value."
        else -> "Redstone Squid could not reach the backend safely. Try again later."
    }

    private fun missingRequiredFields(manifest: FormManifest, draft: StoredDraft): List<String> =
        manifest.fieldsFor(draft.category, origin.wireValue)
            .filter { it.required && visible(it, draft.answers) && it.id !in draft.answers && (it.default == null || it.default == JsonNull) }
            .map(FormField::id)

    private fun visible(field: FormField, answers: Map<String, JsonElement>): Boolean {
        val rule = field.visibleWhen ?: return true
        val actual = answers[rule.fieldId]
        return when (rule.operator) {
            "equals" -> actual == rule.value
            "not_equals" -> actual != rule.value
            "in" -> (rule.value as? JsonArray)?.contains(actual) == true
            else -> false
        }
    }

    private class PlayerSession {
        var linking: Boolean = false
        var busy: Boolean = false
        var pendingAuthorization: PendingPlayerAuthorization? = null
        var pendingCreate: PendingDraftCreate? = null
        var manifest: FormManifest? = null
        var draft: StoredDraft? = null
    }

    private data class SchematicUploadResult(
        val source: DraftSchematicResponse?,
        val draft: StoredDraft?,
        val failure: Throwable?,
    )

    private companion object {
        val SUPPORTED_CONTROLS: Set<String> = setOf("text", "number", "choice", "multi_choice", "duration", "boolean", "credits", "compatibility")
        val CLIENT_CAPABILITIES: Set<String> = setOf("repeatable_text", "typed_credits", "release_claims")
        val EDITABLE_DRAFT_STATUSES: Set<String> = setOf("editing", "needs_attention")
        const val MAX_CREATE_ATTEMPTS: Int = 4
        const val DEFAULT_CREATE_RETRY_DELAY_SECONDS: Long = 1
        const val MAX_CREATE_RETRY_DELAY_SECONDS: Long = 5
        const val IDEMPOTENCY_IN_PROGRESS_CODE: String = "IDEMPOTENCY_IN_PROGRESS"

        fun canonicalUuid(value: String): UUID? = runCatching { UUID.fromString(value) }
            .getOrNull()
            ?.takeIf { it.toString().equals(value, ignoreCase = true) }

        fun safeChatText(value: String): String = value.map { character ->
            if (character.isISOControl()) ' ' else character
        }.joinToString("").trim()

        fun unwrap(error: Throwable): Throwable {
            var current = error
            repeat(8) {
                val cause = current.cause
                if (
                    (current is CompletionException || current is java.util.concurrent.ExecutionException) &&
                    cause != null
                ) {
                    current = cause
                } else {
                    return current
                }
            }
            return current
        }

        fun daemonScheduler(): ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor { task ->
            Thread(task, "redstone-squid-device-poll").apply { isDaemon = true }
        }
    }
}
