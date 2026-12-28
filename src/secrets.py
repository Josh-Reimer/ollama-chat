# SPDX-License-Identifier: GPL-3.0-or-later
"""API keys, kept in the user's keyring."""

import logging
import os

import gi

gi.require_version("Secret", "1")
from gi.repository import GLib, Secret  # noqa: E402

log = logging.getLogger(__name__)


class KeyStore:
    def __init__(self, app_id):
        self.schema = Secret.Schema.new(
            app_id,
            Secret.SchemaFlags.NONE,
            {"provider": Secret.SchemaAttributeType.STRING},
        )
        self.keys = {}

    async def load(self):
        for provider in ("ollama-cloud", "lmstudio"):
            try:
                key = await Secret.password_lookup(self.schema, {"provider": provider})
            except GLib.Error as error:
                log.warning("Cannot read the keyring: %s", error.message)
                key = None
            if key:
                self.keys[provider] = key

    def get(self, provider):
        key = self.keys.get(provider, "")
        if not key and provider == "ollama-cloud":
            key = os.environ.get("OLLAMA_API_KEY", "")
        return key

    async def set(self, provider, key):
        """Returns False if the key could only be kept until the app is closed."""
        self.keys[provider] = key
        attributes = {"provider": provider}
        try:
            if key:
                await Secret.password_store(
                    self.schema,
                    attributes,
                    Secret.COLLECTION_DEFAULT,
                    f"Ollama Chat: {provider}",
                    key,
                )
            else:
                await Secret.password_clear(self.schema, attributes)
        except GLib.Error as error:
            log.warning("Cannot write to the keyring: %s", error.message)
            return False
        return True
