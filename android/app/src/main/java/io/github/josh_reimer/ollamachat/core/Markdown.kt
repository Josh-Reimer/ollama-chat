// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.core

sealed interface Block {
    data class Paragraph(val text: String) : Block
    data class Heading(val level: Int, val text: String) : Block
    data class Code(val language: String, val text: String) : Block
    data class Item(val indent: Int, val marker: String, val text: String) : Block
    data class Quote(val text: String) : Block
    data class Table(val rows: List<List<String>>) : Block // the first row is the header
    data object Rule : Block
}

private val HEADING = Regex("""\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*""")
private val ITEM = Regex("""(\s*)([-*+]|\d{1,9}[.)])\s+(.*)""")
private val RULE = Regex("""\s{0,3}([-*_])(\s*\1){2,}\s*""")
private val FENCE = Regex("""\s*(`{3,}|~{3,})\s*([^\s`]*).*""")
private val DIVIDER = Regex("""\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*""")

private fun cells(line: String) =
    line.trim().removePrefix("|").removeSuffix("|").split(Regex("""(?<!\\)\|""")).map { it.trim().replace("\\|", "|") }

/** Splits the Markdown that models commonly write into blocks. */
fun parseMarkdown(source: String): List<Block> {
    val lines = source.lines()
    val blocks = mutableListOf<Block>()
    val paragraph = mutableListOf<String>()
    fun flush() {
        if (paragraph.isNotEmpty()) blocks += Block.Paragraph(paragraph.joinToString("\n"))
        paragraph.clear()
    }

    var i = 0
    while (i < lines.size) {
        val line = lines[i++]
        val fence = FENCE.matchEntire(line)
        val heading = HEADING.matchEntire(line)
        val item = ITEM.matchEntire(line)
        when {
            fence != null -> {
                flush()
                val mark = fence.groupValues[1]
                val code = mutableListOf<String>()
                // A block that is still being written has no end yet.
                while (i < lines.size) {
                    val inner = lines[i++]
                    val bare = inner.trim()
                    if (bare.length >= mark.length && bare.all { it == mark[0] }) break
                    code += inner
                }
                blocks += Block.Code(fence.groupValues[2], code.joinToString("\n").trimIndent())
            }
            line.isBlank() -> flush()
            heading != null -> {
                flush()
                blocks += Block.Heading(heading.groupValues[1].length, heading.groupValues[2])
            }
            RULE.matches(line) -> {
                flush()
                blocks += Block.Rule
            }
            item != null -> {
                flush()
                val (space, marker, text) = item.destructured
                val shown = if (marker[0].isDigit()) marker else "•"
                blocks += Block.Item(space.replace("\t", "    ").length / 2, shown, text)
            }
            line.trimStart().startsWith(">") -> {
                flush()
                val quote = mutableListOf(line)
                while (i < lines.size && lines[i].trimStart().startsWith(">")) quote += lines[i++]
                blocks += Block.Quote(quote.joinToString("\n") { it.trimStart().removePrefix(">").removePrefix(" ") })
            }
            '|' in line && i < lines.size && '|' in lines[i] && DIVIDER.matches(lines[i]) -> {
                flush()
                i++
                val rows = mutableListOf(cells(line))
                while (i < lines.size && '|' in lines[i]) rows += cells(lines[i++])
                blocks += Block.Table(rows)
            }
            paragraph.isEmpty() && line.startsWith("  ") && blocks.lastOrNull() is Block.Item -> {
                val last = blocks.removeAt(blocks.lastIndex) as Block.Item
                blocks += last.copy(text = last.text + "\n" + line.trim())
            }
            else -> paragraph += line.trim()
        }
    }
    flush()
    return blocks
}

enum class Style { BOLD, ITALIC, STRIKE, CODE }

/** A piece of text with its styles, and the address if it is a link. */
data class Span(val text: String, val styles: Set<Style> = emptySet(), val link: String? = null)

private val INLINE = Regex(
    """\\(?<escaped>[\\`*_{}\[\]()#+\-.!|~>])""" +
        """|(?<ticks>`+)(?<code>[\s\S]+?)(?<!`)\k<ticks>(?!`)""" +
        """|\[(?<label>[^\[\]]+)]\((?<url>[^\s()]*(?:\([^\s()]*\)[^\s()]*)*)(?:\s+"[^"]*")?\)""" +
        """|(?<bare>https?://[^\s<>()]*[^\s<>().,;:!?'"*])""" +
        """|\*\*(?=\S)(?<bold>[\s\S]+?)(?<=\S)\*\*(?!\*)""" +
        """|(?<!\w)__(?=\S)(?<bold2>[\s\S]+?)(?<=\S)__(?!\w)""" +
        """|~~(?=\S)(?<strike>[\s\S]+?)(?<=\S)~~""" +
        """|\*(?=[^\s*])(?<italic>[\s\S]+?)(?<=[^\s*])\*(?!\*)""" +
        """|(?<!\w)_(?=\S)(?<italic2>[^_]+?)(?<=\S)_(?!\w)"""
)

private val GROUPS = listOf(
    "bold" to Style.BOLD, "bold2" to Style.BOLD, "strike" to Style.STRIKE,
    "italic" to Style.ITALIC, "italic2" to Style.ITALIC,
)

fun parseInline(text: String, styles: Set<Style> = emptySet(), link: String? = null): List<Span> {
    val spans = mutableListOf<Span>()
    var position = 0
    for (match in INLINE.findAll(text)) {
        if (match.range.first > position) spans += Span(text.substring(position, match.range.first), styles, link)
        position = match.range.last + 1
        fun group(name: String) = match.groups[name]?.value
        val escaped = group("escaped")
        val code = group("code")
        val label = group("label")
        val bare = group("bare")
        when {
            escaped != null -> spans += Span(escaped, styles, link)
            code != null -> spans += Span(code.trim(), styles + Style.CODE, link)
            label != null -> spans += parseInline(label, styles, group("url"))
            bare != null -> spans += Span(bare, styles, link ?: bare)
            else -> {
                val (name, style) = GROUPS.first { group(it.first) != null }
                spans += parseInline(group(name)!!, styles + style, link)
            }
        }
    }
    if (position < text.length) spans += Span(text.substring(position), styles, link)
    return spans
}
