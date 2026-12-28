# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
import os
import sys
from gettext import gettext as _

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.events import GLibEventLoopPolicy  # noqa: E402
from gi.repository import Adw, Gio, GLib, GObject, Gtk  # noqa: E402

from .config import APP_ID, RESOURCE_PATH, VERSION  # noqa: E402
from .devlog import DevLog  # noqa: E402
from .engine import Engine, ModelRegistry  # noqa: E402
from .mcp import McpManager  # noqa: E402
from .net import Http, spawn  # noqa: E402
from .secrets import KeyStore  # noqa: E402
from .store import Store  # noqa: E402
from .tools import ToolBox  # noqa: E402


class Application(Adw.Application):
    __gsignals__ = {"models-changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self):
        # Lets an experimental version run next to the installed one, with its own chats.
        self.profile = os.environ.get("OLLAMA_CHAT_PROFILE", "")
        super().__init__(
            application_id=".".join(filter(None, [APP_ID, self.profile])),
            resource_base_path=RESOURCE_PATH,
        )
        self.window = None
        self.models_loaded = False

    def do_startup(self):
        Adw.Application.do_startup(self)
        GLib.set_application_name(_("Ollama Chat"))
        folder = os.path.join(
            GLib.get_user_data_dir(),
            "-".join(filter(None, ["ollama-chat", self.profile])),
        )
        os.makedirs(folder, mode=0o700, exist_ok=True)

        self.settings = Gio.Settings.new(APP_ID)
        self.store = Store(os.path.join(folder, "chats.db"))
        self.http = Http(f"ollama-chat/{VERSION}")
        self.keys = KeyStore(APP_ID)
        self.devlog = DevLog()
        self.models = ModelRegistry(self.http, self.settings, self.keys)
        self.mcp = McpManager(self.store, VERSION)
        self.toolbox = ToolBox(
            self.http,
            self.store,
            self.settings,
            lambda: self.keys.get("ollama-cloud"),
            self.mcp,
        )
        self.engine = Engine(
            self.store, self.settings, self.models, self.toolbox, self.devlog
        )

        for name, callback, accels in (
            ("quit", self.quit, ["<Ctrl>q"]),
            ("about", self._about, []),
            ("preferences", self._preferences, ["<Ctrl>comma"]),
            ("memory", lambda: self._preferences("memory"), []),
            ("refresh-models", lambda: spawn(self._refresh_models()), ["<Ctrl>r"]),
            ("activate", self.activate, []),
        ):
            action = Gio.SimpleAction(name=name)
            action.connect("activate", lambda _a, _p, run=callback: run())
            self.add_action(action)
            self.set_accels_for_action(f"app.{name}", accels)
        self.add_action(self.settings.create_action("developer-mode"))
        self.set_accels_for_action("app.developer-mode", ["<Ctrl><Shift>d"])

    def do_activate(self):
        if self.window is None:
            from .window import Window

            self.window = Window(self)
            spawn(self._load())
        self.window.present()

    def do_shutdown(self):
        self.mcp.stop()
        self.toolbox.searxng.stop()
        Adw.Application.do_shutdown(self)

    async def _load(self):
        await self.keys.load()
        await self._refresh_models()

    async def _refresh_models(self):
        await self.models.refresh()
        self.models_loaded = True
        self.window.models_changed()
        self.emit("models-changed")

    def _preferences(self, page=None):
        from .preferences import PreferencesDialog

        PreferencesDialog(self, page).present(self.window)

    def _about(self):
        Adw.AboutDialog(
            application_name=_("Ollama Chat"),
            application_icon=APP_ID,
            version=VERSION,
            developer_name="Josh Reimer",
            developers=["Josh Reimer"],
            license_type=Gtk.License.GPL_3_0,  # "or later"
            comments=_(
                "Chat with models on Ollama Cloud, Ollama or LM Studio. Not affiliated "
                "with Ollama."
            ),
            # Translators: put your name here
            translator_credits=_("translator-credits"),
        ).present(self.window)


def main():
    asyncio.set_event_loop_policy(GLibEventLoopPolicy())
    return Application().run(sys.argv)
