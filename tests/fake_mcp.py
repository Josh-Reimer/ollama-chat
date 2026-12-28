# SPDX-License-Identifier: GPL-3.0-or-later
"""A tiny MCP server used by the tests."""

import json
import sys

print("starting up", flush=True)  # noise that clients must ignore
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    method, params = message["method"], message.get("params", {})
    if method == "initialize":
        result = {"protocolVersion": params["protocolVersion"], "capabilities": {}}
    elif method == "tools/list":
        result = {
            "tools": [
                {
                    "name": "echo.text",
                    "description": "Echo",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"text": {"type": "string"}},
                        "required": ["text"],
                    },
                }
            ]
        }
    else:
        text = params["arguments"]["text"]
        result = {
            "content": [{"type": "text", "text": "echo: " + text}],
            "isError": text == "fail",
        }
        if text in ("data", "file"):
            data = {"guests": [{"name": "Ann"}, {"name": "Bo"}], "open": True}
            result["content"][0]["text"] = json.dumps(data)
            if text == "data":
                result["structuredContent"] = data
    print(
        json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}),
        flush=True,
    )
