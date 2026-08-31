import asyncio
from unittest.mock import MagicMock

from app.watcher import LogFileHandler


class _FakeEvent:
    def __init__(self, src_path, is_directory=False):
        self.src_path = src_path
        self.is_directory = is_directory


def _run_threadsafe_synchronously(monkeypatch):
    """Replace asyncio.run_coroutine_threadsafe with a version that just runs
    the coroutine to completion immediately, so the test can assert on the
    side effects of on_line() without spinning up a real second thread."""

    def fake(coro, loop):
        asyncio.run(coro)
        return MagicMock()

    monkeypatch.setattr(asyncio, "run_coroutine_threadsafe", fake)


def test_consume_new_lines_reads_only_appended_content(tmp_path, monkeypatch):
    _run_threadsafe_synchronously(monkeypatch)
    log_file = tmp_path / "app.log"
    log_file.write_text("line one\nline two\n")

    captured = []

    async def on_line(text, source):
        captured.append((text, source))

    handler = LogFileHandler(loop=MagicMock(), on_line=on_line)

    handler.on_created(_FakeEvent(str(log_file)))
    assert captured == [("line one", "app.log"), ("line two", "app.log")]

    captured.clear()
    with open(log_file, "a") as f:
        f.write("line three\n")
    handler.on_modified(_FakeEvent(str(log_file)))
    assert captured == [("line three", "app.log")]

    captured.clear()
    handler.on_modified(_FakeEvent(str(log_file)))  # no new content appended
    assert captured == []


def test_blank_lines_are_skipped(tmp_path, monkeypatch):
    _run_threadsafe_synchronously(monkeypatch)
    log_file = tmp_path / "app.log"
    log_file.write_text("first\n\n   \nsecond\n")

    captured = []

    async def on_line(text, source):
        captured.append(text)

    handler = LogFileHandler(loop=MagicMock(), on_line=on_line)
    handler.on_created(_FakeEvent(str(log_file)))
    assert captured == ["first", "second"]


def test_directory_events_are_ignored():
    captured = []

    async def on_line(text, source):
        captured.append((text, source))

    handler = LogFileHandler(loop=MagicMock(), on_line=on_line)
    handler.on_created(_FakeEvent("/some/dir", is_directory=True))
    handler.on_modified(_FakeEvent("/some/dir", is_directory=True))
    assert captured == []
