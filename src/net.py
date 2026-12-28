# SPDX-License-Identifier: GPL-3.0-or-later
"""Small asyncio helpers on top of libsoup and GIO."""

import asyncio
import json
import logging

import gi

gi.require_version("Soup", "3.0")
from gi.repository import Gio, GLib, Soup  # noqa: E402

log = logging.getLogger(__name__)
_tasks = set()


class NetError(Exception):
    """A request failed. The text is suitable for showing to the user."""

    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


def spawn(coroutine):
    """Run a coroutine in the background, keeping a reference and logging errors."""
    task = asyncio.get_event_loop_policy().get_event_loop().create_task(coroutine)
    _tasks.add(task)

    def done(finished):
        _tasks.discard(finished)
        if not finished.cancelled() and finished.exception():
            log.error("Background task failed", exc_info=finished.exception())

    task.add_done_callback(done)
    return task


async def finish(operation):
    """Await a GIO operation, with support for cancelling the task.

    asyncio passes an argument to cancel() that Gio.Async in PyGObject 3.50 does not
    accept, so a task that awaits one directly cannot be cancelled.
    """
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    settled = loop.create_future()

    def done(_operation):
        error = operation.exception()
        settled.set_result(None)
        if future.done():
            return
        if error:
            future.set_exception(error)
        else:
            future.set_result(operation.result())

    operation.add_done_callback(done)
    try:
        return await future
    except asyncio.CancelledError:
        if not settled.done():
            operation.cancel()
            # A stream cannot be closed while an operation on it is pending.
            await asyncio.wait([settled], timeout=2)
        raise


async def iter_lines(stream):
    """Yield decoded lines, including blank ones, from a Gio.InputStream.

    Gio.DataInputStream is not used because PyGObject reports both a blank line
    and the end of the stream as b"".
    """
    pending = b""
    while True:
        chunk = await finish(stream.read_bytes_async(16384, GLib.PRIORITY_DEFAULT))
        if not chunk.get_size():
            break
        *lines, pending = (pending + chunk.get_data()).split(b"\n")
        for line in lines:
            yield line.rstrip(b"\r").decode("utf-8", "replace")
    if pending:
        yield pending.decode("utf-8", "replace")


def _error_text(status, body):
    detail = ""
    try:
        error = json.loads(body).get("error", "")
        detail = error.get("message", "") if isinstance(error, dict) else str(error)
    except (ValueError, AttributeError):
        pass
    return detail or f"HTTP {status} {Soup.Status.get_phrase(status)}"


class Http:
    def __init__(self, user_agent):
        def session(timeout):
            return Soup.Session(
                user_agent=user_agent,
                timeout=timeout,
                max_conns=32,
                max_conns_per_host=8,
            )

        self._quick = session(20)
        # Loading a large local model can take minutes before the first byte.
        self._slow = session(900)

    async def open(self, method, url, body=None, headers=None, slow=False):
        """Send a request and return its body stream. Raises NetError."""
        try:
            message = Soup.Message.new(method, url)
        except TypeError:  # PyGObject raises this when the constructor returns NULL
            message = None
        if message is None:
            raise NetError(f"Invalid address: {url}")
        for name, value in (headers or {}).items():
            message.get_request_headers().append(name, value)
        if body is not None:
            message.set_request_body_from_bytes(
                "application/json", GLib.Bytes.new(json.dumps(body).encode())
            )
        session = self._slow if slow else self._quick
        try:
            stream = await finish(session.send_async(message, GLib.PRIORITY_DEFAULT))
            status = int(message.get_status())
            if status >= 400:
                text = await self._read_all(stream)
                raise NetError(_error_text(status, text), status)
            return stream
        except GLib.Error as error:
            raise NetError(error.message) from error

    async def _read_all(self, stream):
        chunks = []
        while True:
            chunk = await finish(stream.read_bytes_async(65536, GLib.PRIORITY_DEFAULT))
            if not chunk.get_size():
                break
            chunks.append(chunk.get_data())
        stream.close(None)
        return b"".join(chunks)

    async def json(self, method, url, body=None, headers=None, slow=False):
        stream = await self.open(method, url, body, headers, slow)
        try:
            return json.loads(await self._read_all(stream))
        except GLib.Error as error:
            raise NetError(error.message) from error
        except ValueError as error:
            raise NetError("The server sent an invalid response") from error

    async def lines(self, url, body, headers=None):
        """POST a request and yield the response line by line."""
        stream = await self.open("POST", url, body, headers, slow=True)
        try:
            async for line in iter_lines(stream):
                yield line
        except GLib.Error as error:
            raise NetError(error.message) from error
        finally:
            # Closing drops the connection, which makes the server stop generating.
            stream.close_async(GLib.PRIORITY_DEFAULT, None, _ignore_result)


def _ignore_result(stream, result, *_args):
    try:
        stream.close_finish(result)
    except GLib.Error:
        pass


def run_in_thread(function, *args):
    return asyncio.get_running_loop().run_in_executor(None, function, *args)


__all__ = ["Gio", "Http", "NetError", "finish", "iter_lines", "run_in_thread", "spawn"]
