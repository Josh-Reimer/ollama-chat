# Ollama Chat

> **Experimental branch.** Models use tools through plain text instead of JSON, see
> [Agent Line Format](docs/agent-line-format.md). `./run.sh` starts it next to an installed
> version, with its own chats in `~/.local/share/ollama-chat-experiment`. Settings and API
> keys are shared.

A GNOME app for chatting with models on **Ollama Cloud**, a local **Ollama** server or
**LM Studio** (or any server with an OpenAI-style API). It is written in Python with
GTK 4 and libadwaita, and targets Debian 13 (GNOME 48) or later.

## Run it

From the source tree, without installing anything:

    ./run.sh

If something is missing:

    sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-soup-3.0 \
      gir1.2-secret-1 glib-networking libglib2.0-bin libglib2.0-dev-bin

Built-in web search also needs:

    sudo apt install python3-babel python3-certifi python3-cffi-backend \
      python3-dateutil python3-flask python3-flask-babel python3-isodate \
      python3-lxml python3-markdown-it python3-msgspec python3-typer \
      python3-whitenoise python3-yaml

As a Debian package:

    sudo apt install devscripts
    sudo apt build-dep .
    dpkg-buildpackage -us -uc -b
    sudo apt install ../ollama-chat_*_amd64.deb

With Meson: `meson setup build --prefix ~/.local && meson install -C build`

## Features

- **Models:** choose from all enabled services in one list. API keys are stored in the
  GNOME keyring. `OLLAMA_API_KEY` is used if no cloud key is stored.
- **System prompt and personalities:** a default prompt, a different one per chat,
  built-in personalities and your own.
- **Memory:** facts kept in a local database and added to chats. You can add them, and
  models that support tools can save them. They are sent to whichever model you use.
- **Tools (off by default):** time, calculator, web search, web pages, files, shell
  commands and MCP servers. File, command and MCP tools ask for permission first.
- **Developer mode (Ctrl+Shift+D):** see below.

## Web search

Click **Tools** below the message to turn tools on for a chat. Preferences → Tools → Web
Search selects the service:

- **Built-In SearXNG** (default) needs no setup or key. The app starts the server with the
  first search and stops it on exit. It only listens on this computer. Search engines
  sometimes block automated searches for a while.
- **Other SearXNG Server** needs the address of a server that allows JSON. Add it to the
  server's `settings.yml` and restart the server:

      search:
        formats: [html, json]

- **Ollama** needs an Ollama API key.

Reading whole web pages always uses Ollama and its API key.

The server in `vendor/searxng` is an unmodified copy of
[SearXNG](https://github.com/searxng/searxng) (AGPL-3.0-or-later) without its web
interface and translations. `vendor/update.sh` recreates it. It contains a binary for
x86-64, so the package is built for amd64 only.

## Developer mode

The Prompt Inspector records every request until the app closes:

| Tab | Shows |
|---|---|
| Prompt | The text the model receives |
| Parts | The system prompt, personality, memories and tools it was built from |
| Request | The HTTP request, without the API key |
| Response | Token counts, timing and the raw data |

Ctrl+Shift+P shows what your current draft *would* send, without sending it.

For local Ollama models, the Prompt tab shows the literal text after the chat template was
applied and old messages were dropped to fit the context. This relies on Ollama's
undocumented `_debug_render_only` option, so an Ollama update could remove it. Ollama Cloud
and LM Studio do not reveal that text, so the tab lists every message they were sent.

## Files

Chats, memories, personalities and MCP servers: `~/.local/share/ollama-chat/chats.db`

## Development

    python3 -m unittest discover -s tests

| Module | Purpose |
|---|---|
| `prompt.py` | Builds what is sent to the model |
| `alf.py` | The text format for tools |
| `engine.py` | Conversation loop: stream, run tools, repeat |
| `providers.py` | Ollama and LM Studio APIs |
| `tools.py`, `mcp.py` | Built-in tools and MCP client |
| `store.py` | SQLite database |
| `devlog.py`, `dev_panel.py` | Developer mode |

Licensed under GPL-3.0-or-later. Not affiliated with Ollama or LM Studio.
