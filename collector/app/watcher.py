"""
Watches WATCH_DIR for log files and feeds any newly-appended lines into the
same ingestion path as POST /logs (see main.py's handle_incoming_log).

Implementation note: watchdog's event callbacks run on watchdog's own OS
thread, not on FastAPI's asyncio event loop. Calling an `async def` directly
from that thread would silently do nothing (a coroutine object would be
created and immediately garbage-collected without ever running). The correct
bridge is `asyncio.run_coroutine_threadsafe(coro, loop)`, which schedules the
coroutine onto the *actual* running loop from another thread safely — that's
what start_watcher() wires up below.
"""
import asyncio
import logging
import os
from typing import Awaitable, Callable

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

logger = logging.getLogger("collector.watcher")

WATCH_DIR = os.getenv("WATCH_DIR", "/var/log/watched")

OnLineCallback = Callable[[str, str], Awaitable[None]]


class LogFileHandler(FileSystemEventHandler):
    def __init__(self, loop: asyncio.AbstractEventLoop, on_line: OnLineCallback):
        self._loop = loop
        self._on_line = on_line
        self._offsets: dict[str, int] = {}

    def on_created(self, event):
        if not event.is_directory:
            self._offsets[event.src_path] = 0
            self._consume_new_lines(event.src_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._consume_new_lines(event.src_path)

    def _consume_new_lines(self, path: str) -> None:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                f.seek(self._offsets.get(path, 0))
                new_lines = f.readlines()
                self._offsets[path] = f.tell()
        except FileNotFoundError:
            return

        source = os.path.basename(path)
        for line in new_lines:
            line = line.strip()
            if not line:
                continue
            asyncio.run_coroutine_threadsafe(self._on_line(line, source), self._loop)


def start_watcher(loop: asyncio.AbstractEventLoop, on_line: OnLineCallback) -> Observer:
    os.makedirs(WATCH_DIR, exist_ok=True)
    handler = LogFileHandler(loop, on_line)
    observer = Observer()
    observer.schedule(handler, WATCH_DIR, recursive=True)
    observer.start()
    logger.info("Watching %s for new log lines", WATCH_DIR)
    return observer
