# SPDX-License-Identifier: GPL-3.0-or-later
"""Text editing and per-chat settings dialogs."""

from gettext import gettext as _

from gi.repository import Adw, Gtk

from .prompt import all_personalities


def text_area(text="", height=160):
    """A framed multi-line text field. Returns (widget, buffer)."""
    view = Gtk.TextView(
        wrap_mode=Gtk.WrapMode.WORD_CHAR,
        accepts_tab=False,
        top_margin=9,
        bottom_margin=9,
        left_margin=9,
        right_margin=9,
    )
    view.get_buffer().set_text(text)
    scroller = Gtk.ScrolledWindow(
        child=view, min_content_height=height, css_classes=["card"]
    )
    scroller.set_overflow(Gtk.Overflow.HIDDEN)
    return scroller, view.get_buffer()


def buffer_text(buffer):
    return buffer.get_text(*buffer.get_bounds(), False)


class EditDialog(Adw.Dialog):
    """Edits a text and optionally its name, then calls ``save(name, text)``."""

    def __init__(self, title, save, text="", name=None, hint=""):
        super().__init__(title=title, content_width=480)
        self.save = save
        header = Adw.HeaderBar(
            show_start_title_buttons=False, show_end_title_buttons=False
        )
        cancel = Gtk.Button(label=_("_Cancel"), use_underline=True)
        cancel.connect("clicked", lambda _b: self.close())
        header.pack_start(cancel)
        self.save_button = Gtk.Button(
            label=_("_Save"), use_underline=True, css_classes=["suggested-action"]
        )
        self.save_button.connect("clicked", self._save)
        header.pack_end(self.save_button)

        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=12,
            margin_bottom=18,
            margin_start=18,
            margin_end=18,
        )
        self.name_row = None
        if name is not None:
            group = Adw.PreferencesGroup()
            self.name_row = Adw.EntryRow(title=_("Name"), text=name)
            self.name_row.connect("changed", self._validate)
            group.add(self.name_row)
            box.append(group)
        if hint:
            box.append(
                Gtk.Label(
                    label=hint,
                    wrap=True,
                    xalign=0,
                    css_classes=["dim-label", "caption"],
                )
            )
        area, self.buffer = text_area(text)
        self.buffer.connect("changed", self._validate)
        box.append(area)
        toolbar = Adw.ToolbarView(content=box)
        toolbar.add_top_bar(header)
        self.set_child(toolbar)
        self.set_focus(self.name_row or area.get_child())
        self._validate()

    def _validate(self, *_args):
        self.save_button.set_sensitive(
            bool(buffer_text(self.buffer).strip())
            and (self.name_row is None or bool(self.name_row.get_text().strip()))
        )

    def _save(self, _button):
        name = self.name_row.get_text().strip() if self.name_row else ""
        self.save(name, buffer_text(self.buffer).strip())
        self.close()


def bind_personality_row(row, store, selected, changed):
    """Fill a combo row with all personalities."""
    personalities = all_personalities(store)
    row.set_model(Gtk.StringList.new([p["name"] for p in personalities]))
    ids = [p["id"] for p in personalities]
    row.set_selected(ids.index(selected) if selected in ids else 0)

    def notify(_row, _pspec):
        index = row.get_selected()
        if index < len(personalities):
            row.set_subtitle(personalities[index]["prompt"])
            changed(ids[index])

    row.set_subtitle(personalities[row.get_selected()]["prompt"])
    row.set_subtitle_lines(3)
    return row.connect("notify::selected", notify)


class ChatSettingsDialog(Adw.PreferencesDialog):
    """Settings that apply to one conversation."""

    THINK = (None, False, True, "low", "medium", "high")

    def __init__(self, view, settings, store, model):
        super().__init__(title=_("Chat Settings"), content_width=520)
        self.conv = conv = view.conv
        options = conv.options
        page = Adw.PreferencesPage()
        self.add(page)

        group = Adw.PreferencesGroup(title=_("Instructions"))
        page.add(group)
        personality = Adw.ComboRow(title=_("_Personality"), use_underline=True)
        bind_personality_row(personality, store, conv.personality, view.set_personality)
        group.add(personality)

        custom = Adw.SwitchRow(
            title=_("_Custom System Prompt"),
            subtitle=_("Use a different system prompt in this chat only"),
            use_underline=True,
            active=conv.system_prompt is not None,
        )
        group.add(custom)
        default = settings.get_string("system-prompt")
        area, buffer = text_area(
            default if conv.system_prompt is None else conv.system_prompt, 130
        )
        area.set_margin_top(12)
        area.set_visible(custom.get_active())
        group.add(area)

        def prompt_changed(*_args):
            area.set_visible(custom.get_active())
            conv.system_prompt = buffer_text(buffer) if custom.get_active() else None

        custom.connect("notify::active", prompt_changed)
        buffer.connect("changed", prompt_changed)

        group = Adw.PreferencesGroup(
            title=_("Model"),
            description=_("Options left off use the model’s own defaults"),
        )
        page.add(group)

        think = Adw.ComboRow(
            title=_("_Reasoning"),
            subtitle=_("How much the model thinks before it answers"),
            use_underline=True,
            model=Gtk.StringList.new(
                [_("Default"), _("Off"), _("On"), _("Low"), _("Medium"), _("High")]
            ),
            selected=self.THINK.index(options.get("think")),
        )
        if model and not model.supports("thinking") and model.provider != "lmstudio":
            think.set_sensitive(False)
            think.set_subtitle(_("Not supported by this model"))

        def think_changed(*_args):
            value = self.THINK[think.get_selected()]
            if value is None:
                options.pop("think", None)
            else:
                options["think"] = value

        think.connect("notify::selected", think_changed)
        group.add(think)

        self._number(
            group,
            "temperature",
            _("_Temperature"),
            _("Lower is more focused, higher is more varied"),
            Gtk.Adjustment(
                value=0.8, lower=0, upper=2, step_increment=0.05, page_increment=0.2
            ),
            2,
        )
        self._number(
            group,
            "top_p",
            _("Top _P"),
            _("Only consider the most likely words up to this share"),
            Gtk.Adjustment(
                value=0.9, lower=0.05, upper=1, step_increment=0.05, page_increment=0.1
            ),
            2,
        )
        if model and model.provider == "ollama":
            self._number(
                group,
                "num_ctx",
                _("Context _Length"),
                _("Tokens the model can see at once. More needs more memory."),
                Gtk.Adjustment(
                    value=settings.get_int("context-length"),
                    lower=1024,
                    upper=model.context_length or 1048576,
                    step_increment=1024,
                    page_increment=8192,
                ),
                0,
            )

        def closed(_dialog):
            if conv.id:
                store.save_conversation(conv, touch=False)

        self.connect("closed", closed)

    def _number(self, group, key, title, subtitle, adjustment, digits):
        options = self.conv.options
        if key in options:
            adjustment.set_value(options[key])
        row = Adw.ExpanderRow(
            title=title,
            subtitle=subtitle,
            use_underline=True,
            show_enable_switch=True,
            enable_expansion=key in options,
            expanded=key in options,
        )
        spin = Adw.SpinRow(title=_("Value"), adjustment=adjustment, digits=digits)
        row.add_row(spin)

        def changed(*_args):
            if row.get_enable_expansion():
                value = round(spin.get_value(), digits)
                options[key] = value if digits else int(value)
            else:
                options.pop(key, None)

        row.connect("notify::enable-expansion", changed)
        spin.connect("notify::value", changed)
        group.add(row)
