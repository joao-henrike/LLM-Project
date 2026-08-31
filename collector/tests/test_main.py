import httpx
import pytest

import app.main as main_module


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


class _FakeAsyncClient:
    """Stands in for httpx.AsyncClient so tests never hit the network."""

    def __init__(self, post_impl, *args, **kwargs):
        self._post_impl = post_impl

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, json):
        return await self._post_impl(url, json)


@pytest.mark.asyncio
async def test_handle_incoming_log_success(monkeypatch):
    async def fake_insert_raw_log(text, source):
        assert text == "ERROR db timeout"
        return 42

    async def fake_insert_processed_log(**kwargs):
        assert kwargs["raw_log_id"] == 42
        assert kwargs["cluster_id"] == 3
        return 99

    monkeypatch.setattr(main_module, "insert_raw_log", fake_insert_raw_log)
    monkeypatch.setattr(main_module, "insert_processed_log", fake_insert_processed_log)

    async def fake_post(url, json):
        assert url.endswith("/process")
        return _FakeResponse(
            {
                "results": [
                    {
                        "text": "ERROR db timeout",
                        "embedding": [0.1, 0.2],
                        "cluster_id": 3,
                        "severity": "critical",
                        "entities": {"ip_address": ["10.0.0.1"]},
                    }
                ]
            }
        )

    monkeypatch.setattr(
        main_module.httpx, "AsyncClient", lambda *a, **kw: _FakeAsyncClient(fake_post)
    )

    result = await main_module.handle_incoming_log("ERROR db timeout", "app")
    assert result == {
        "raw_log_id": 42,
        "processed_log_id": 99,
        "cluster_id": 3,
        "severity": "critical",
    }


@pytest.mark.asyncio
async def test_handle_incoming_log_survives_ml_service_outage(monkeypatch):
    """The raw log must be recorded even when the ML service is unreachable —
    ingestion should never lose data because an enrichment step is down."""

    async def fake_insert_raw_log(text, source):
        return 7

    async def should_not_be_called(**kwargs):
        raise AssertionError("insert_processed_log must not run when ML enrichment fails")

    monkeypatch.setattr(main_module, "insert_raw_log", fake_insert_raw_log)
    monkeypatch.setattr(main_module, "insert_processed_log", should_not_be_called)

    async def failing_post(url, json):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(
        main_module.httpx, "AsyncClient", lambda *a, **kw: _FakeAsyncClient(failing_post)
    )

    result = await main_module.handle_incoming_log("some log line", "app")
    assert result["raw_log_id"] == 7
    assert result["processed_log_id"] is None
    assert "error" in result


@pytest.mark.asyncio
async def test_ingest_log_endpoint_returns_502_when_ml_enrichment_fails(monkeypatch):
    async def fake_handle(text, source):
        return {"raw_log_id": 7, "processed_log_id": None, "error": "boom"}

    monkeypatch.setattr(main_module, "handle_incoming_log", fake_handle)

    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        await main_module.ingest_log(main_module.IncomingLog(text="x", source="app"))
    assert exc_info.value.status_code == 502
