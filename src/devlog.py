# SPDX-License-Identifier: GPL-3.0-or-later
"""In-memory record of the requests sent to models, shown in developer mode."""

import json
import time

from gi.repository import Gio, GObject

MAX_RECORDS = 50


class RequestRecord(GObject.Object):
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, kind, provider, model, body, prompt=None):
        super().__init__()
        self.kind = kind  # "chat", "title" or "preview"
        self.provider = provider.name
        self.model = model
        self.url = provider.chat_url
        self.headers = {"Content-Type": "application/json"}
        if provider.api_key:
            self.headers["Authorization"] = "Bearer ••••••••"
        self.body = body
        self.prompt = prompt
        self.rendered = None  # exact templated prompt, when the server reveals it
        self.render_note = ""
        self.raw = []
        self.stats = {}
        self.error = ""
        self.time = time.time()

    def request_text(self):
        lines = [f"POST {self.url}"]
        lines += [f"{name}: {value}" for name, value in self.headers.items()]
        return "\n".join(lines) + "\n\n" + to_json(self.body)

    def transcript(self):
        """The messages as sent, one block per role, without any template."""
        blocks = []
        for message in self.body["messages"]:
            text = message["content"]
            if not isinstance(text, str):
                text = to_json(text)
            if message.get("images"):
                text += f"\n[{len(message['images'])} image(s)]"
            if message.get("thinking"):
                text = f"(thinking) {message['thinking']}\n{text}"
            for call in message.get("tool_calls", []):
                text += "\n→ " + json.dumps(call["function"], ensure_ascii=False)
            blocks.append(f"━━ {message['role']} ━━\n{text}")
        if self.body.get("tools"):
            blocks.append("━━ tools ━━\n" + to_json(self.body["tools"]))
        return "\n\n".join(blocks)


def _elide(value):
    """Shorten base64 images, which would drown out everything else."""
    if isinstance(value, dict):
        return {k: _elide(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_elide(v) for v in value]
    if isinstance(value, str) and len(value) > 2000 and " " not in value[:2000]:
        return f"{value[:40]}… ({len(value)} characters)"
    return value


def to_json(value):
    return json.dumps(_elide(value), indent=2, ensure_ascii=False)


class DevLog:
    def __init__(self):
        self.records = Gio.ListStore(item_type=RequestRecord)

    def add(self, *args, **kwargs):
        record = RequestRecord(*args, **kwargs)
        self.records.insert(0, record)
        if self.records.get_n_items() > MAX_RECORDS:
            self.records.remove(MAX_RECORDS)
        return record
