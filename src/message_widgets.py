# SPDX-License-Identifier: GPL-3.0-or-later
"""Widgets that display chat messages."""

import base64
import re
from gettext import gettext as _

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from . import markdown
from .tools import describe_call


def label(text="", markup=False, css=(), **properties):
    properties = {"xalign": 0, "wrap": True, **properties}
    widget = Gtk.Label(wrap_mode=Pango.WrapMode.WORD_CHAR, **properties)
    widget.set_css_classes(list(css))
    if markup:
        set_markup(widget, text)
    else:
        widget.set_text(text)
    return widget


def set_markup(widget, text):
    """Set markup, falling back to the source if it is broken."""
    if markdown.is_valid(text):
        widget.set_markup(text)
    else:
        widget.set_text(text)


def icon_button(icon, tooltip, callback):
    button = Gtk.Button(icon_name=icon, tooltip_text=tooltip, css_classes=["flat"])
    button.connect("clicked", lambda _b: callback())
    return button


class CodeBlock(Gtk.Box):
    def __init__(self, block):
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL, css_classes=["code-block"]
        )
        self.set_overflow(Gtk.Overflow.HIDDEN)
        header = Gtk.Box(css_classes=["code-header"])
        self.language = label(css=["caption", "dim-label"], hexpand=True)
        header.append(self.language)
        header.append(icon_button("edit-copy-symbolic", _("Copy Code"), self._copy))
        self.append(header)
        self.code = label(css=["code", "monospace"], wrap=False, selectable=True)
        self.append(
            Gtk.ScrolledWindow(
                child=self.code,
                vscrollbar_policy=Gtk.PolicyType.NEVER,
                propagate_natural_height=True,
            )
        )
        self.update(block)

    def update(self, block):
        self.language.set_text(block.language)
        self.code.set_text(block.text)

    def _copy(self):
        self.get_clipboard().set(self.code.get_text())


class MarkdownView(Gtk.Box):
    """Renders Markdown, reusing widgets so that streaming stays cheap."""

    def __init__(self, text=""):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        self.blocks = []
        self.widgets = []
        self.set_text(text)

    def set_text(self, text):
        self._set_blocks(markdown.parse(text))

    def _set_blocks(self, blocks):
        same = 0
        for old, new in zip(self.blocks, blocks, strict=False):
            if old != new:
                break
            same += 1
        # While streaming, usually only the text of the last block has grown.
        if same < len(blocks) and same < len(self.blocks):
            old, new = self.blocks[same], blocks[same]
            if (old.kind, old.level, old.marker) == (new.kind, new.level, new.marker):
                update = getattr(self.widgets[same], "update", None)
                if update:
                    update(new)
                    same += 1
        for widget in self.widgets[same:]:
            self.remove(widget)
        del self.widgets[same:]
        for block in blocks[same:]:
            widget = self._build(block)
            self.widgets.append(widget)
            self.append(widget)
        self.blocks = blocks

    def _text(self, block, css=()):
        widget = label(block.text, True, css, selectable=True)
        widget.update = lambda new: set_markup(widget, new.text)
        return widget

    def _build(self, block):
        match block.kind:
            case "code":
                return CodeBlock(block)
            case "heading":
                return self._text(block, [f"title-{min(block.level + 1, 4)}"])
            case "item":
                row = Gtk.Box(spacing=9, margin_start=6 + 18 * min(block.level, 6))
                row.append(label(block.marker, css=["dim-label"], yalign=0, wrap=False))
                text = self._text(block)
                text.set_hexpand(True)
                row.append(text)
                row.update = text.update
                return row
            case "quote":
                view = MarkdownView()
                view.add_css_class("quote")
                view._set_blocks(block.children)
                view.update = lambda new: view._set_blocks(new.children)
                return view
            case "rule":
                return Gtk.Separator()
            case "table":
                grid = Gtk.Grid(css_classes=["markdown-table"])
                for y, cells in enumerate(block.rows):
                    for x, cell in enumerate(cells):
                        text = label(
                            cell,
                            True,
                            ["heading"] if y == 0 else [],
                            selectable=True,
                            yalign=0,
                            # Without a fixed width the row height is measured for
                            # the narrowest wrapping, leaving a gap below.
                            width_chars=min(40, len(re.sub("<[^>]*>", "", cell))),
                            max_width_chars=40,
                        )
                        grid.attach(text, x, y, 1, 1)
                return Gtk.ScrolledWindow(
                    child=grid,
                    vscrollbar_policy=Gtk.PolicyType.NEVER,
                    propagate_natural_height=True,
                )
        return self._text(block)


class ToolCard(Gtk.Box):
    """One tool call with its arguments and, once finished, its result."""

    def __init__(self, call, title):
        super().__init__(css_classes=["card", "tool-card"])
        header = Gtk.Box(spacing=9)
        self.status = Gtk.Stack(valign=Gtk.Align.CENTER)
        self.status.add_named(Adw.Spinner(), "running")
        self.icon = Gtk.Image()
        self.status.add_named(self.icon, "finished")
        header.append(self.status)
        header.append(label(title, css=["heading"], wrap=False))
        details = describe_call(call["arguments"])
        summary = " ".join(details.split()) if call["arguments"] else ""
        header.append(
            label(
                summary,
                css=["dim-label"],
                wrap=False,
                ellipsize=Pango.EllipsizeMode.END,
                hexpand=True,
            )
        )
        self.body = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=9
        )
        if call["arguments"]:
            self._section(_("Arguments"), details)
        self.append(Gtk.Expander(label_widget=header, child=self.body, hexpand=True))

    def _section(self, title, text):
        self.body.append(label(title, css=["caption-heading"]))
        content = label(text, css=["monospace", "caption"], selectable=True)
        if len(text) > 1000 or text.count("\n") > 15:
            content = Gtk.ScrolledWindow(
                child=content,
                hscrollbar_policy=Gtk.PolicyType.NEVER,
                height_request=260,
            )
        self.body.append(content)

    def finish(self, text, failed):
        self.icon.set_from_icon_name(
            "dialog-warning-symbolic" if failed else "object-select-symbolic"
        )
        self.icon.set_tooltip_text(_("Failed") if failed else _("Finished"))
        self.status.set_visible_child_name("finished")
        self._section(_("Result"), text)


class MessageRow(Gtk.Box):
    """Base row. ``view`` handles the actions."""

    def __init__(self, message, view):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.message = message
        self.view = view

    def _copy(self):
        self.get_clipboard().set(self.message.content)
        self.view.toast(_("Copied"))


class UserRow(MessageRow):
    def __init__(self, message, view):
        super().__init__(message, view)
        self.set_halign(Gtk.Align.END)
        self.set_margin_start(48)
        for image in message.data.get("images", []):
            try:
                texture = Gdk.Texture.new_from_bytes(
                    GLib.Bytes.new(base64.b64decode(image))
                )
            except GLib.Error:
                continue
            picture = Gtk.Picture(
                paintable=texture,
                can_shrink=True,
                content_fit=Gtk.ContentFit.SCALE_DOWN,
                height_request=min(220, texture.get_height()),
                halign=Gtk.Align.END,
                alternative_text=_("Attached image"),
            )
            self.append(picture)
        for file in message.data.get("files", []):
            row = Gtk.Box(spacing=6, halign=Gtk.Align.END)
            row.append(Gtk.Image(icon_name="text-x-generic-symbolic"))
            row.append(label(file["name"], css=["caption"]))
            self.append(row)
        if message.content:
            self.append(
                label(
                    message.content,
                    css=["user-bubble"],
                    selectable=True,
                    halign=Gtk.Align.END,
                )
            )
        actions = Gtk.Box(halign=Gtk.Align.END)
        actions.append(icon_button("edit-copy-symbolic", _("Copy"), self._copy))
        actions.append(
            icon_button("document-edit-symbolic", _("Edit"), lambda: view.edit(message))
        )
        actions.append(
            icon_button(
                "user-bookmarks-symbolic",
                _("Save to Memory…"),
                lambda: view.remember(message.content),
            )
        )
        self.append(actions)


class AssistantRow(MessageRow):
    def __init__(self, message, view, active=False):
        super().__init__(message, view)
        self.active = active
        self.cards = {}

        self.spinner = Adw.Spinner(halign=Gtk.Align.START)
        self.append(self.spinner)

        self.thinking = label(css=["dim-label"], selectable=True)
        self.thinking_expander = Gtk.Expander(
            child=self.thinking, visible=False, label=_("Reasoning")
        )
        self.append(self.thinking_expander)

        self.text = MarkdownView()
        self.append(self.text)
        self.card_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.append(self.card_box)
        self.error = label(css=["error-card"], selectable=True, visible=False)
        self.append(self.error)

        self.unanswered = Gtk.Box(spacing=12, css_classes=["card", "tool-card"])
        self.unanswered.append(
            label(_("The model stopped without writing an answer."), hexpand=True)
        )
        self.continue_button = Gtk.Button(
            label=_("_Continue"), use_underline=True, valign=Gtk.Align.CENTER
        )
        self.continue_button.connect("clicked", lambda _b: view.continue_reply())
        self.unanswered.append(self.continue_button)
        self.append(self.unanswered)

        self.actions = Gtk.Box()
        self.copy_button = icon_button("edit-copy-symbolic", _("Copy"), self._copy)
        self.actions.append(self.copy_button)
        self.retry_button = icon_button(
            "view-refresh-symbolic", _("Regenerate"), view.regenerate
        )
        self.actions.append(self.retry_button)
        self.stats = label(
            css=["caption", "dim-label", "numeric"],
            margin_start=6,
            hexpand=True,
            wrap=False,
            ellipsize=Pango.EllipsizeMode.END,
        )
        self.actions.append(self.stats)
        self.append(self.actions)
        self.refresh()

    def set_active(self, active):
        self.active = active
        self.refresh()

    def set_last(self, last):
        self.retry_button.set_visible(last)
        self.continue_button.set_visible(last)

    def refresh(self):
        data = self.message.data
        content = self.message.content
        calls = data.get("tool_calls") or []
        self.spinner.set_visible(self.active and not content and not calls)
        thinking = data.get("thinking", "").strip()
        self.thinking_expander.set_visible(bool(thinking))
        if thinking:
            # Setting a long hidden label for every token would be wasteful.
            if self.thinking_expander.get_expanded() or not self.active:
                self.thinking.set_text(thinking)
            elif not getattr(self, "_expand_handler", None):
                self._expand_handler = self.thinking_expander.connect(
                    "notify::expanded", lambda *_a: self.refresh()
                )
            self.thinking_expander.set_label(
                _("Reasoning…") if self.active and not content else _("Reasoning")
            )
        self.text.set_text(content)
        self.text.set_visible(bool(content.strip()))
        for call in calls:
            if call["id"] not in self.cards:
                card = ToolCard(call, self.view.tool_title(call["name"]))
                self.cards[call["id"]] = card
                self.card_box.append(card)
        self.card_box.set_visible(bool(calls))
        self.error.set_visible("error" in data)
        self.error.set_text(data.get("error", ""))
        self.unanswered.set_visible("unanswered" in data)
        self.actions.set_visible(not self.active and not calls)
        self.copy_button.set_visible(bool(content))
        self.stats.set_text(self._stats_text())

    def _stats_text(self):
        data = self.message.data
        parts = [data.get("model", "")]
        stats = data.get("stats") or {}
        if stats.get("output_tokens"):
            parts.append(_("{n} tokens").format(n=stats["output_tokens"]))
        if stats.get("tokens_per_second"):
            parts.append(f"{stats['tokens_per_second']:.0f} tok/s")
        if stats.get("finish_reason") == "length":
            parts.append(_("cut off at the length limit"))
        if data.get("stopped"):
            parts.append(_("stopped"))
        return " · ".join(filter(None, parts))

    def finish_tool(self, message):
        card = self.cards.get(message.data.get("tool_call_id"))
        if card:
            card.finish(message.content, message.data.get("is_error", False))
