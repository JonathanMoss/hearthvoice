"""Streamable HTTP MCP (Model Context Protocol) server endpoint at /mcp."""

from __future__ import annotations

import base64
import json
import uuid
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from app import __version__
from app.audio import AudioEncodingError, is_ffmpeg_available
from app.jobs import JobValidationError, clip_record_to_detail, clip_record_to_summary
from app.routes.history import _resolve_audio_path
from app.tts.base import TTSProviderError

router = APIRouter(tags=["mcp"])

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "generate_speech",
        "description": (
            "Generate natural local CPU speech audio from text using HearthVoice (Kokoro ONNX). "
            "Supports inline bracket directives: [pause 1.5s], [speed 0.8]text[/speed], "
            "[Nginx|engine ex], and exact IPA [Kokoro](/kəkˈɔːɹoʊ/). "
            "Clips are ephemeral by default (keeping the family library tidy) unless save_to_library is true. "
            "Returns direct audio/download URLs and metadata, with optional inline base64 audio."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Text or inline bracket markup to speak.",
                },
                "voice_id": {
                    "type": "string",
                    "description": (
                        "Voice ID (e.g. 'bm_lewis', 'bf_emma', 'bm_george', 'af_heart'), "
                        "friendly name ('Lewis'), or OpenAI alias. Defaults to 'bm_lewis'."
                    ),
                },
                "speed": {
                    "type": "number",
                    "minimum": 0.5,
                    "maximum": 2.0,
                    "default": 1.0,
                    "description": "Speaking pace multiplier (0.5 to 2.0).",
                },
                "format": {
                    "type": "string",
                    "enum": ["mp3", "wav"],
                    "description": "Output audio format (defaults to server default, usually mp3).",
                },
                "title": {
                    "type": "string",
                    "description": "Optional clip title (auto-generated from text if omitted).",
                },
                "save_to_library": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, persist the clip in the family Library. Default false (ephemeral).",
                },
                "include_audio_base64": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, also include base64-encoded audio bytes in the tool result.",
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "list_voices",
        "description": "List available HearthVoice local voices, optionally filtered by accent or gender.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "accent": {
                    "type": "string",
                    "enum": ["British", "American"],
                    "description": "Optional accent filter.",
                },
                "gender": {
                    "type": "string",
                    "enum": ["male", "female"],
                    "description": "Optional gender filter.",
                },
            },
        },
    },
    {
        "name": "search_library",
        "description": "Search or list saved clips in the family Library.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Optional search query matching clip titles, text, or voice name.",
                },
                "voice_id": {
                    "type": "string",
                    "description": "Optional voice ID filter (e.g. 'bm_lewis').",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 20,
                },
            },
        },
    },
    {
        "name": "get_clip",
        "description": "Get full metadata, source text, and playback URLs for a saved Library clip.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "clip_id": {
                    "type": "string",
                    "description": "ID of the saved Library clip.",
                }
            },
            "required": ["clip_id"],
        },
    },
    {
        "name": "delete_clip",
        "description": "Permanently delete a saved clip from the family Library and remove its audio file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "clip_id": {
                    "type": "string",
                    "description": "ID of the Library clip to delete.",
                }
            },
            "required": ["clip_id"],
        },
    },
    {
        "name": "get_server_status",
        "description": "Return HearthVoice engine status, default voice, library stats, and markup syntax guide.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


def _base_url(request: Request) -> str:
    public = request.app.state.settings.public_url
    if public:
        return public.rstrip("/")
    return str(request.base_url).rstrip("/")


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(
    req_id: Any, code: int, message: str, data: Any = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": error}


def _tool_success(
    payload: dict[str, Any],
    *,
    extra_content: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    content: list[dict[str, Any]] = [
        {"type": "text", "text": json.dumps(payload, indent=2)}
    ]
    if extra_content:
        content.extend(extra_content)
    return {
        "content": content,
        "structuredContent": payload,
        "isError": False,
    }


def _tool_error(message: str) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": message}],
        "isError": True,
    }


async def _execute_tool(
    name: str,
    arguments: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    settings = request.app.state.settings
    provider = request.app.state.provider
    repository = request.app.state.repository
    service = request.app.state.headless_service
    base = _base_url(request)

    if name == "list_voices":
        accent = arguments.get("accent")
        gender = arguments.get("gender")
        voices = []
        for v in provider.list_voices():
            if accent and v.accent.lower() != str(accent).lower():
                continue
            if gender and v.gender.lower() != str(gender).lower():
                continue
            voices.append(
                {
                    "id": v.id,
                    "name": v.name,
                    "accent": v.accent,
                    "gender": v.gender,
                    "lang": v.lang,
                    "description": v.description,
                    "is_default": v.id == settings.default_voice,
                }
            )
        return _tool_success({"default_voice": settings.default_voice, "voices": voices})

    if name == "get_server_status":
        status = provider.status()
        total_clips, total_duration, total_size = repository.get_stats()
        return _tool_success(
            {
                "app": settings.app_name,
                "version": __version__,
                "engine": status.engine,
                "state": status.state,
                "detail": status.detail,
                "default_voice": settings.default_voice,
                "ffmpeg_available": is_ffmpeg_available(),
                "ephemeral_ttl_seconds": settings.ephemeral_ttl_seconds,
                "library": {
                    "total_clips": total_clips,
                    "total_duration_seconds": total_duration,
                    "total_size_bytes": total_size,
                },
                "markup_syntax": {
                    "pause": "[pause 1.5s] or [pause 500ms]",
                    "speed": "[speed 0.85]slower phrase[/speed]",
                    "respelling": "[Nginx|engine ex]",
                    "ipa": "[Kokoro](/kəkˈɔːɹoʊ/)",
                },
            }
        )

    if name == "search_library":
        query = arguments.get("query")
        voice_id = arguments.get("voice_id")
        limit = max(1, min(50, int(arguments.get("limit", 20))))
        records, total = repository.list_clips(
            query=str(query) if query else None,
            voice_id=str(voice_id) if voice_id else None,
            limit=limit,
            offset=0,
        )
        items = []
        for rec in records:
            summary = clip_record_to_summary(rec).model_dump()
            summary["audio_url"] = f"{base}{summary['audio_url']}"
            summary["download_url"] = f"{base}{summary['download_url']}"
            summary.pop("peaks", None)
            items.append(summary)
        return _tool_success({"total": total, "items": items})

    if name == "get_clip":
        clip_id = str(arguments.get("clip_id") or "").strip()
        if not clip_id:
            return _tool_error("clip_id is required.")
        rec = repository.get_clip(clip_id)
        if rec is None:
            return _tool_error(f"Clip '{clip_id}' not found.")
        detail = clip_record_to_detail(rec).model_dump()
        detail["audio_url"] = f"{base}{detail['audio_url']}"
        detail["download_url"] = f"{base}{detail['download_url']}"
        detail.pop("peaks", None)
        return _tool_success(detail)

    if name == "delete_clip":
        clip_id = str(arguments.get("clip_id") or "").strip()
        if not clip_id:
            return _tool_error("clip_id is required.")
        deleted = repository.delete_clip(clip_id)
        if deleted is None:
            return _tool_error(f"Clip '{clip_id}' not found.")
        audio_path = _resolve_audio_path(settings.audio_dir, deleted.filename)
        audio_path.unlink(missing_ok=True)
        return _tool_success({"deleted": True, "clip_id": clip_id, "title": deleted.title})

    if name == "generate_speech":
        text = arguments.get("text")
        if not isinstance(text, str) or not text.strip():
            return _tool_error("Parameter 'text' must be a non-empty string.")
        voice_id = arguments.get("voice_id")
        speed = float(arguments.get("speed", 1.0))
        fmt = arguments.get("format")
        if fmt is not None and fmt not in {"mp3", "wav"}:
            return _tool_error("Parameter 'format' must be 'mp3' or 'wav'.")
        title = arguments.get("title")
        save_to_library = bool(arguments.get("save_to_library", False))
        include_b64 = bool(arguments.get("include_audio_base64", False))

        try:
            result = await service.synthesize(
                text=text,
                voice=str(voice_id) if voice_id else None,
                speed=speed,
                fmt=fmt,
                title=str(title) if title else None,
                save_to_library=save_to_library,
                store_ephemeral=not save_to_library,
                return_bytes=include_b64,
            )
        except (JobValidationError, TTSProviderError, AudioEncodingError) as exc:
            return _tool_error(str(exc))

        if result.saved_to_library and result.clip_id:
            audio_path_url = f"/api/history/{result.clip_id}/audio"
        else:
            audio_path_url = f"/api/ephemeral/{result.ephemeral_token}"

        payload: dict[str, Any] = {
            "title": result.title,
            "voice_id": result.voice_id,
            "voice_name": result.voice_name,
            "format": result.format,
            "mime_type": result.media_type,
            "duration_seconds": result.duration_seconds,
            "file_size_bytes": result.file_size_bytes,
            "saved_to_library": result.saved_to_library,
            "audio_url": f"{base}{audio_path_url}",
            "download_url": f"{base}{audio_path_url}?download=1",
        }
        if result.clip_id:
            payload["clip_id"] = result.clip_id
        if result.expires_in_seconds is not None:
            payload["expires_in_seconds"] = result.expires_in_seconds

        extra_content: list[dict[str, Any]] | None = None
        if include_b64 and result.audio_bytes is not None:
            encoded = base64.b64encode(result.audio_bytes).decode("ascii")
            payload["audio_base64"] = encoded
            extra_content = [
                {"type": "audio", "data": encoded, "mimeType": result.media_type}
            ]

        return _tool_success(payload, extra_content=extra_content)

    return _tool_error(f"Unknown tool '{name}'.")


async def _handle_jsonrpc_message(
    msg: Any,
    request: Request,
) -> tuple[dict[str, Any] | None, str | None]:
    """Handle one JSON-RPC 2.0 request/notification. Returns (response_or_None, new_session_id)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        req_id = msg.get("id") if isinstance(msg, dict) else None
        return _jsonrpc_error(req_id, -32600, "Invalid JSON-RPC 2.0 request."), None

    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    is_notification = "id" not in msg

    if method == "initialize":
        requested_ver = params.get("protocolVersion")
        negotiated = (
            requested_ver
            if requested_ver in SUPPORTED_PROTOCOL_VERSIONS
            else DEFAULT_PROTOCOL_VERSION
        )
        session_id = uuid.uuid4().hex
        result = {
            "protocolVersion": negotiated,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {
                "name": "hearthvoice",
                "version": __version__,
            },
            "instructions": (
                "HearthVoice generates local text-to-speech audio. Default voice is 'bm_lewis' (Lewis, British). "
                "Clips are ephemeral by default unless save_to_library=true."
            ),
        }
        return _jsonrpc_result(req_id, result), session_id

    if method in {"notifications/initialized", "notifications/cancelled"}:
        return None, None

    if method == "ping":
        return (None if is_notification else _jsonrpc_result(req_id, {})), None

    if method == "tools/list":
        return (
            None if is_notification else _jsonrpc_result(req_id, {"tools": MCP_TOOLS})
        ), None

    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not isinstance(arguments, dict):
            return (
                _jsonrpc_error(req_id, -32602, "Invalid params for tools/call."),
                None,
            )
        if not any(t["name"] == tool_name for t in MCP_TOOLS):
            return (
                _jsonrpc_error(req_id, -32602, f"Unknown tool '{tool_name}'."),
                None,
            )
        tool_result = await _execute_tool(tool_name, arguments, request)
        return (
            None if is_notification else _jsonrpc_result(req_id, tool_result)
        ), None

    if is_notification:
        return None, None
    return _jsonrpc_error(req_id, -32601, f"Method '{method}' not found."), None


@router.post("/mcp")
async def mcp_post(request: Request) -> Response:
    """Handle Streamable HTTP MCP JSON-RPC 2.0 requests (single or batch)."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content=_jsonrpc_error(None, -32700, "Parse error: invalid JSON body."),
        )

    headers: dict[str, str] = {}
    existing_session = request.headers.get("mcp-session-id")
    if existing_session:
        headers["Mcp-Session-Id"] = existing_session

    if isinstance(body, list):
        if not body:
            return JSONResponse(
                status_code=400,
                content=_jsonrpc_error(None, -32600, "Empty batch request."),
            )
        responses: list[dict[str, Any]] = []
        for item in body:
            resp, new_sid = await _handle_jsonrpc_message(item, request)
            if new_sid:
                headers["Mcp-Session-Id"] = new_sid
            if resp is not None:
                responses.append(resp)
        if not responses:
            return Response(status_code=202, headers=headers)
        return JSONResponse(content=responses, headers=headers)

    resp, new_sid = await _handle_jsonrpc_message(body, request)
    if new_sid:
        headers["Mcp-Session-Id"] = new_sid
    if resp is None:
        return Response(status_code=202, headers=headers)
    return JSONResponse(content=resp, headers=headers)


@router.delete("/mcp")
async def mcp_delete() -> Response:
    """Acknowledge MCP session termination."""
    return Response(status_code=204)


@router.get("/mcp")
async def mcp_get() -> Response:
    """Indicate Streamable HTTP POST-only mode (no server-initiated SSE)."""
    return Response(status_code=405, headers={"Allow": "POST, DELETE"})
