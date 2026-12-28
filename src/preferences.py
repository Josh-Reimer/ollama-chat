# SPDX-License-Identifier: GPL-3.0-or-later
from gettext import gettext as _

from gi.repository import Adw, Gio, GLib, Gtk

from .dialogs import EditDialog, bind_personality_row, buffer_text, text_area
from .net import spawn


def _button_row(title, callback, icon="list-add-symbolic"):
    row = Adw.ButtonRow(title=title, use_underline=True, start_icon_name=icon)
    row.connect("activated", lambda _r: callback())
    return row


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, app, page=None):
        super().__init__(
            title=_("Preferences"), content_height=680, search_enabled=True
        )
        self.app = app
        self.settings = app.settings
        self.store = app.store
        self._handlers = [app.connect("models-changed", lambda _a: self._show_status())]
        self.connect("closed", self._closed)
        self.add(self._models_page())
        self.add(self._prompt_page())
        self.add(self._tools_page())
        self.add(self._memory_page())
        self._show_status()
        if page:
            self.set_visible_page_name(page)

    def _closed(self, _dialog):
        for handler in self._handlers:
            self.app.disconnect(handler)

    def _switch(self, key, title, subtitle=""):
        row = Adw.SwitchRow(title=title, subtitle=subtitle, use_underline=True)
        self.settings.bind(key, row, "active", Gio.SettingsBindFlags.DEFAULT)
        return row

    # Models

    def _models_page(self):
        page = Adw.PreferencesPage(
            title=_("Models"), icon_name="network-server-symbolic", name="models"
        )
        self.status = {}

        group = Adw.PreferencesGroup(
            title=_("Ollama Cloud"),
            description=_("Large models that run on Ollama’s servers"),
        )
        group.add(self._provider_switch("cloud-enabled", "ollama-cloud"))
        group.add(self._key_row("ollama-cloud", _("API _Key")))
        link = Adw.ActionRow(
            title=_("_Get an API Key"),
            subtitle="ollama.com/settings/keys",
            use_underline=True,
            activatable=True,
        )
        link.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
        link.connect(
            "activated",
            lambda _r: Gtk.UriLauncher(uri="https://ollama.com/settings/keys").launch(
                self.app.window, None, None
            ),
        )
        group.add(link)
        page.add(group)

        group = Adw.PreferencesGroup(
            title=_("Ollama"), description=_("Models on this computer or your network")
        )
        group.add(self._provider_switch("ollama-enabled", "ollama"))
        group.add(self._url_row("ollama-url"))
        context = Adw.SpinRow(
            title=_("Context _Length"),
            subtitle=_("Tokens the model can see at once. More needs more memory."),
            use_underline=True,
            adjustment=Gtk.Adjustment(
                lower=1024, upper=1048576, step_increment=1024, page_increment=8192
            ),
        )
        self.settings.bind(
            "context-length", context, "value", Gio.SettingsBindFlags.DEFAULT
        )
        group.add(context)
        page.add(group)

        group = Adw.PreferencesGroup(
            title=_("LM Studio"),
            description=_(
                "Also works with other servers that offer an OpenAI-style API"
            ),
        )
        group.add(self._provider_switch("lmstudio-enabled", "lmstudio"))
        group.add(self._url_row("lmstudio-url"))
        group.add(self._key_row("lmstudio", _("API _Key (Optional)")))
        page.add(group)
        return page

    def _provider_switch(self, key, provider_id):
        row = self._switch(key, _("_Enabled"))
        # Refresh after the binding has stored the new value.
        row.connect(
            "notify::active",
            lambda *_a: GLib.idle_add(self.app.activate_action, "refresh-models"),
        )
        self.status[provider_id] = row
        return row

    def _show_status(self):
        registry = self.app.models
        for provider_id, row in self.status.items():
            error = registry.errors.get(provider_id)
            if provider_id not in registry.providers:
                text = ""
            elif error == "no-key":
                text = _("Needs an API key")
            elif error:
                text = GLib.markup_escape_text(error)
            else:
                count = len(registry.models.get(provider_id, []))
                text = _("{n} models available").format(n=count)
            row.set_subtitle(text)

    def _key_row(self, provider_id, title):
        row = Adw.PasswordEntryRow(
            title=title,
            use_underline=True,
            text=self.app.keys.keys.get(provider_id, ""),
            show_apply_button=True,
        )

        async def save():
            stored = await self.app.keys.set(provider_id, row.get_text().strip())
            if not stored:
                self.add_toast(
                    Adw.Toast(title=_("No keyring found. The key is lost on exit."))
                )
            self.app.activate_action("refresh-models")

        row.connect("apply", lambda _r: spawn(save()))
        return row

    def _url_row(self, key, refresh_models=True):
        row = Adw.EntryRow(
            title=_("_Address"),
            use_underline=True,
            text=self.settings.get_string(key),
            show_apply_button=True,
            input_purpose=Gtk.InputPurpose.URL,
        )

        def apply(_row):
            text = row.get_text().strip()
            if not text:
                self.settings.reset(key)
                row.set_text(self.settings.get_string(key))
            else:
                self.settings.set_string(key, text)
            if refresh_models:
                self.app.activate_action("refresh-models")

        row.connect("apply", apply)
        return row

    # Prompt

    def _prompt_page(self):
        page = Adw.PreferencesPage(
            title=_("Prompt"), icon_name="document-edit-symbolic", name="prompt"
        )
        group = Adw.PreferencesGroup(
            title=_("System Prompt"),
            description=_("Standing instructions sent at the start of every chat"),
        )
        reset = Gtk.Button(
            icon_name="edit-undo-symbolic",
            tooltip_text=_("Restore Default"),
            valign=Gtk.Align.CENTER,
            css_classes=["flat"],
        )
        group.set_header_suffix(reset)
        area, buffer = text_area(self.settings.get_string("system-prompt"), 130)
        buffer.connect(
            "changed",
            lambda b: self.settings.set_string("system-prompt", buffer_text(b)),
        )

        def restore(_button):
            self.settings.reset("system-prompt")
            buffer.set_text(self.settings.get_string("system-prompt"))

        reset.connect("clicked", restore)
        group.add(area)
        page.add(group)

        self.personality_group = Adw.PreferencesGroup(
            title=_("Personality"),
            description=_("Sets the tone, and is added after the system prompt"),
        )
        self.personality_rows = []
        self._show_personalities()
        page.add(self.personality_group)

        group = Adw.PreferencesGroup(title=_("New Chats"))
        group.add(
            self._switch(
                "auto-title",
                _("_Name Chats Automatically"),
                _("Sends one extra request after the first reply"),
            )
        )
        group.add(self._switch("include-date", _("Include Today’s _Date")))
        group.add(self._switch("tools-by-default", _("Turn On _Tools")))
        page.add(group)
        return page

    def _show_personalities(self):
        group = self.personality_group
        for row in self.personality_rows:
            group.remove(row)
        default = Adw.ComboRow(title=_("_Default for New Chats"), use_underline=True)
        bind_personality_row(
            default,
            self.store,
            self.settings.get_string("personality"),
            lambda value: self.settings.set_string("personality", value),
        )
        self.personality_rows = [default]
        for item in self.store.personalities():
            row = self._editable_row(
                item["name"],
                item["prompt"],
                lambda item=item: self._edit_personality(item),
                lambda item=item: self._delete_personality(item),
            )
            self.personality_rows.append(row)
        self.personality_rows.append(
            _button_row(_("_New Personality…"), self._edit_personality)
        )
        for row in self.personality_rows:
            group.add(row)

    def _editable_row(self, title, subtitle, edit, delete):
        row = Adw.ActionRow(
            title=title, subtitle=subtitle, use_markup=False, subtitle_lines=2
        )
        for icon, tooltip, callback in (
            ("document-edit-symbolic", _("Edit"), edit),
            ("user-trash-symbolic", _("Delete"), delete),
        ):
            button = Gtk.Button(
                icon_name=icon,
                tooltip_text=tooltip,
                valign=Gtk.Align.CENTER,
                css_classes=["flat"],
            )
            button.connect("clicked", lambda _b, run=callback: run())
            row.add_suffix(button)
        return row

    def _edit_personality(self, item=None):
        def save(name, prompt):
            self.store.save_personality(name, prompt, item and item["id"])
            self._show_personalities()

        EditDialog(
            _("Edit Personality") if item else _("New Personality"),
            save,
            item["prompt"] if item else "",
            name=item["name"] if item else "",
            hint=_("Describe how the model should behave and write."),
        ).present(self)

    def _delete_personality(self, item):
        self.store.delete_personality(item["id"])
        if self.settings.get_string("personality") == item["id"]:
            self.settings.reset("personality")
        self._show_personalities()

    # Tools

    def _tools_page(self):
        page = Adw.PreferencesPage(
            title=_("Tools"),
            icon_name="applications-engineering-symbolic",
            name="tools",
        )
        group = Adw.PreferencesGroup(
            title=_("Built-In Tools"),
            description=_(
                "Offered to the model in chats where the Tools button is on. Results "
                "are sent to the model, which may run on a remote server."
            ),
        )
        for tool in self.app.toolbox.builtin:
            row = Adw.SwitchRow(
                title=tool.title,
                subtitle=tool.subtitle,
                active=self.app.toolbox.is_enabled(tool.name),
            )
            row.connect(
                "notify::active",
                lambda row, _p, name=tool.name: self.app.toolbox.set_enabled(
                    name, row.get_active()
                ),
            )
            group.add(row)
        page.add(group)

        page.add(self._search_group())

        self.mcp_group = Adw.PreferencesGroup(
            title=_("MCP Servers"),
            description=_(
                "Programs that add more tools through the Model Context Protocol. They "
                "run with your permissions, so only add ones you trust."
            ),
        )
        self.mcp_rows = []
        self._show_mcp_servers()
        page.add(self.mcp_group)

        group = Adw.PreferencesGroup(title=_("Limits"))
        rounds = Adw.SpinRow(
            title=_("_Steps per Reply"),
            subtitle=_("How often the model may use tools before it has to answer"),
            use_underline=True,
            adjustment=Gtk.Adjustment(
                lower=1, upper=50, step_increment=1, page_increment=5
            ),
        )
        self.settings.bind(
            "max-tool-rounds", rounds, "value", Gio.SettingsBindFlags.DEFAULT
        )
        group.add(rounds)
        page.add(group)
        return page

    def _search_group(self):
        group = Adw.PreferencesGroup(
            title=_("Web Search"),
            description=_(
                "Searches leave this computer, also with local models. SearXNG passes "
                "them on to several search engines."
            ),
        )
        providers = ["bundled", "searxng", "ollama"]
        service = Adw.ComboRow(
            title=_("Search Ser_vice"),
            use_underline=True,
            model=Gtk.StringList.new(
                [_("Built-In SearXNG"), _("Other SearXNG Server"), "Ollama"]
            ),
            selected=providers.index(self.settings.get_string("search-provider")),
        )
        address = self._url_row("searxng-url", refresh_models=False)
        hint = Adw.ActionRow(
            title=_("Server Setup"),
            subtitle=_(
                "SearXNG must allow JSON: add “json” to “formats” in the “search” "
                "section of its settings.yml. Most public servers do not allow it."
            ),
        )

        test = Adw.ActionRow(title=_("Test Search"))
        button = Gtk.Button(label=_("_Test"), use_underline=True)
        button.set_valign(Gtk.Align.CENTER)
        button.connect("clicked", lambda _b: spawn(self._test_search(test, button)))
        test.add_suffix(button)

        def show_details():
            provider = providers[service.get_selected()]
            address.set_visible(provider == "searxng")
            hint.set_visible(provider == "searxng")
            service.set_subtitle(
                {
                    "bundled": _("Runs on this computer while the app is open"),
                    "searxng": _("A server that you or someone else runs"),
                    "ollama": _("Needs an Ollama API key"),
                }[provider]
            )
            test.set_subtitle(_("Sends one search to the selected service"))

        def selected(_row, _pspec):
            self.settings.set_string(
                "search-provider", providers[service.get_selected()]
            )
            show_details()

        service.connect("notify::selected", selected)
        show_details()
        for row in service, address, hint, test:
            group.add(row)
        return group

    async def _test_search(self, row, button):
        button.set_sensitive(False)
        row.set_subtitle(_("Searching…"))
        tool = next(t for t in self.app.toolbox.builtin if t.name == "web_search")
        text, failed = await self.app.toolbox.run(tool, {"query": "GNOME"})
        if failed:
            row.set_subtitle(GLib.markup_escape_text(text))
        else:
            row.set_subtitle(_("Search works"))
        button.set_sensitive(True)

    def _show_mcp_servers(self):
        for row in self.mcp_rows:
            self.mcp_group.remove(row)
        self.mcp_rows = []
        for item in self.store.mcp_servers():
            running = self.app.mcp.servers.get(item["id"])
            subtitle = item["command"]
            if item["id"] in self.app.mcp.errors:
                subtitle = _("Failed: {error}").format(
                    error=self.app.mcp.errors[item["id"]]
                )
            elif running:
                subtitle = _("Running, {n} tools").format(n=len(running.tools))
            self.mcp_rows.append(
                self._editable_row(
                    item["name"],
                    subtitle,
                    lambda item=item: self._edit_mcp_server(item),
                    lambda item=item: self._delete_mcp_server(item),
                )
            )
        self.mcp_rows.append(_button_row(_("_Add Server…"), self._edit_mcp_server))
        for row in self.mcp_rows:
            self.mcp_group.add(row)

    def _mcp_changed(self):
        async def refresh():
            await self.app.mcp.refresh()
            self._show_mcp_servers()

        self._show_mcp_servers()
        spawn(refresh())

    def _edit_mcp_server(self, item=None):
        def save(name, command):
            self.store.save_mcp_server(name, command, server_id=item and item["id"])
            self._mcp_changed()

        EditDialog(
            _("Edit Server") if item else _("Add Server"),
            save,
            item["command"] if item else "",
            name=item["name"] if item else "",
            hint=_("Command line that starts the server, for example:")
            + "\nnpx -y @modelcontextprotocol/server-filesystem ~/Documents",
        ).present(self)

    def _delete_mcp_server(self, item):
        self.store.delete_mcp_server(item["id"])
        self._mcp_changed()

    # Memory

    def _memory_page(self):
        page = Adw.PreferencesPage(
            title=_("Memory"), icon_name="user-bookmarks-symbolic", name="memory"
        )
        group = Adw.PreferencesGroup(
            description=_(
                "Memories are stored on this computer and sent along with your chats, "
                "including those with cloud models."
            )
        )
        group.add(self._switch("memory-enabled", _("Use _Memory")))
        group.add(
            self._switch(
                "memory-tools",
                _("Let the Model _Save Memories"),
                _("Needs a model that can use tools"),
            )
        )
        page.add(group)

        self.memory_group = Adw.PreferencesGroup(title=_("Saved Memories"))
        self.memory_rows = []
        self._show_memories()
        page.add(self.memory_group)
        return page

    def _show_memories(self):
        for row in self.memory_rows:
            self.memory_group.remove(row)
        memories = self.store.memories()
        self.memory_rows = [
            self._editable_row(
                memory.content,
                _("Saved by the model") if memory.source == "model" else "",
                lambda memory=memory: self._edit_memory(memory),
                lambda memory=memory: self._delete_memory(memory),
            )
            for memory in memories
        ]
        self.memory_rows.append(_button_row(_("_Add Memory…"), self._edit_memory))
        if memories:
            clear = _button_row(
                _("_Delete All…"), self._confirm_clear, "user-trash-symbolic"
            )
            clear.add_css_class("destructive-action")
            self.memory_rows.append(clear)
        for row in self.memory_rows:
            self.memory_group.add(row)

    def _edit_memory(self, memory=None):
        def save(_name, text):
            if memory:
                self.store.update_memory(memory.id, text)
            else:
                self.store.add_memory(text)
            self._show_memories()

        EditDialog(
            _("Edit Memory") if memory else _("Add Memory"),
            save,
            memory.content if memory else "",
            hint=_("One short fact, such as “I use Debian and prefer Python.”"),
        ).present(self)

    def _delete_memory(self, memory):
        self.store.delete_memory(memory.id)
        self._show_memories()

    def _confirm_clear(self):
        dialog = Adw.AlertDialog(
            heading=_("Delete All Memories?"), body=_("This cannot be undone.")
        )
        dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("delete", _("_Delete All"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def responded(_dialog, response):
            if response == "delete":
                self.store.clear_memories()
                self._show_memories()

        dialog.connect("response", responded)
        dialog.present(self)
