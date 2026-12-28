# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs the bundled SearXNG server while the app needs it."""

import asyncio
import os
import secrets
import socket
import sys
from gettext import gettext as _

from gi.repository import Gio, GLib

from .config import SEARXNG_DIR
from .net import NetError

START_TIMEOUT = 30


class SearxngError(Exception):
    pass


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class SearxngServer:
    """Started by the first search, and stopped together with the app."""

    def __init__(self, http, folder=SEARXNG_DIR, cache=None):
        self.http = http
        self.folder = folder
        self.cache = cache or os.path.join(
            GLib.get_user_cache_dir(), "ollama-chat", "searxng"
        )
        self.url = ""  # empty while the server is not running
        self._process = None
        self._starting = None

    async def ensure(self):
        """Return the server's address, starting it when needed."""
        if self.url:
            return self.url
        if self._starting is None:
            self._starting = asyncio.get_running_loop().create_task(self._start())
        try:
            # Stopping a reply should not leave a half-started server behind.
            return await asyncio.shield(self._starting)
        finally:
            if self._starting and self._starting.done():
                self._starting = None

    async def _start(self):
        # SearXNG keeps caches with fixed names in TMPDIR, so it gets a private one.
        os.makedirs(self.cache, mode=0o700, exist_ok=True)
        log = os.path.join(self.cache, "server.log")
        port = _free_port()
        launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDERR_MERGE)
        launcher.set_stdout_file_path(log)
        launcher.set_cwd(os.path.join(self.folder, "searxng"))
        for name in ("OLLAMA_API_KEY", "PYTHONPATH", "PYTHONHOME"):
            launcher.unsetenv(name)
        for name, value in {
            "PYTHONDONTWRITEBYTECODE": "1",
            "SEARXNG_PORT": str(port),
            "SEARXNG_SECRET": secrets.token_hex(32),
            "SEARXNG_SETTINGS_PATH": os.path.join(self.folder, "searxng.yml"),
            "TMPDIR": self.cache,
        }.items():
            launcher.setenv(name, value, True)
        try:
            if os.path.exists(log):
                os.unlink(log)
            # setpriv stops the server even if the app crashes.
            process = launcher.spawnv(
                ["setpriv", "--pdeathsig", "TERM", sys.executable, "-m", "searx.webapp"]
            )
        except (GLib.Error, OSError) as error:
            raise SearxngError(
                _("The search server could not be started: {error}").format(error=error)
            ) from error
        self._process = process
        process.wait_async(None, self._exited)

        url = f"http://127.0.0.1:{port}"
        for _attempt in range(START_TIMEOUT * 5):
            await asyncio.sleep(0.2)
            if self._process is not process:
                raise SearxngError(
                    _("The search server stopped: {error}").format(
                        error=_last_line(log)
                    )
                )
            try:
                stream = await self.http.open("GET", f"{url}/healthz")
            except NetError:
                continue
            stream.close(None)
            self.url = url
            return url
        self.stop()
        raise SearxngError(_("The search server did not start in time"))

    def _exited(self, process, result):
        try:
            process.wait_finish(result)
        except GLib.Error:
            pass
        if self._process is process:
            self._process = None
            self.url = ""

    def stop(self):
        process, self._process, self.url = self._process, None, ""
        if process:
            process.send_signal(15)


def _last_line(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as file:
            lines = file.read().strip().splitlines()
    except OSError:
        lines = []
    return lines[-1] if lines else _("unknown error")
