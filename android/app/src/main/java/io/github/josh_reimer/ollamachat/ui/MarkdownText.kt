// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import io.github.josh_reimer.ollamachat.core.Block
import io.github.josh_reimer.ollamachat.core.Style
import io.github.josh_reimer.ollamachat.core.parseInline
import io.github.josh_reimer.ollamachat.core.parseMarkdown

@Composable
fun MarkdownText(source: String) {
    val blocks = remember(source) { parseMarkdown(source) }
    val typography = MaterialTheme.typography
    val colors = MaterialTheme.colorScheme
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        for (block in blocks) when (block) {
            is Block.Paragraph -> Inline(block.text)
            is Block.Heading -> Inline(
                block.text,
                when (block.level) {
                    1 -> typography.titleLarge
                    2 -> typography.titleMedium.copy(fontSize = typography.titleLarge.fontSize * 0.9f)
                    else -> typography.titleMedium
                }.copy(fontWeight = FontWeight.SemiBold),
            )
            is Block.Item -> Row(Modifier.padding(start = (block.indent.coerceAtMost(6) * 12).dp)) {
                Text(block.marker, Modifier.padding(end = 8.dp))
                Inline(block.text)
            }
            is Block.Quote -> Row(Modifier.height(IntrinsicSize.Min)) {
                Spacer(Modifier.fillMaxHeight().width(3.dp).background(colors.outlineVariant))
                Column(Modifier.padding(start = 12.dp)) { Inline(block.text, color = colors.onSurfaceVariant) }
            }
            is Block.Code -> CodeBlock(block)
            is Block.Table -> Table(block)
            Block.Rule -> HorizontalDivider()
        }
    }
}

@Composable
private fun Inline(text: String, style: TextStyle = MaterialTheme.typography.bodyLarge, color: Color = Color.Unspecified) {
    val colors = MaterialTheme.colorScheme
    val shown = remember(text, colors) { annotate(text, colors.primary, colors.surfaceContainerHighest) }
    Text(shown, style = style, color = color)
}

private fun annotate(text: String, linkColor: Color, codeColor: Color): AnnotatedString = buildAnnotatedString {
    for (span in parseInline(text)) {
        val decorated = SpanStyle(
            fontWeight = if (Style.BOLD in span.styles) FontWeight.Bold else null,
            fontStyle = if (Style.ITALIC in span.styles) FontStyle.Italic else null,
            textDecoration = if (Style.STRIKE in span.styles) TextDecoration.LineThrough else null,
            fontFamily = if (Style.CODE in span.styles) FontFamily.Monospace else null,
            background = if (Style.CODE in span.styles) codeColor else Color.Unspecified,
        )
        val link = span.link
        // The text comes from a model, so only open web pages and mail.
        if (link != null && Regex("(https?://|mailto:).+", RegexOption.IGNORE_CASE).matches(link)) {
            val look = SpanStyle(color = linkColor, textDecoration = TextDecoration.Underline)
            withLink(LinkAnnotation.Url(link, TextLinkStyles(look))) { withStyle(decorated) { append(span.text) } }
        } else {
            withStyle(decorated) { append(span.text) }
        }
    }
}

@Composable
private fun CodeBlock(block: Block.Code) {
    val copy = rememberCopy()
    val colors = MaterialTheme.colorScheme
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(colors.surfaceContainerHigh)) {
        Row(Modifier.fillMaxWidth().padding(start = 12.dp), Arrangement.SpaceBetween, Alignment.CenterVertically) {
            Text(block.language, style = MaterialTheme.typography.labelMedium, color = colors.onSurfaceVariant)
            TextButton({ copy(block.text) }) { Text("Copy") }
        }
        Text(
            block.text,
            Modifier.horizontalScroll(rememberScrollState()).padding(start = 12.dp, end = 12.dp, bottom = 12.dp),
            style = MaterialTheme.typography.bodyMedium.copy(fontFamily = FontFamily.Monospace),
            softWrap = false,
        )
    }
}

@Composable
private fun Table(table: Block.Table) {
    val columns = table.rows.first().size
    val style = MaterialTheme.typography.bodyMedium
    // Short columns stay narrow, and long texts wrap.
    val widths = remember(table) {
        List(columns) { column ->
            (table.rows.maxOf { it.getOrElse(column) { "" }.length } * 8 + 20).coerceIn(48, 220).dp
        }
    }
    Column(Modifier.horizontalScroll(rememberScrollState())) {
        table.rows.forEachIndexed { index, row ->
            Row {
                widths.forEachIndexed { column, width ->
                    Column(Modifier.width(width).padding(end = 12.dp, top = 6.dp, bottom = 6.dp)) {
                        Inline(row.getOrElse(column) { "" }, if (index == 0) style.copy(fontWeight = FontWeight.Bold) else style)
                    }
                }
            }
            HorizontalDivider(Modifier.width(widths.fold(0.dp) { sum, width -> sum + width }))
        }
    }
}
