# SPDX-License-Identifier: GPL-3.0-or-later
"""Developer mode: shows what the model really receives and returns."""

import time
from gettext import gettext as _

from gi.repository import Adw, Gtk

from .config import RESOURCE_PATH
from .devlog import RequestRecord, to_json


@Gtk.Template(resource_path=f"{RESOURCE_PATH}/ui/dev-panel.ui")
class DevPanel(Adw.Bin):
    __gtype_name__ = "OllamaChatDevPanel"

    stack = Gtk.Template.Child()
    pages = Gtk.Template.Child()
    record_list = Gtk.Template.Child()
    note = Gtk.Template.Child()
    copy_button = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.record = None
        self.handler = 0
        self.buffers = {}
        for name, title in (
            ("prompt", _("Prompt")),
            ("parts", _("Parts")),
            ("request", _("Request")),
            ("response", _("Response")),
        ):
            view = Gtk.TextView(
                editable=False,
                monospace=True,
                wrap_mode=Gtk.WrapMode.WORD_CHAR,
                top_margin=12,
                bottom_margin=12,
                left_margin=12,
                right_margin=12,
            )
            view.add_css_class("inspector")
            self.buffers[name] = view.get_buffer()
            self.pages.add_titled(Gtk.ScrolledWindow(child=view), name, title)
        self.pages.connect("notify::visible-child-name", lambda *_a: self._show_note())
        self.copy_button.connect("clicked", self._copy)

        factory = Gtk.SignalListItemFactory()
        factory.connect(
            "setup", lambda _f, item: item.set_child(Gtk.Label(xalign=0, ellipsize=3))
        )
        factory.connect(
            "bind",
            lambda _f, item: item.get_child().set_text(self._title(item.get_item())),
        )
        self.record_list.set_factory(factory)
        self.record_list.connect("notify::selected-item", self._selected)

    def set_log(self, devlog):
        self.record_list.set_model(devlog.records)
        devlog.records.connect("items-changed", self._items_changed)
        self._items_changed(devlog.records)

    def _items_changed(self, records, *_args):
        self.stack.set_visible_child_name("record" if len(records) else "empty")
        self.copy_button.set_sensitive(len(records) > 0)
        if len(records):
            # Follow the latest request, but not the ones made for chat titles.
            latest = next((i for i, r in enumerate(records) if r.kind != "title"), 0)
            self.record_list.set_selected(latest)
            self._selected()

    @staticmethod
    def _title(record: RequestRecord):
        kind = {
            "chat": _("Chat"),
            "title": _("Chat title"),
            "preview": _("Preview, not sent"),
        }[record.kind]
        clock = time.strftime("%H:%M:%S", time.localtime(record.time))
        return f"{clock}  {kind}  ·  {record.model}"

    def _selected(self, *_args):
        record = self.record_list.get_selected_item()
        if record is self.record:
            return
        if self.record:
            self.record.disconnect(self.handler)
        self.record = record
        if record:
            self.handler = record.connect("changed", lambda _r: self.refresh())
            self.refresh()

    def refresh(self):
        record = self.record
        self.buffers["prompt"].set_text(record.rendered or record.transcript())
        self.buffers["parts"].set_text(self._parts(record))
        self.buffers["request"].set_text(record.request_text())
        self.buffers["response"].set_text(self._response(record))
        self._show_note()

    @staticmethod
    def _parts(record):
        """Where each piece of the system message came from."""
        if record.prompt is None:
            return record.transcript()
        parts = [
            f"━━ {label} · {len(text)} characters ━━\n{text}"
            for label, text in record.prompt.sections
        ] or ["No system message is sent."]
        tools = [t["function"] for t in record.body.get("tools", [])]
        if tools:
            names = "\n".join(f"- {t['name']}: {t['description']}" for t in tools)
            parts.append(f"━━ Tools · {len(tools)} ━━\n{names}")
        sent = sum(m["role"] != "system" for m in record.body["messages"])
        parts.append(f"━━ Conversation ━━\n{sent} messages")
        return "\n\n".join(parts)

    @staticmethod
    def _response(record):
        parts = []
        if record.error:
            parts.append(f"Error: {record.error}")
        if record.stats:
            parts.append(to_json(record.stats))
        parts.append("\n".join(record.raw) or "No response data.")
        return "\n\n".join(parts)

    def _show_note(self):
        record = self.record
        if record is None:
            return
        page = self.pages.get_visible_child_name()
        if page == "prompt":
            if record.rendered:
                text = _(
                    "The exact text given to the model, after the server applied its "
                    "chat template and dropped messages that did not fit."
                )
            elif record.render_note == "server":
                text = _(
                    "{provider} does not reveal the text after its chat template is "
                    "applied. These are all the messages it was sent."
                ).format(provider=record.provider)
            elif record.kind == "title" or not record.render_note:
                text = _(
                    "The messages as sent. The templated text is only fetched for "
                    "chats while developer mode is on."
                )
            else:
                text = _(
                    "The server could not show its templated prompt ({reason}). These "
                    "are all the messages it was sent."
                ).format(reason=record.render_note)
        elif page == "parts":
            text = _("What the app put into the request, and where it came from.")
            if record.prompt and record.prompt.memories_total:
                text += " " + _("{used} of {total} memories are included.").format(
                    used=record.prompt.memories_used,
                    total=record.prompt.memories_total,
                )
        elif page == "request":
            text = _("The HTTP request. API keys are hidden and images shortened.")
        else:
            text = _("Token counts and timing, then the data as it was received.")
        self.note.set_text(text)

    def _copy(self, _button):
        buffer = self.buffers[self.pages.get_visible_child_name()]
        self.get_clipboard().set(buffer.get_text(*buffer.get_bounds(), False))
