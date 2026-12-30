# HearthVoice

**HearthVoice** is a self-hosted, single-container text-to-speech studio built for homelabs, families, and AI agents. Paste text or upload `.txt`, `.md`, or `.pdf` documents in your browser — or connect external apps and AI agents headlessly via the built-in **MCP server (`/mcp`)** and **OpenAI-compatible Speech API (`/v1/audio/speech`)** — all running 100% locally on CPU via **Kokoro-82M (`kokoro-onnx`)**.

No cloud APIs, no subscriptions, no GPU required, and no login friction on your home network.

---

## Features

- **100% Local CPU Neural Voices**: Powered by `kokoro-onnx` (ONNX Runtime CPU) with 20 curated British and American English voices. Defaults to **Lewis (`bm_lewis`)** and British voices.
- **Pre-Rendered Instant Previews**: All 20 voice sample clips are pre-rendered in the background on startup into `/data/previews` so previewing voices is instant.
- **Clean Editorial Web Studio**:
  - Warm light & dark themes (follows system preference + manual toggle).
  - Distraction-free Reading Desk with one-click **Clear text**, live word/character counts, and estimated listening time.
  - Drag-and-drop document extraction for `.txt`, `.md`, and `.pdf` files.
  - Persistent bottom audio player dock with **progressive "listen while generating" playback** (large PDFs start playing in ~2 seconds as soon as chunk 1 is ready, then seamlessly hand off to the final downloadable MP3/WAV), interactive `<canvas>` waveform scrubber, ±15s skip controls, and playback speed control.
  - Built-in **API & MCP** top-bar button opening a tabbed connectivity modal with live LAN URLs, copyable snippets, and dynamically loaded tool schemas.
- **Inline Pronunciation & Pacing Markup**: Fine-tune pauses, speed, phonetic respelling, and exact IPA phonemes right inside your text.
- **Family Library**: SQLite-backed searchable clip history with full source text viewer, inline renaming, HTTP `Range` audio streaming, and clean deletion.
- **Headless API & MCP Server**:
  - **Streamable HTTP MCP (`/mcp`)** for AI agents (Claude Desktop, Cursor, n8n, custom agents).
  - **OpenAI-compatible `POST /v1/audio/speech`** for Open WebUI, Home Assistant, scripts, and OpenAI SDKs.
  - Ephemeral by default (keeps the family Library tidy), with opt-in `save_to_library`.
- **100% Containerized Deployment & Testing**: Multi-stage `Dockerfile` running as a non-root user with a single persistent `/data` volume, built-in `HEALTHCHECK`, and a dedicated `test` stage (`pytest` + coverage).

---

## Quick Start (Docker Compose)

```bash
cp .env.example .env
docker compose up -d --build
```

Open `http://<your-homelab-ip>:8080` in any browser on your LAN or VPN.

> **First boot note:** On first startup, HearthVoice automatically downloads `kokoro-v1.0.onnx` (~326 MB) and `voices-v1.0.bin` (~28 MB) into the persistent `/data/models` volume, then pre-renders all 20 voice previews into `/data/previews`. Subsequent container restarts are instant.

---

## Inline Pronunciation & Pacing Markup

You can type these directives directly in the editor (or use the formatting toolbar / **Syntax guide** above the text box), and they work identically through the web UI, OpenAI API, and MCP tools:

| Control | Syntax | Notes |
| --- | --- | --- |
| **Custom pause** | `[pause 1.5s]` or `[pause 500ms]` | Inserts exact silence from `50ms` to `10s` (leading, mid-sentence, or between paragraphs) |
| **Inline speed** | `[speed 0.85]Slow down here.[/speed]` | Temporarily overrides speaking pace (`0.5` to `2.0`) for the enclosed phrase |
| **Friendly respelling** | `[Nginx\|engine ex]` | Keeps `Nginx` in titles & excerpts while speaking `engine ex` |
| **Exact IPA phonemes** | `[Kokoro](/kəkˈɔːɹoʊ/)` | Injects raw IPA directly into Kokoro's phoneme stream seamlessly inside the sentence |
| **Literal bracket** | `\[not a tag]` | Escapes `[` so brackets are spoken literally |

---

## External Connectivity (MCP & Headless API)

Click **API & MCP** in the top navigation bar at any time to view live endpoints for your host, copy client snippets, or inspect live schemas. Interactive Swagger API docs are also available at `/docs`.

### 1. MCP Server (`POST /mcp` — Streamable HTTP)

HearthVoice exposes a native Streamable HTTP **Model Context Protocol** server (JSON-RPC 2.0, compatible with MCP spec `2025-03-26` and `2024-11-05`) on the same port as the web UI — no sidecar container or stdio bridge needed.

#### Client Configuration

```json
{
  "mcpServers": {
    "hearthvoice": {
      "url": "http://<your-homelab-ip>:8080/mcp"
    }
  }
}
```

#### Available MCP Tools

| Tool | Required Args | Optional Args | Description |
| --- | --- | --- | --- |
| `generate_speech` | `text` | `voice_id` (`"bm_lewis"`), `speed` (`1.0`), `format` (`"mp3"` \| `"wav"`), `title`, `save_to_library` (`false`), `include_audio_base64` (`false`) | Generates speech (supporting inline markup). Ephemeral by default (returns a direct `/api/ephemeral/<token>` URL valid for `HEARTHVOICE_EPHEMERAL_TTL_SECONDS`). Set `save_to_library: true` to persist to the family Library, or `include_audio_base64: true` to also return inline base64 audio. |
| `list_voices` | *(none)* | `accent` (`"British"` \| `"American"`), `gender` (`"male"` \| `"female"`) | Lists available voices, descriptions, and default voice marker. |
| `search_library` | *(none)* | `query`, `voice_id`, `limit` (`1`–`50`, default `20`) | Searches or lists saved clips in the family Library. |
| `get_clip` | `clip_id` | *(none)* | Returns full metadata, source text, and direct audio/download URLs for a saved clip. |
| `delete_clip` | `clip_id` | *(none)* | Permanently deletes a clip from the family Library and removes its audio file. |
| `get_server_status` | *(none)* | *(none)* | Returns engine readiness, default voice, library statistics, and inline markup syntax summary. |

---

### 2. OpenAI-Compatible Speech API (`POST /v1/audio/speech`)

Drop-in compatible with Open WebUI, Home Assistant, n8n, and official OpenAI SDKs. Point the client's `base_url` to `http://<your-homelab-ip>:8080/v1` (any placeholder API key works; no authentication is required on LAN).

#### cURL Example

```bash
curl -X POST http://localhost:8080/v1/audio/speech \
  -H "Content-Type: application/json" \
  -d '{
    "model": "kokoro",
    "voice": "bm_lewis",
    "input": "Tea is ready in the kitchen. [pause 800ms] Come downstairs!",
    "response_format": "mp3",
    "speed": 1.0
  }' --output announcement.mp3
```

#### Python (`openai` SDK) Example

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8080/v1", api_key="not-needed")

with client.audio.speech.with_streaming_response.create(
    model="kokoro",
    voice="bm_lewis",
    input="Good evening from your local homelab.",
    response_format="mp3",
) as response:
    response.stream_to_file("briefing.mp3")
```

#### Request Schema (`POST /v1/audio/speech`)

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `input` | `string` *(required)* | — | Text or inline bracket markup to speak |
| `voice` | `string` | `"bm_lewis"` | Kokoro ID (`bm_lewis`, `bf_emma`), friendly name (`Lewis`), or OpenAI alias |
| `model` | `string` | `"kokoro"` | Accepted for compatibility (`kokoro`, `tts-1`, `tts-1-hd`) |
| `response_format` | `"mp3"` \| `"wav"` \| `"pcm"` | `"mp3"` | Output encoding (`pcm` is 24 kHz mono 16-bit signed little-endian) |
| `speed` | `number` | `1.0` | Speaking pace (`0.5`–`2.0`) |
| `save_to_library` | `boolean` | `false` | HearthVoice extension: persist clip into the family Library (returns `X-HearthVoice-Clip-Id` response header) |
| `title` | `string \| null` | `null` | Optional clip title when `save_to_library` is `true` |

#### OpenAI Voice Alias Mapping

| OpenAI Name | HearthVoice / Kokoro Voice | Accent |
| --- | --- | --- |
| `alloy` | `bm_lewis` (Lewis) | British Male |
| `shimmer` | `bf_emma` (Emma) | British Female |
| `ash` | `bm_george` (George) | British Male |
| `sage` | `bf_isabella` (Isabella) | British Female |
| `coral` | `bf_alice` (Alice) | British Female |
| `verse` | `bm_daniel` (Daniel) | British Male |
| `fable` / `ballad` | `bm_fable` (Fable) | British Male |
| `echo` | `am_michael` (Michael) | American Male |
| `nova` | `af_nova` (Nova) | American Female |
| `onyx` | `am_onyx` (Onyx) | American Male |

### 3. HearthVoice Native REST Endpoints

| Method & Path | Purpose |
| --- | --- |
| `GET /v1/models` | OpenAI-compatible model discovery |
| `GET /v1/audio/voices` | Full voice catalog and OpenAI aliases |
| `GET /api/voices` | Voice catalog with accent, gender, and descriptions |
| `GET /api/voices/{voice_id}/preview` | Cached WAV voice preview |
| `POST /api/synthesize` | Enqueue async synthesis job for long-form text (`202 Accepted`) |
| `GET /api/jobs/{job_id}` | Poll synthesis job status, progress, `ready_chunks`, and `chunk_durations` |
| `GET /api/jobs/{job_id}/events` | Server-Sent Events (SSE) live progress stream |
| `GET /api/jobs/{job_id}/chunks/{chunk_index}` | Stream an individual ready WAV chunk for progressive playback |
| `DELETE /api/jobs/{job_id}` | Cancel an active or queued synthesis job |
| `POST /api/extract` | Extract clean text from uploaded `.txt`, `.md`, or `.pdf` |
| `GET /api/history` | Search & paginate saved Library clips (`?q=`, `?voice_id=`, `?limit=`, `?offset=`) |
| `GET /api/history/{clip_id}` | Full clip metadata and original text |
| `GET /api/history/{clip_id}/audio` | Stream audio with HTTP `Range` support (`?download=1` for attachment) |
| `PATCH /api/history/{clip_id}` | Rename a saved clip |
| `DELETE /api/history/{clip_id}` | Delete a saved clip and remove its audio file |
| `GET /api/ephemeral/{token}` | Stream/download a temporary MCP clip (`?download=1` for attachment) |
| `GET /api/health` | Service health, engine state, and server limits |
| `GET /api/stats` | Library clip count, total duration, disk usage, and active jobs |

---

## Configuration

All settings are configured via environment variables (see [.env.example](.env.example)):

| Variable | Default | Description |
| --- | --- | --- |
| `HEARTHVOICE_PORT` | `8080` | Host port mapped to container port `8080` |
| `HEARTHVOICE_DATA_DIR` | `/data` | Persistent storage root inside the container |
| `HEARTHVOICE_TTS_ENGINE` | `kokoro` | `kokoro` for local neural TTS, or `mock` for offline tone testing |
| `HEARTHVOICE_AUTO_DOWNLOAD_MODELS` | `true` | Automatically download Kokoro ONNX weights on first run |
| `HEARTHVOICE_MAX_CONCURRENT_JOBS` | `1` | Shared CPU concurrency limit across UI, API, and MCP |
| `HEARTHVOICE_MAX_TEXT_CHARS` | `200000` | Maximum characters per reading |
| `HEARTHVOICE_MAX_UPLOAD_MB` | `10` | Maximum uploaded `.txt`/`.md`/`.pdf` size in MB |
| `HEARTHVOICE_DEFAULT_VOICE` | `bm_lewis` | Default voice ID (`bm_lewis` = Lewis, British) |
| `HEARTHVOICE_DEFAULT_FORMAT` | `mp3` | Default output format (`mp3` or `wav`) |
| `HEARTHVOICE_EPHEMERAL_TTL_SECONDS` | `3600` | Expiration lifetime (seconds) for ephemeral MCP clips |
| `HEARTHVOICE_PUBLIC_URL` | *(auto)* | Optional public base URL for links returned by MCP (e.g. `https://voice.home.arpa`) |
| `HEARTHVOICE_CPU_LIMIT` | `2.0` | Docker CPU core cap so synthesis never starves other homelab services |
| `HEARTHVOICE_ONNX_THREADS` | `2` | ONNX Runtime CPU intra-op thread count (recommended `<= HEARTHVOICE_CPU_LIMIT`) |
| `HEARTHVOICE_ONNX_ALLOW_SPINNING` | `false` | Disables ONNX busy-wait thread spinning to prevent 100% CPU spikes on short clips |

---

## Containerized Unit & Integration Tests

Tests run completely inside Docker using the multi-stage `test` target (excluded from the lean production `runtime` image):

```bash
docker compose run --rm --build test
```

Or with plain `docker`:

```bash
docker build --target test -t hearthvoice:test .
docker run --rm hearthvoice:test
```

---

## License

HearthVoice is free software licensed under the **GNU General Public License v3.0** — see [LICENSE](LICENSE) for details.
