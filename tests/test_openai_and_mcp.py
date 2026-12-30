"""Tests for British/Lewis defaults, OpenAI /v1/audio/speech API, MCP /mcp, and preview prewarming."""

from __future__ import annotations

import asyncio
import base64

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.routes.voices import prewarm_voice_previews
from app.tts.mock import MockTTSProvider


def test_default_voice_is_lewis_and_british_voices_lead(client: TestClient) -> None:
    health = client.get("/api/health").json()
    assert health["engine"]["default_voice"] == "bm_lewis"

    voices = client.get("/api/voices").json()
    assert voices[0]["id"] == "bm_lewis"
    assert voices[0]["name"] == "Lewis"
    assert voices[0]["accent"] == "British"


def test_openai_models_and_voices_discovery(client: TestClient) -> None:
    models = client.get("/v1/models")
    assert models.status_code == 200
    ids = [m["id"] for m in models.json()["data"]]
    assert "kokoro" in ids and "tts-1" in ids

    voices = client.get("/v1/audio/voices")
    assert voices.status_code == 200
    body = voices.json()
    assert body["default_voice"] == "bm_lewis"
    assert body["aliases"]["alloy"] == "bm_lewis"


def test_openai_speech_ephemeral_aliases_pcm_and_save_to_library(
    client: TestClient,
) -> None:
    # Default ephemeral WAV with OpenAI alias "alloy" -> bm_lewis + inline markup
    resp = client.post(
        "/v1/audio/speech",
        json={
            "model": "kokoro",
            "input": "Hello [Nginx|engine ex]! [pause 200ms] Ready.",
            "voice": "alloy",
            "response_format": "wav",
            "speed": 1.1,
        },
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("audio/wav")
    assert resp.headers["x-hearthvoice-voice"] == "bm_lewis"
    assert "x-hearthvoice-clip-id" not in resp.headers
    assert resp.content[:4] == b"RIFF"
    # Family library remains untouched
    assert client.get("/api/history").json()["total"] == 0

    # Raw PCM output with friendly name "Emma" -> bf_emma
    pcm = client.post(
        "/v1/audio/speech",
        json={
            "input": "Short raw PCM check.",
            "voice": "Emma",
            "response_format": "pcm",
        },
    )
    assert pcm.status_code == 200
    assert pcm.headers["content-type"].startswith("audio/pcm")
    assert pcm.headers["x-hearthvoice-voice"] == "bf_emma"
    assert len(pcm.content) > 100

    # Opt-in save_to_library=True persists clip and returns clip ID header
    saved = client.post(
        "/v1/audio/speech",
        json={
            "input": "Save this briefing for the family.",
            "voice": "bm_lewis",
            "response_format": "wav",
            "save_to_library": True,
            "title": "Morning Briefing",
        },
    )
    assert saved.status_code == 200
    clip_id = saved.headers.get("x-hearthvoice-clip-id")
    assert clip_id
    assert client.get("/api/history").json()["total"] == 1
    assert client.get(f"/api/history/{clip_id}").json()["title"] == "Morning Briefing"

    # Validation errors
    assert (
        client.post(
            "/v1/audio/speech",
            json={"input": "Hi", "voice": "nonexistent", "response_format": "wav"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/v1/audio/speech",
            json={
                "input": "Hi",
                "voice": "bm_lewis",
                "response_format": "pcm",
                "save_to_library": True,
            },
        ).status_code
        == 400
    )


def _mcp_call(client: TestClient, method: str, params: dict | None = None, req_id: int = 1):
    payload: dict = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        payload["params"] = params
    return client.post("/mcp", json=payload)


def test_mcp_lifecycle_tools_and_ephemeral_and_library_flows(
    client: TestClient,
) -> None:
    # GET /mcp returns 405 per Streamable HTTP spec; DELETE returns 204
    assert client.get("/mcp").status_code == 405
    assert client.delete("/mcp").status_code == 204

    # Initialize handshake
    init_resp = _mcp_call(
        client,
        "initialize",
        {"protocolVersion": "2025-03-26", "clientInfo": {"name": "test-agent", "version": "1.0"}},
    )
    assert init_resp.status_code == 200
    assert "mcp-session-id" in init_resp.headers
    init_body = init_resp.json()["result"]
    assert init_body["protocolVersion"] == "2025-03-26"
    assert init_body["serverInfo"]["name"] == "hearthvoice"

    # Notification returns 202 Accepted with no body
    notif = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert notif.status_code == 202

    # Ping & tools/list
    assert _mcp_call(client, "ping").json()["result"] == {}
    tools_resp = _mcp_call(client, "tools/list").json()["result"]["tools"]
    tool_names = {t["name"] for t in tools_resp}
    assert {
        "generate_speech",
        "list_voices",
        "search_library",
        "get_clip",
        "delete_clip",
        "get_server_status",
    } <= tool_names

    # list_voices filtered to British
    lv = _mcp_call(
        client,
        "tools/call",
        {"name": "list_voices", "arguments": {"accent": "British"}},
    ).json()["result"]
    assert lv["isError"] is False
    voices_data = lv["structuredContent"]
    assert voices_data["default_voice"] == "bm_lewis"
    assert all(v["accent"] == "British" for v in voices_data["voices"])
    assert any(v["id"] == "bm_lewis" and v["is_default"] for v in voices_data["voices"])

    # get_server_status
    status_res = _mcp_call(
        client, "tools/call", {"name": "get_server_status", "arguments": {}}
    ).json()["result"]["structuredContent"]
    assert status_res["default_voice"] == "bm_lewis"
    assert "markup_syntax" in status_res

    # generate_speech (ephemeral default -> NOT saved in Library, returns working audio_url)
    gen_eph = _mcp_call(
        client,
        "tools/call",
        {
            "name": "generate_speech",
            "arguments": {
                "text": "Good morning from an AI agent. [pause 200ms] Tea is ready.",
                "format": "wav",
            },
        },
    ).json()["result"]
    assert gen_eph["isError"] is False
    eph_data = gen_eph["structuredContent"]
    assert eph_data["voice_id"] == "bm_lewis"
    assert eph_data["saved_to_library"] is False
    assert "audio_base64" not in eph_data
    assert "/api/ephemeral/" in eph_data["audio_url"]
    assert eph_data["expires_in_seconds"] == 3600

    # Fetch the returned ephemeral URL directly
    eph_path = eph_data["audio_url"].split("http://testserver", 1)[-1]
    audio_resp = client.get(eph_path)
    assert audio_resp.status_code == 200
    assert audio_resp.content[:4] == b"RIFF"
    assert client.get("/api/history").json()["total"] == 0

    # generate_speech with include_audio_base64=True and save_to_library=True
    gen_saved = _mcp_call(
        client,
        "tools/call",
        {
            "name": "generate_speech",
            "arguments": {
                "text": "Saved [Kokoro](/kəkˈɔːɹoʊ/) note.",
                "voice_id": "bf_emma",
                "format": "wav",
                "title": "Agent Story",
                "save_to_library": True,
                "include_audio_base64": True,
            },
        },
    ).json()["result"]
    assert gen_saved["isError"] is False
    saved_data = gen_saved["structuredContent"]
    assert saved_data["saved_to_library"] is True
    assert saved_data["voice_id"] == "bf_emma"
    clip_id = saved_data["clip_id"]
    decoded = base64.b64decode(saved_data["audio_base64"])
    assert decoded[:4] == b"RIFF"
    assert any(block.get("type") == "audio" for block in gen_saved["content"])

    # search_library -> get_clip -> delete_clip
    searched = _mcp_call(
        client,
        "tools/call",
        {"name": "search_library", "arguments": {"query": "Agent Story"}},
    ).json()["result"]["structuredContent"]
    assert searched["total"] == 1
    assert searched["items"][0]["id"] == clip_id

    fetched = _mcp_call(
        client,
        "tools/call",
        {"name": "get_clip", "arguments": {"clip_id": clip_id}},
    ).json()["result"]["structuredContent"]
    assert fetched["title"] == "Agent Story"
    assert "[Kokoro]" in fetched["text"]

    deleted = _mcp_call(
        client,
        "tools/call",
        {"name": "delete_clip", "arguments": {"clip_id": clip_id}},
    ).json()["result"]["structuredContent"]
    assert deleted["deleted"] is True
    assert client.get("/api/history").json()["total"] == 0


def test_mcp_error_handling_and_batch(client: TestClient) -> None:
    # Malformed JSON
    bad_json = client.post(
        "/mcp", content="{not-json", headers={"Content-Type": "application/json"}
    )
    assert bad_json.status_code == 400
    assert bad_json.json()["error"]["code"] == -32700

    # Unknown method & unknown tool
    assert _mcp_call(client, "does/not/exist").json()["error"]["code"] == -32601
    assert (
        _mcp_call(client, "tools/call", {"name": "no_such_tool", "arguments": {}})
        .json()["error"]["code"]
        == -32602
    )

    # Tool-level validation error returns isError=True cleanly
    err = _mcp_call(
        client, "tools/call", {"name": "generate_speech", "arguments": {"text": "   "}}
    ).json()["result"]
    assert err["isError"] is True

    # Batch request
    batch = client.post(
        "/mcp",
        json=[
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ],
    )
    assert batch.status_code == 200
    assert len(batch.json()) == 2

    # Missing ephemeral clip returns 404
    assert client.get("/api/ephemeral/doesnotexist").status_code == 404


@pytest.mark.asyncio
async def test_prewarm_voice_previews_renders_all_and_skips_cached(
    settings: Settings,
    mock_provider: MockTTSProvider,
) -> None:
    locks: dict[str, asyncio.Lock] = {}
    sem = asyncio.Semaphore(1)

    first_count = await prewarm_voice_previews(
        settings=settings,
        provider=mock_provider,
        preview_locks=locks,
        semaphore=sem,
    )
    assert first_count == len(mock_provider.list_voices())
    assert (settings.previews_dir / "bm_lewis.wav").is_file()
    assert (settings.previews_dir / "bf_emma.wav").is_file()

    # Second run skips every already-cached file
    second_count = await prewarm_voice_previews(
        settings=settings,
        provider=mock_provider,
        preview_locks=locks,
        semaphore=sem,
    )
    assert second_count == 0
