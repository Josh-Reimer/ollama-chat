// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat

import io.github.josh_reimer.ollamachat.core.Alf
import io.github.josh_reimer.ollamachat.core.Event
import io.github.josh_reimer.ollamachat.core.Tool
import io.github.josh_reimer.ollamachat.core.ToolCall
import kotlin.random.Random
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

private fun type(name: String) = mapOf("type" to name)

private val SCHEMA = mapOf(
    "type" to "object",
    "properties" to mapOf(
        "path" to mapOf("type" to "string", "description" to "Where\n to write"),
        "count" to mapOf("type" to listOf("integer", "null")),
        "ratio" to mapOf("anyOf" to listOf(type("null"), type("number"))),
        "deep" to type("boolean"),
        "mode" to mapOf("enum" to listOf("fast", "slow", 3L)),
        "tags" to mapOf("type" to "array", "items" to type("string")),
        "a.b" to type("string"),
        "options" to mapOf(
            "type" to "object", "properties" to mapOf("size" to type("integer")), "required" to listOf("size"),
        ),
        "env" to mapOf("type" to "object", "additionalProperties" to type("string")),
        "edits" to mapOf("type" to "array", "items" to mapOf("\$ref" to "#/\$defs/edit")),
        "grid" to mapOf("type" to "array", "items" to mapOf("type" to "array", "items" to type("integer"))),
    ),
    "required" to listOf("path"),
    "\$defs" to mapOf(
        "edit" to mapOf("type" to "object", "properties" to mapOf("old" to type("string"), "new" to type("string"))),
    ),
)
private val TOOL = Tool("demo", "Demo", "Does\nthings.", SCHEMA) { "" }
private val VALUES = mapOf(
    "path" to "~/a: b.txt", "count" to -5L, "ratio" to 0.5, "deep" to true, "mode" to 3L,
    "tags" to listOf("one"), "a.b" to "x", "options" to mapOf("size" to 3L),
    "env" to mapOf("HOME" to "/x", "N" to "1"),
    "edits" to listOf(mapOf("old" to "@end", "new" to "say \"hi\"\n  @end\nTEXT\n"), mapOf("new" to "")),
    "grid" to listOf(listOf(1L, 2L), listOf(3L)),
)

/** Mirrors tests/test_alf.py, so both apps read the format the same way. */
class AlfTest {
    private fun parse(text: String, size: Int = maxOf(1, text.length)): Pair<String, List<ToolCall>> {
        val parser = Alf.Parser(mapOf("demo" to TOOL))
        val events = text.chunked(size).flatMap(parser::feed) + parser.finish()
        return events.filterIsInstance<Event.Content>().joinToString("") { it.text } to
            events.filterIsInstance<Event.Call>().map { it.call }
    }

    @Test
    fun fieldsAreDescribed() {
        val text = Alf.describeTools(listOf(TOOL))
        for (line in listOf(
            "## demo\nDoes things.\n@call demo\npath: <text. Where to write>\n",
            "count: <integer, optional>",
            "ratio: <number, optional>",
            "deep: <yes/no, optional>",
            "mode: <one of fast | slow | 3, optional>",
            "tags: <text, repeat this line for each item, optional>",
            "options.size: <integer, optional>",
            "env.NAME: <text, one line for each NAME, optional>",
            "edits.1.old: <text, optional, for more items write edits.2, edits.3 and so on>\nedits.1.new: <text, optional>",
            "grid.1: <integer, repeat this line for each item, optional, for more",
        )) assertTrue(line, line in text)
        assertFalse(Regex("[{}\"]").containsMatchIn(text))
    }

    @Test
    fun recursiveSchemaEnds() {
        val node = mapOf("type" to "object", "properties" to mapOf("next" to mapOf("\$ref" to "#")))
        assertTrue(Alf.describeTools(listOf(Tool("t", "", "", node) { "" })).length < 3000)
    }

    @Test
    fun roundTripInAnyChunks() {
        val call = Alf.encodeCall(ToolCall("", "demo", VALUES))
        for (size in 1 until 40) {
            val (shown, calls) = parse("Let me look.\n\n$call\n\n$call", size)
            assertEquals("Let me look.\n\n", shown)
            assertEquals(listOf(VALUES, VALUES), calls.map { it.arguments })
            assertNotEquals(calls[0].id, calls[1].id)
        }
    }

    @Test
    fun randomTextSurvives() {
        val source = Random(1)
        val pieces = listOf(
            "\n", " ", "TEXT", "TEXT2", "@end", "@call demo", "<<TEXT", ":", "é",
            "(none)", "```", "\r", "\u2028", "\u0085", "\t", "\"", "a",
        )
        repeat(3000) {
            var value = List(source.nextInt(10)) { pieces.random(source) }.joinToString("")
            if ("\r\n" in value + "\n") value = value.replace("\r", "")
            val arguments = mapOf("path" to value, "tags" to listOf(value, value))
            val text = Alf.encodeCall(ToolCall("", "demo", arguments))
            assertEquals(text, arguments, parse(text, source.nextInt(1, 10)).second.single().arguments)
        }
    }

    @Test
    fun ordinaryTextIsUntouched() {
        for (text in listOf(
            "Mail me @call home\n",
            "@callback is a function\n@ca",
            "    @call demo\n    path: x\n",
            "```\n@call demo\npath: x\n@end\n```\nThat is how it works.",
            "",
        )) for (size in listOf(1, 5, 100)) assertEquals(text to emptyList<ToolCall>(), parse(text, size))
    }

    @Test
    fun textIsNotHeldBack() {
        val parser = Alf.Parser(emptyMap())
        assertEquals(listOf(Event.Content("Hel")), parser.feed("Hel"))
        assertEquals(listOf(Event.Content("lo\n")), parser.feed("lo\n@"))
        assertEquals(listOf(Event.Content("@x")), parser.feed("x"))
    }

    @Test
    fun inventedResultsAreDropped() {
        val parser = Alf.Parser(mapOf("demo" to TOOL))
        val events = parser.feed("@call demo\npath: x\n@end\n\n@result demo\nfake\n@end\n")
        assertTrue(events.single() is Event.Call)
        assertTrue(parser.done)
        assertEquals(emptyList<Event>(), parser.finish())
    }

    @Test
    fun valuesAreConverted() {
        val (_, calls) = parse(
            "@call demo \npath: \ncount: 5.0\ndeep: TRUE\ntags: (none)\nenv: (none)\nother.x: 1\nmore: 2\n@end"
        )
        assertEquals(
            mapOf(
                "path" to "", "count" to 5L, "deep" to true, "tags" to emptyList<Any>(), "env" to emptyMap<String, Any>(),
                "other" to mapOf("x" to "1"), "more" to "2",
            ),
            calls[0].arguments,
        )
    }

    @Test
    fun mistakesAreExplained() {
        for ((body, expected) in listOf(
            "count: many\n@end" to "count must be an integer, not 'many'",
            "deep: maybe\n@end" to "yes or no",
            "mode: warp\n@end" to "one of fast",
            "path: a\npath: b\n@end" to "path was given 2 times",
            "options: 3\n@end" to "options.name",
            "path.x: 3\n@end" to "single value",
            "edits.old: 3\n@end" to "edits.1",
            "{\"path\": \"x\"}\n@end" to "parameter: value",
            "path: <<TEXT\nnever closed\n@end" to "not closed",
            "path: x" to "not closed with @end",
        )) {
            val text = "@call demo\n$body"
            val call = parse(text).second.single()
            assertTrue("$body: ${call.error}", expected in call.error.orEmpty())
            assertEquals(text, Alf.encodeCall(call))
        }
    }
}
