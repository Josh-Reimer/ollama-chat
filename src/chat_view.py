# SPDX-License-Identifier: GPL-3.0-or-later
"""One conversation: message list and composer."""

import asyncio
import base64
import os
from gettext import gettext as _

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .config import RESOURCE_PATH
from .dialogs import EditDialog, bind_personality_row, buffer_text, text_area
from .message_widgets import AssistantRow, UserRow, icon_button
from .net import NetError, spawn
from .store import Message
from .tools import describe_call
from .tools_popover import ToolsPopover

MAX_TEXT_FILE = 512 * 1024
MAX_IMAGE = 20 * 1024 * 1024
REFRESH_INTERVAL = 60  # ms between redraws while streaming


@Gtk.Template(resource_path=f"{RESOURCE_PATH}/ui/chat-view.ui")
class ChatView(Gtk.Box):
    __gtype_name__ = "OllamaChatChatView"

    stack = Gtk.Template.Child()
    personality_row = Gtk.Template.Child()
    no_models_page = Gtk.Template.Child()
    scroller = Gtk.Template.Child()
    message_box = Gtk.Template.Child()
    bottom_revealer = Gtk.Template.Child()
    bottom_button = Gtk.Template.Child()
    composer = Gtk.Template.Child()
    edit_bar = Gtk.Template.Child()
    cancel_edit_button = Gtk.Template.Child()
    attachment_box = Gtk.Template.Child()
    entry = Gtk.Template.Child()
    placeholder = Gtk.Template.Child()
    attach_button = Gtk.Template.Child()
    tools_button = Gtk.Template.Child()
    tools_content = Gtk.Template.Child()
    usage_label = Gtk.Template.Child()
    send_button = Gtk.Template.Child()

    def __init__(self, app, window, conv):
        super().__init__()
        self.app = app
        self.window = window
        self.conv = conv
        self.history = app.store.messages(conv.id) if conv.id else []
        self.rows = {}  # message id -> row
        self.task = None
        self.attachments = []
        self.editing = None
        self.allowed_tools = set()
        self.dirty = set()
        self.refresh_source = 0
        self.stick = True
        self.composing = False

        bind_personality_row(
            self.personality_row, app.store, conv.personality, self.set_personality
        )
        self.buffer = self.entry.get_buffer()
        self.buffer.connect("changed", lambda _b: self._update_composer())
        self.entry.connect("preedit-changed", self._preedit_changed)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key_pressed)
        self.entry.add_controller(keys)
        self.send_button.connect("clicked", self._send_clicked)
        self.cancel_edit_button.connect("clicked", lambda _b: self.cancel_edit())
        self.attach_button.connect("clicked", lambda _b: spawn(self._choose_files()))
        self.tools_button.set_popover(ToolsPopover(self))

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._dropped)
        self.add_controller(drop)

        adjustment = self.scroller.get_vadjustment()
        adjustment.connect("value-changed", self._scrolled)
        adjustment.connect("changed", self._content_resized)
        self.bottom_button.connect("clicked", lambda _b: self.scroll_down())

        self.reload()

    # State shown around the messages

    @property
    def running(self):
        return self.task is not None

    @property
    def model(self):
        return self.app.models.find(self.conv.provider, self.conv.model)

    def update_model(self):
        """React to a different model or a refreshed model list."""
        self._update_tools_button()
        self._update_page()
        self._update_composer()
        self._update_usage()

    def _update_page(self):
        if self.history:
            page = "messages"
        elif self.app.models_loaded and not self.app.models.all():
            page = "no-models"
        else:
            page = "welcome"
        self.stack.set_visible_child_name(page)

    def _update_composer(self):
        self.placeholder.set_visible(
            self.buffer.get_char_count() == 0 and not self.composing
        )
        has_input = bool(buffer_text(self.buffer).strip() or self.attachments)
        self.send_button.set_sensitive(
            self.running or (has_input and self.model is not None)
        )
        self.send_button.set_icon_name(
            "media-playback-stop-symbolic" if self.running else "go-up-symbolic"
        )
        self.send_button.set_tooltip_text(_("Stop") if self.running else _("Send"))

    def _update_usage(self):
        stats = next(
            (m.data["stats"] for m in reversed(self.history) if m.data.get("stats")),
            None,
        )
        model = self.model
        if not stats or not model:
            self.usage_label.set_text("")
            return
        used = stats["prompt_tokens"] + stats["output_tokens"]
        limit = model.context_length
        if model.provider == "ollama" and not model.remote:
            limit = min(
                limit or 1 << 30,
                self.conv.options.get(
                    "num_ctx", self.app.settings.get_int("context-length")
                ),
            )
        if limit:
            text = _("{used} of {limit} tokens").format(
                used=f"{used:,}", limit=f"{limit:,}"
            )
        else:
            text = _("{used} tokens").format(used=f"{used:,}")
        self.usage_label.set_text(text)
        full = bool(limit) and used > limit * 0.9
        self.usage_label.set_css_classes(
            ["caption", "numeric", "warning" if full else "dim-label"]
        )
        self.usage_label.set_tooltip_text(
            _("The context is nearly full, so the model is losing older messages")
            if full
            else _("Context used by the last request")
        )

    def set_personality(self, personality_id):
        self.conv.personality = personality_id
        if self.conv.id:
            self.app.store.save_conversation(self.conv, touch=False)

    @property
    def can_use_tools(self):
        model = self.model
        return model is None or model.capabilities is None or model.supports("tools")

    @property
    def tools_enabled(self):
        return self.conv.options.get("tools", False)

    def _update_tools_button(self):
        active = self.tools_enabled and self.can_use_tools
        self.tools_content.set_label(_("Tools On") if active else _("Tools"))
        if active:
            self.tools_button.add_css_class("tools-on")
        else:
            self.tools_button.remove_css_class("tools-on")
        self.tools_button.set_tooltip_text(
            _("Choose Tools")
            if self.can_use_tools
            else _("This model cannot use tools")
        )

    def set_tools_enabled(self, enabled):
        self.conv.options["tools"] = enabled
        self._update_tools_button()
        if self.conv.id:
            self.app.store.save_conversation(self.conv, touch=False)

    def toast(self, text):
        self.window.toast(text)

    def tool_title(self, name):
        for tool in self.app.toolbox.builtin + self.app.toolbox.memory_tools:
            if tool.name == name:
                return tool.title
        return name.replace("__", ": ")

    # Message list

    def reload(self):
        """Rebuild all rows from the history."""
        while child := self.message_box.get_first_child():
            self.message_box.remove(child)
        self.rows.clear()
        for message in self.history:
            self._add_row(message)
        self._mark_last()
        self.update_model()

    def _add_row(self, message, active=False):
        if message.role == "tool":
            for row in self.rows.values():
                if isinstance(row, AssistantRow):
                    row.finish_tool(message)
            return
        if message.role == "user":
            row = UserRow(message, self)
        else:
            row = AssistantRow(message, self, active)
        self.rows[message.id] = row
        self.message_box.append(row)

    def _mark_last(self):
        rows = [r for r in self.rows.values() if isinstance(r, AssistantRow)]
        for row in rows:
            row.set_last(row is rows[-1])

    def message_added(self, message):
        self.stack.set_visible_child_name("messages")
        self._add_row(message, active=message.role == "assistant")

    def message_changed(self, message):
        """Called for every token; redraws are batched."""
        self.dirty.add(message.id)
        if not self.refresh_source:
            self.refresh_source = GLib.timeout_add(REFRESH_INTERVAL, self._refresh)

    def _refresh(self):
        self.refresh_source = 0
        for message_id in self.dirty:
            if message_id in self.rows:
                self.rows[message_id].refresh()
        self.dirty.clear()
        return GLib.SOURCE_REMOVE

    def _scrolled(self, adjustment):
        bottom = adjustment.get_upper() - adjustment.get_page_size()
        self.stick = adjustment.get_value() >= bottom - 40
        self.bottom_revealer.set_reveal_child(not self.stick)
        self.bottom_revealer.set_can_target(not self.stick)

    def _content_resized(self, _adjustment):
        if self.stick:
            GLib.idle_add(self.scroll_down)

    def scroll_down(self):
        adjustment = self.scroller.get_vadjustment()
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        return GLib.SOURCE_REMOVE

    # Composer

    def focus_entry(self):
        self.entry.grab_focus()

    def _preedit_changed(self, _entry, preedit):
        self.composing = bool(preedit)
        self._update_composer()

    def _key_pressed(self, _controller, keyval, _code, state):
        if keyval == Gdk.KEY_Escape and self.editing:
            self.cancel_edit()
            return True
        if keyval == Gdk.KEY_v and state & Gdk.ModifierType.CONTROL_MASK:
            formats = self.get_clipboard().get_formats()
            if formats.contain_gtype(Gdk.Texture) and not formats.contain_gtype(str):
                spawn(self._paste_image())
                return True
        if keyval not in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) or self.composing:
            return False
        if state & Gdk.ModifierType.SHIFT_MASK:
            return False
        if not self.running and self.send_button.get_sensitive():
            self.send()
        return True

    def _send_clicked(self, _button):
        if self.running:
            self.stop()
        else:
            self.send()

    async def _choose_files(self):
        try:
            files = await Gtk.FileDialog(title=_("Attach Files")).open_multiple(
                self.window
            )
        except GLib.Error:
            return  # dismissed
        await self._attach_files(list(files))

    def _dropped(self, _target, files, _x, _y):
        spawn(self._attach_files(files.get_files()))
        return True

    async def _attach_files(self, files):
        for file in files:
            try:
                info = await file.query_info_async(
                    "standard::display-name,standard::size,standard::content-type",
                    Gio.FileQueryInfoFlags.NONE,
                    GLib.PRIORITY_DEFAULT,
                )
                name = info.get_display_name()
                is_image = (info.get_content_type() or "").startswith("image/")
                if info.get_size() > (MAX_IMAGE if is_image else MAX_TEXT_FILE):
                    self.toast(_("“{name}” is too large").format(name=name))
                    continue
                contents = (await file.load_bytes_async(None))[0].get_data()
                if is_image and info.get_content_type() != "image/svg+xml":
                    self._attach_image(
                        name,
                        Gdk.Texture.new_from_bytes(GLib.Bytes.new(contents)),
                        contents,
                    )
                    continue
                text = contents.decode("utf-8")
                if "\0" in text:
                    raise UnicodeError
            except GLib.Error as error:
                self.toast(error.message)
            except UnicodeError:
                self.toast(_("“{name}” is not a text or image file").format(name=name))
            else:
                self._attach({"kind": "file", "name": name, "text": text})

    async def _paste_image(self):
        try:
            texture = await self.get_clipboard().read_texture_async()
        except GLib.Error as error:
            self.toast(error.message)
            return
        self._attach_image(_("Pasted image"), texture, b"")

    def _attach_image(self, name, texture, contents):
        # Not every server decodes more than PNG and JPEG.
        if not contents.startswith((b"\x89PNG", b"\xff\xd8")):
            contents = texture.save_to_png_bytes().get_data()
        self._attach(
            {
                "kind": "image",
                "name": name,
                "data": base64.b64encode(contents).decode(),
            }
        )
        model = self.model
        if model and model.capabilities is not None and not model.supports("vision"):
            self.toast(_("{model} cannot see images").format(model=model.name))

    def _attach(self, attachment):
        self.attachments.append(attachment)
        self._show_attachments()

    def _show_attachments(self):
        while child := self.attachment_box.get_first_child():
            self.attachment_box.remove(child)
        for attachment in self.attachments:
            chip = Gtk.Box(spacing=6, css_classes=["card", "attachment"])
            is_image = attachment["kind"] == "image"
            chip.append(
                Gtk.Image(
                    icon_name="image-x-generic-symbolic"
                    if is_image
                    else "text-x-generic-symbolic"
                )
            )
            chip.append(
                Gtk.Label(label=attachment["name"], ellipsize=2, max_width_chars=24)
            )

            def remove(item=attachment):
                self.attachments.remove(item)
                self._show_attachments()

            chip.append(icon_button("window-close-symbolic", _("Remove"), remove))
            self.attachment_box.append(chip)
        self.attachment_box.set_visible(bool(self.attachments))
        self._update_composer()

    # Sending

    def send(self):
        content = buffer_text(self.buffer).strip()
        message = Message("user", content)
        images = [a["data"] for a in self.attachments if a["kind"] == "image"]
        files = [
            {"name": a["name"], "text": a["text"]}
            for a in self.attachments
            if a["kind"] == "file"
        ]
        if images:
            message.data["images"] = images
        if files:
            message.data["files"] = files
        if self.editing:
            self._truncate(self.editing)
            self.cancel_edit()
        if not self.conv.title:
            source = content or self.attachments[0]["name"]
            self.conv.title = source.split("\n")[0][:60]
        self.app.store.save_conversation(self.conv)
        self.app.store.add_message(self.conv.id, message)
        self.history.append(message)
        self.message_added(message)
        self.buffer.set_text("")
        self.attachments = []
        self._show_attachments()
        self.window.conversation_changed(self.conv)
        self._start()

    def _start(self):
        self.stick = True
        self.task = spawn(self.app.engine.run(self.conv, self.history, self))
        # Not a try/finally in a coroutine: that would be skipped if the task is
        # stopped before it first runs.
        self.task.add_done_callback(self._finished)
        self._update_composer()
        self.window.conversation_changed(self.conv)

    def _finished(self, task):
        self.task = None
        self._refresh_now()
        for row in self.rows.values():
            if isinstance(row, AssistantRow) and row.active:
                row.set_active(False)
        self._mark_last()
        self._update_composer()
        self._update_usage()
        self.window.conversation_changed(self.conv)
        if not task.cancelled() and not task.exception():
            spawn(self._after_reply())

    async def _after_reply(self):
        last = self.history[-1] if self.history else None
        if last is None or any(
            last.data.get(key) for key in ("error", "stopped", "unanswered")
        ):
            return
        self.window.notify_finished(self.conv, last)
        replies = sum(m.role == "user" for m in self.history)
        if replies == 1 and self.app.settings.get_boolean("auto-title"):
            before = self.conv.title
            title = await self.app.engine.make_title(self.conv, self.history)
            # The user may have renamed or deleted the chat in the meantime.
            if title and self.conv.title == before and self.window.owns(self):
                self.conv.title = title
                self.app.store.save_conversation(self.conv, touch=False)
                self.window.conversation_changed(self.conv)

    def _refresh_now(self):
        if self.refresh_source:
            GLib.source_remove(self.refresh_source)
        self._refresh()

    def stop(self):
        if self.task:
            self.task.cancel()

    def _truncate(self, message_id):
        self.app.store.truncate(self.conv.id, message_id)
        self.history = [m for m in self.history if m.id < message_id]
        self.reload()

    def regenerate(self):
        if self.running or self.model is None:
            return
        last_user = next((m for m in reversed(self.history) if m.role == "user"), None)
        if last_user:
            self._truncate(last_user.id + 1)
            self._start()

    def continue_reply(self):
        """Give the model another set of steps after it ended without an answer."""
        if self.running or self.model is None or not self.history:
            return
        last = self.history[-1]
        if last.data.get("unanswered"):
            self._truncate(last.id)
            self._start()

    def edit(self, message):
        if self.running:
            return
        self.editing = message.id
        self.edit_bar.set_visible(True)
        self.buffer.set_text(message.content)
        self.attachments = [
            {"kind": "file", **f} for f in message.data.get("files", [])
        ] + [
            {"kind": "image", "name": _("Image"), "data": data}
            for data in message.data.get("images", [])
        ]
        self._show_attachments()
        self.focus_entry()

    def cancel_edit(self):
        self.editing = None
        self.edit_bar.set_visible(False)
        self.buffer.set_text("")
        self.attachments = []
        self._show_attachments()

    def remember(self, text):
        def save(_name, content):
            added = self.app.store.add_memory(content)
            self.toast(_("Saved to memory") if added else _("Already in memory"))

        EditDialog(
            _("Save to Memory"),
            save,
            text,
            hint=_("Memories are included in all your chats while memory is on."),
        ).present(self.window)

    # Developer mode

    async def preview(self):
        """Show the request that sending the current input would cause."""
        history = list(self.history)
        text = buffer_text(self.buffer).strip()
        if text or self.attachments:
            data = {
                "images": [a["data"] for a in self.attachments if a["kind"] == "image"],
                "files": [a for a in self.attachments if a["kind"] == "file"],
            }
            history.append(Message("user", text, data))
        try:
            await self.app.engine.preview(self.conv, history)
        except NetError as error:
            self.toast(str(error))

    # Tool approval

    async def approve(self, tool, arguments):
        if tool.name in self.allowed_tools:
            return True
        dialog = Adw.AlertDialog(
            heading=_("Allow “{tool}”?").format(tool=tool.title),
            body=(
                _("The model wants to use a tool from {server} in “{chat}”.").format(
                    server=tool.server, chat=self.conv.title
                )
                if tool.server
                else _("The model wants to do this in “{chat}”.").format(
                    chat=self.conv.title
                )
            ),
        )
        details, buffer = text_area(describe_call(arguments), 120)
        details.get_child().set_editable(False)
        details.get_child().set_monospace(True)
        dialog.set_extra_child(details)
        dialog.add_response("deny", _("_Deny"))
        # Commands and overwritten files differ too much for a blanket permission.
        if tool.name not in ("run_command", "write_file"):
            dialog.add_response("always", _("Allow in This _Chat"))
        dialog.add_response("allow", _("_Allow Once"))
        dialog.set_close_response("deny")
        dialog.set_default_response("deny")
        future = asyncio.get_running_loop().create_future()

        def responded(_dialog, response):
            if not future.done():
                future.set_result(response)

        dialog.connect("response", responded)
        dialog.present(self.window)
        self.window.notify_approval(self.conv, tool)
        try:
            response = await future
        except asyncio.CancelledError:
            dialog.force_close()
            raise
        if response == "always":
            self.allowed_tools.add(tool.name)
        return response in ("allow", "always")

    def export_markdown(self):
        lines = [f"# {self.conv.title}", ""]
        for message in self.history:
            if message.role == "user":
                lines += [f"## {_('You')}", ""]
                lines += [f"*{f['name']}*" for f in message.data.get("files", [])]
            elif message.role == "assistant" and message.content:
                lines += [f"## {message.data.get('model') or _('Assistant')}", ""]
            else:
                continue
            lines += [message.content, ""]
        return "\n".join(lines)


def safe_filename(title):
    return (title.replace(os.sep, "-").strip(". ") or _("Chat"))[:80] + ".md"
