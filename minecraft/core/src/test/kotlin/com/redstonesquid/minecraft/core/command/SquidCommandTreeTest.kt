package com.redstonesquid.minecraft.core.command

import com.mojang.brigadier.CommandDispatcher
import com.mojang.brigadier.arguments.StringArgumentType
import com.mojang.brigadier.exceptions.CommandSyntaxException
import com.redstonesquid.minecraft.protocol.MinecraftOrigin
import org.junit.jupiter.api.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

class SquidCommandTreeTest {
    @Test
    fun `shared Brigadier tree dispatches typed actions`() {
        var executed: SquidCommandAction? = null
        val dispatcher = dispatcher { action, _ ->
            executed = action
            7
        }
        val source = TestSource(setOf("redstonesquid.submit"))

        assertEquals(7, dispatcher.execute("squid submit", source))
        assertEquals(SquidCommandAction.SUBMIT, executed)

        assertEquals(7, dispatcher.execute("squid submit door", source))
        assertEquals(SquidCommandAction.SUBMIT, executed)
        assertEquals(7, dispatcher.execute("squid set description compact and fast", source))
        assertEquals(SquidCommandAction.SET, executed)
    }

    @Test
    fun `native requirements reject actions without platform permission`() {
        val dispatcher = dispatcher { _, _ -> 1 }
        val source = TestSource(setOf("redstonesquid.use"))
        val parse = dispatcher.parse("squid ", source)
        val suggestions = dispatcher.getCompletionSuggestions(parse).join().list.map { it.text }.toSet()

        assertTrue("status" in suggestions)
        assertTrue("link" in suggestions)
        assertEquals(1, dispatcher.execute("squid status", source))
        assertFailsWith<CommandSyntaxException> { dispatcher.execute("squid submit", source) }
        assertFailsWith<CommandSyntaxException> { dispatcher.execute("squid server rotate", source) }
    }

    @Test
    fun `server commands remain in a permission-gated subtree`() {
        val dispatcher = dispatcher { _, _ -> 1 }
        val source = TestSource(setOf("redstonesquid.server.manage"))
        val rootSuggestions = dispatcher.getCompletionSuggestions(dispatcher.parse("squid ", source)).join().list
            .map { it.text }
        val serverSuggestions = dispatcher
            .getCompletionSuggestions(dispatcher.parse("squid server ", source))
            .join()
            .list
            .map { it.text }

        assertTrue("server" in rootSuggestions)
        assertEquals(setOf("claim", "status", "rotate", "revoke"), serverSuggestions.toSet())
    }

    @Test
    fun `only Fabric accepts a filename for schematic upload`() {
        val player = TestSource(setOf("redstonesquid.submit"))
        var filename: String? = null
        val fabric = dispatcher(origin = MinecraftOrigin.FABRIC) { action, context ->
            assertEquals(SquidCommandAction.UPLOAD, action)
            filename = StringArgumentType.getString(context, "filename")
            1
        }
        val paper = dispatcher(origin = MinecraftOrigin.PAPER) { action, _ ->
            assertEquals(SquidCommandAction.UPLOAD, action)
            1
        }

        assertEquals(1, paper.execute("squid upload", player))
        assertFailsWith<CommandSyntaxException> { paper.execute("squid upload Door.litematic", player) }
        assertEquals(1, fabric.execute("squid upload Workshop Door.litematic", player))
        assertEquals("Workshop Door.litematic", filename)
    }

    @Test
    fun `draft fields and values are suggested from what the client already holds`() {
        val recorded = mutableListOf<Pair<SuggestionSlot, String?>>()
        val suggestions = SquidSuggestions<TestSource> { _, slot, field ->
            recorded += slot to field
            when (slot) {
                SuggestionSlot.SET_FIELD -> listOf(SquidSuggestion("description"), SquidSuggestion("door_type"))
                SuggestionSlot.SET_VALUE -> listOf(SquidSuggestion("flush", "Flush"))
                SuggestionSlot.UNSET_FIELD -> listOf(SquidSuggestion("description"))
                SuggestionSlot.SUBMIT_TARGET -> listOf(SquidSuggestion("123e4567-e89b-42d3-a456-426614174000"))
            }
        }
        val dispatcher = dispatcher(suggestions) { _, _ -> 1 }
        val source = TestSource(setOf("redstonesquid.submit"))

        assertEquals(
            listOf("description", "door_type"),
            completions(dispatcher, source, "squid set "),
        )
        assertEquals(listOf("flush"), completions(dispatcher, source, "squid set door_type "))
        assertEquals(listOf("description"), completions(dispatcher, source, "squid unset "))
        assertEquals(
            listOf("123e4567-e89b-42d3-a456-426614174000"),
            completions(dispatcher, source, "squid submit "),
        )
        assertTrue(SuggestionSlot.SET_VALUE to "door_type" in recorded)
    }

    private fun dispatcher(
        suggestions: SquidSuggestions<TestSource> = SquidSuggestions { _, _, _ -> emptyList() },
        origin: MinecraftOrigin = MinecraftOrigin.PAPER,
        actions: CommandActions<TestSource>,
    ): CommandDispatcher<TestSource> =
        CommandDispatcher<TestSource>().also { dispatcher ->
            dispatcher.register(
                SquidCommandTree.build(
                    origin = origin,
                    access = CommandAccess { source, action -> action.permission in source.permissions },
                    actions = actions,
                    suggestions = suggestions,
                ),
            )
        }

    private fun completions(
        dispatcher: CommandDispatcher<TestSource>,
        source: TestSource,
        input: String,
    ): List<String> = dispatcher
        .getCompletionSuggestions(dispatcher.parse(input, source))
        .join()
        .list
        .map { it.text }

    private data class TestSource(val permissions: Set<String>)
}
