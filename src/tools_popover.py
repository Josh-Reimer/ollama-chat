# SPDX-License-Identifier: GPL-3.0-or-later
"""The menu behind the Tools button."""

from gettext import gettext as _

from gi.repository import Adw, Gtk


class ToolsPopover(Gtk.Popover):
    """Turns tools on for one chat, and picks which ones are offered."""

    def __init__(self, view):
        super().__init__(width_request=340)
        self.view = view
        self.app = view.app
        self.connect("map", lambda _p: self._show())

    def _show(self):
        toolbox = self.app.toolbox
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=6,
            margin_bottom=6,
            margin_start=6,
            margin_end=6,
        )
        usable = self.view.can_use_tools
        master = Adw.SwitchRow(
            title=_("_Use Tools in This Chat"),
            subtitle=""
            if usable
            else _("This model cannot use tools. Pick another one to use them."),
            use_underline=True,
            active=self.view.tools_enabled,
            sensitive=usable,
        )
        group = Adw.PreferencesGroup()
        group.add(master)
        box.append(group)

        tools = Adw.PreferencesGroup(
            title=_("Tools"), description=_("This choice applies to all chats")
        )
        for tool in toolbox.builtin:
            missing = toolbox.missing(tool.name)
            row = Adw.SwitchRow(
                title=tool.title,
                subtitle=missing
                or (_("Asks before each use") if tool.sensitive else ""),
                active=toolbox.is_enabled(tool.name) and not missing,
                sensitive=not missing,
            )
            row.connect(
                "notify::active",
                lambda row, _p, name=tool.name: toolbox.set_enabled(
                    name, row.get_active()
                ),
            )
            tools.add(row)
        for server in self.app.store.mcp_servers():
            tools.add(
                Adw.ActionRow(
                    title=server["name"], subtitle=_("MCP server"), use_markup=False
                )
            )
        tools.set_sensitive(usable and master.get_active())
        box.append(tools)

        def toggled(row, _pspec):
            self.view.set_tools_enabled(row.get_active())
            tools.set_sensitive(row.get_active())

        master.connect("notify::active", toggled)

        settings = Gtk.Button(
            label=_("Tool _Settings"), use_underline=True, css_classes=["flat"]
        )

        def open_settings(_button):
            self.popdown()
            self.app._preferences("tools")

        settings.connect("clicked", open_settings)
        box.append(settings)
        self.set_child(
            Gtk.ScrolledWindow(
                child=box,
                hscrollbar_policy=Gtk.PolicyType.NEVER,
                propagate_natural_height=True,
                max_content_height=440,
            )
        )
