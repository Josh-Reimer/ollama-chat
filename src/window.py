# SPDX-License-Identifier: GPL-3.0-or-later
"""Main window: chat list, header and the visible conversation."""

import datetime
from gettext import gettext as _

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .chat_view import ChatView, safe_filename
from .config import RESOURCE_PATH
from .dev_panel import DevPanel  # noqa: F401 - used by the template
from .dialogs import ChatSettingsDialog
from .model_picker import ModelPicker  # noqa: F401 - used by the template
from .net import NetError, spawn
from .store import Conversation


def date_group(timestamp):
    then = datetime.date.fromtimestamp(timestamp)
    days = (datetime.date.today() - then).days
    if days <= 0:
        return _("Today")
    if days == 1:
        return _("Yesterday")
    if days < 7:
        return _("Last 7 Days")
    if days < 30:
        return _("Last 30 Days")
    return then.strftime("%B %Y")


class ChatRow(Gtk.ListBoxRow):
    def __init__(self, conv, running):
        super().__init__()
        self.conv = conv
        box = Gtk.Box(spacing=6)
        self.label = Gtk.Label(label=conv.title, xalign=0, hexpand=True, ellipsize=3)
        self.spinner = Adw.Spinner(visible=running)
        box.append(self.label)
        box.append(self.spinner)
        self.set_child(box)
        self.set_tooltip_text(conv.title)


@Gtk.Template(resource_path=f"{RESOURCE_PATH}/ui/window.ui")
class Window(Adw.ApplicationWindow):
    __gtype_name__ = "OllamaChatWindow"

    toasts = Gtk.Template.Child()
    split_view = Gtk.Template.Child()
    dev_split = Gtk.Template.Child()
    dev_button = Gtk.Template.Child()
    dev_panel = Gtk.Template.Child()
    search_bar = Gtk.Template.Child()
    search_button = Gtk.Template.Child()
    search_entry = Gtk.Template.Child()
    sidebar_stack = Gtk.Template.Child()
    sidebar_empty = Gtk.Template.Child()
    chat_list = Gtk.Template.Child()
    chat_stack = Gtk.Template.Child()
    chat_menu = Gtk.Template.Child()
    content_page = Gtk.Template.Child()
    model_picker = Gtk.Template.Child()

    def __init__(self, app):
        super().__init__(application=app)
        if app.profile:
            self.add_css_class("devel")
        self.app = app
        self.view = None
        self.views = {}  # conversation id -> ChatView; keeps replies running
        settings = app.settings
        for key, name in (
            ("window-width", "default-width"),
            ("window-height", "default-height"),
            ("window-maximized", "maximized"),
        ):
            settings.bind(key, self, name, Gio.SettingsBindFlags.DEFAULT)

        for name, callback, accels in (
            ("new-chat", self.new_chat, ["<Ctrl>n"]),
            ("search", self._search, ["<Ctrl>f"]),
            ("chat-settings", self._chat_settings, ["<Ctrl>period"]),
            ("rename-chat", self._rename, ["F2"]),
            ("export-chat", lambda: spawn(self._export()), ["<Ctrl>e"]),
            ("delete-chat", self._delete, []),
            ("stop", lambda: self.view.stop(), ["<Ctrl>Escape"]),
            ("preview-prompt", self._preview, ["<Ctrl><Shift>p"]),
        ):
            action = Gio.SimpleAction(name=name)
            action.connect("activate", lambda _a, _p, run=callback: run())
            self.add_action(action)
            app.set_accels_for_action(f"win.{name}", accels)

        self.chat_list.set_header_func(self._row_header)
        self.chat_list.connect("row-activated", self._row_activated)
        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.connect("pressed", lambda _g, _n, x, y: self._context_menu(x, y))
        self.chat_list.add_controller(click)
        press = Gtk.GestureLongPress(touch_only=True)
        press.connect("pressed", lambda _g, x, y: self._context_menu(x, y))
        self.chat_list.add_controller(press)
        self.search_bar.connect_entry(self.search_entry)
        self.search_entry.connect("search-changed", lambda _e: self.reload_list())

        self.model_picker.connect("picked", self._model_picked)
        self.dev_panel.set_log(app.devlog)
        settings.connect("changed::developer-mode", self._developer_mode_changed)
        self._developer_mode_changed()
        self.new_chat()

    # Chats

    def new_chat(self):
        settings = self.app.settings
        conv = Conversation(
            provider=settings.get_string("last-provider"),
            model=settings.get_string("last-model"),
            personality=settings.get_string("personality"),
            options={"tools": settings.get_boolean("tools-by-default")},
        )
        self._show(ChatView(self.app, self, conv))
        self.reload_list()

    def _show(self, view):
        self.view = view
        if view.get_parent() is None:
            self.chat_stack.add_child(view)
        self.chat_stack.set_visible_child(view)
        for conv_id, other in list(self.views.items()):
            if other is not view and not other.running:
                del self.views[conv_id]
        for page in list(self.chat_stack.get_pages()):
            other = page.get_child()
            if other is not view and not other.running:
                self.chat_stack.remove(other)
        if view.conv.id:
            self.views[view.conv.id] = view
        self.split_view.set_show_content(True)
        self._pick_default_model()
        self._update_header()
        self._describe_model()
        view.focus_entry()

    def _row_activated(self, _list, row):
        if self.view.conv.id == row.conv.id:
            self.split_view.set_show_content(True)
            return
        self._show(self.views.get(row.conv.id) or ChatView(self.app, self, row.conv))

    def owns(self, view):
        """Whether the conversation of this view still exists."""
        return self.views.get(view.conv.id) is view or self.view is view

    def conversation_changed(self, conv):
        if self.view.conv is conv:
            self.views[conv.id] = self.view
        self._update_header()
        self.reload_list()

    def reload_list(self):
        query = self.search_entry.get_text().strip()
        self.chat_list.remove_all()
        selected = None
        for conv in self.app.store.conversations(query):
            view = self.views.get(conv.id)
            row = ChatRow(conv, view is not None and view.running)
            self.chat_list.append(row)
            if self.view and conv.id == self.view.conv.id:
                selected = row
        self.chat_list.select_row(selected)
        empty = self.chat_list.get_row_at_index(0) is None
        self.sidebar_stack.set_visible_child_name("empty" if empty else "list")
        self.sidebar_empty.set_title(
            _("No Results Found") if query else _("No Chats Yet")
        )
        self.sidebar_empty.set_icon_name(
            "edit-find-symbolic" if query else "chat-message-new-symbolic"
        )

    def _row_header(self, row, before):
        group = date_group(row.conv.updated)
        if before is not None and date_group(before.conv.updated) == group:
            row.set_header(None)
            return
        row.set_header(
            Gtk.Label(
                label=group,
                xalign=0,
                margin_top=9,
                margin_bottom=3,
                margin_start=12,
                css_classes=["caption-heading", "dim-label"],
            )
        )

    def _context_menu(self, x, y):
        row = self.chat_list.get_row_at_y(int(y))
        if row is None:
            return
        self._row_activated(self.chat_list, row)
        self.chat_list.select_row(row)
        popover = Gtk.PopoverMenu.new_from_model(self.chat_menu)
        popover.set_parent(self.chat_list)
        popover.set_has_arrow(False)
        popover.set_halign(Gtk.Align.START)
        rectangle = Gdk.Rectangle()
        rectangle.x, rectangle.y = int(x), int(y)
        popover.set_pointing_to(rectangle)
        # Unparent later: the chosen action only runs after "closed".
        popover.connect("closed", lambda p: GLib.idle_add(p.unparent))
        popover.popup()

    def _update_header(self):
        conv = self.view.conv
        self.model_picker.set_current(conv.model)
        self.content_page.set_title(conv.title or _("New Chat"))
        for name in ("rename-chat", "export-chat", "delete-chat"):
            self.lookup_action(name).set_enabled(bool(conv.id))

    def _search(self):
        self.split_view.set_show_content(False)
        self.search_button.set_active(True)
        self.search_entry.grab_focus()

    def _rename(self):
        view = self.view
        entry = Gtk.Entry(text=view.conv.title, activates_default=True)
        dialog = Adw.AlertDialog(heading=_("Rename Chat"), extra_child=entry)
        dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("rename", _("_Rename"))
        dialog.set_response_appearance("rename", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("rename")
        dialog.set_focus(entry)

        def responded(_dialog, response):
            title = entry.get_text().strip()
            if response == "rename" and title:
                view.conv.title = title
                self.app.store.save_conversation(view.conv, touch=False)
                self.conversation_changed(view.conv)

        dialog.connect("response", responded)
        dialog.present(self)

    async def _export(self):
        view = self.view
        dialog = Gtk.FileDialog(
            title=_("Export Chat"), initial_name=safe_filename(view.conv.title)
        )
        try:
            file = await dialog.save(self)
        except GLib.Error:
            return  # dismissed
        try:
            await file.replace_contents_async(
                view.export_markdown().encode(),
                None,
                False,
                Gio.FileCreateFlags.REPLACE_DESTINATION,
            )
        except GLib.Error as error:
            self.toast(error.message)
        else:
            self.toast(_("Chat exported"))

    def _delete(self):
        view = self.view
        conv = view.conv
        view.stop()
        messages = self.app.store.delete_conversation(conv)
        self.views.pop(conv.id, None)
        self.new_chat()
        toast = Adw.Toast(
            title=_("“{title}” deleted").format(
                title=GLib.markup_escape_text(conv.title)
            ),
            button_label=_("_Undo"),
        )

        def undo(_toast):
            self.app.store.restore_conversation(conv, messages)
            self._show(ChatView(self.app, self, conv))
            self.reload_list()

        toast.connect("button-clicked", undo)
        self.toasts.add_toast(toast)

    def _chat_settings(self):
        ChatSettingsDialog(
            self.view, self.app.settings, self.app.store, self.view.model
        ).present(self)

    # Models

    def models_changed(self):
        self.model_picker.set_registry(self.app.models)
        self._pick_default_model()
        self._update_header()
        for page in self.chat_stack.get_pages():
            page.get_child().update_model()
        self._describe_model()

    def _pick_default_model(self):
        """Give a new chat a model that exists."""
        view = self.view
        models = self.app.models.all()
        if view.model is None and not view.history and models:
            view.conv.provider = models[0].provider
            view.conv.model = models[0].name

    def _model_picked(self, _picker, provider, name):
        conv = self.view.conv
        conv.provider, conv.model = provider, name
        if conv.id:
            self.app.store.save_conversation(conv, touch=False)
        self.app.settings.set_string("last-provider", provider)
        self.app.settings.set_string("last-model", name)
        self._update_header()
        self._describe_model()
        self.view.focus_entry()

    def _describe_model(self):
        view = self.view
        view.update_model()

        async def describe():
            provider = self.app.models.provider(view.conv.provider)
            model = view.model
            if provider and model:
                try:
                    await provider.describe(model)
                except NetError:
                    return  # sending will report the problem
                view.update_model()

        spawn(describe())

    # Developer mode

    def _developer_mode_changed(self, *_args):
        enabled = self.app.settings.get_boolean("developer-mode")
        self.dev_button.set_visible(enabled)
        self.dev_split.set_show_sidebar(enabled)

    def _preview(self):
        if not self.app.settings.get_boolean("developer-mode"):
            self.app.settings.set_boolean("developer-mode", True)
        self.dev_split.set_show_sidebar(True)
        spawn(self.view.preview())

    # Messages to the user

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, use_markup=False))

    def notify_finished(self, conv, message):
        self._notify(conv, conv.title, message.content[:200])

    def notify_approval(self, conv, tool):
        self._notify(
            conv,
            conv.title,
            _("Waiting for permission: {tool}").format(tool=tool.title),
        )

    def _notify(self, conv, title, body):
        if self.is_active():
            return
        notification = Gio.Notification.new(title)
        notification.set_body(body)
        notification.set_default_action("app.activate")
        self.app.send_notification(conv.id, notification)
