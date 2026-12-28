# SPDX-License-Identifier: GPL-3.0-or-later
from gettext import gettext as _

from gi.repository import Adw, GObject, Gtk, Pango


class ModelPicker(Adw.Bin):
    """Button with a searchable list of the models of all providers."""

    __gtype_name__ = "OllamaChatModelPicker"
    __gsignals__ = {"picked": (GObject.SignalFlags.RUN_FIRST, None, (str, str))}

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.names = {}
        self.title = Gtk.Label(
            ellipsize=Pango.EllipsizeMode.MIDDLE, css_classes=["heading"]
        )
        content = Gtk.Box(spacing=6)
        content.append(self.title)
        content.append(Gtk.Image(icon_name="pan-down-symbolic"))
        self.button = Gtk.MenuButton(
            child=content, css_classes=["flat"], tooltip_text=_("Choose Model")
        )
        self.set_child(self.button)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        top = Gtk.Box(spacing=6)
        self.search = Gtk.SearchEntry(placeholder_text=_("Search models"), hexpand=True)
        self.search.connect("search-changed", lambda _e: self.list.invalidate_filter())
        self.search.connect("activate", self._activate_first)
        top.append(self.search)
        top.append(
            Gtk.Button(
                icon_name="view-refresh-symbolic",
                tooltip_text=_("Refresh"),
                action_name="app.refresh-models",
                css_classes=["flat"],
            )
        )
        box.append(top)
        self.list = Gtk.ListBox(
            css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.NONE
        )
        self.list.set_filter_func(self._matches)
        self.list.set_header_func(self._header)
        self.list.connect("row-activated", self._activated)
        self.list.set_placeholder(
            Gtk.Label(label=_("No models found"), margin_top=18, margin_bottom=18)
        )
        box.append(
            Gtk.ScrolledWindow(
                child=self.list,
                hscrollbar_policy=Gtk.PolicyType.NEVER,
                propagate_natural_height=True,
                max_content_height=420,
                width_request=340,
            )
        )
        self.popover = Gtk.Popover(child=box)
        self.popover.connect("show", lambda _p: self.search.set_text(""))
        self.button.set_popover(self.popover)

    def set_current(self, name):
        self.title.set_text(name or _("No Model"))

    def popup(self):
        self.button.popup()

    def set_registry(self, registry):
        self.list.remove_all()
        for provider in registry.providers.values():
            self.names[provider.id] = provider.name
            for model in registry.models.get(provider.id, []):
                self._add(provider.id, model.name, model.detail, model)
            error = registry.errors.get(provider.id)
            if error == "no-key":
                self._add(provider.id, _("Add an API key in Preferences"))
            elif error:
                self._add(provider.id, error)

    def _add(self, provider_id, title, detail="", model=None):
        box = Gtk.Box(spacing=6)
        text = Gtk.Label(
            label=title,
            xalign=0,
            hexpand=True,
            wrap=model is None,
            ellipsize=Pango.EllipsizeMode.NONE if model is None else 2,
        )
        if model is None:
            text.add_css_class("dim-label")
        box.append(text)
        if detail:
            box.append(Gtk.Label(label=detail, css_classes=["caption", "dim-label"]))
        if model:
            for capability, icon, tooltip in (
                ("vision", "image-x-generic-symbolic", _("Understands images")),
                ("tools", "applications-engineering-symbolic", _("Can use tools")),
            ):
                if model.supports(capability):
                    box.append(Gtk.Image(icon_name=icon, tooltip_text=tooltip))
        row = Gtk.ListBoxRow(child=box, activatable=model is not None)
        row.provider = provider_id
        row.model = model
        self.list.append(row)

    def _matches(self, row):
        query = self.search.get_text().lower()
        return not query or (row.model is not None and query in row.model.name.lower())

    def _header(self, row, before):
        if before is None or before.provider != row.provider:
            row.set_header(
                Gtk.Label(
                    label=self.names[row.provider],
                    xalign=0,
                    margin_top=9,
                    margin_bottom=3,
                    margin_start=12,
                    css_classes=["caption-heading", "dim-label"],
                )
            )
        else:
            row.set_header(None)

    def _activate_first(self, _entry):
        index = 0
        while row := self.list.get_row_at_index(index):
            if row.model and self._matches(row):
                self._activated(self.list, row)
                return
            index += 1

    def _activated(self, _list, row):
        self.popover.popdown()
        self.emit("picked", row.provider, row.model.name)
