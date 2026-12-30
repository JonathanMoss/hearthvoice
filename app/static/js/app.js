/**
 * HearthVoice — Main frontend application controller.
 */

import { api } from "./api.js";
import { LibraryController } from "./library.js";
import { AudioPlayerController } from "./player.js";
import {
  countWords,
  estimateDurationSeconds,
  formatBytes,
  formatFriendlyDuration,
  showToast,
  toggleTheme,
} from "./utils.js";

const SAMPLE_TITLE = "Welcome to HearthVoice";
const SAMPLE_TEXT =
  "Welcome to HearthVoice, your private home text-to-speech studio. " +
  "Everything runs locally on your homelab server — no subscriptions, no cloud uploads, and no logins to remember.\n\n" +
  "Paste an article from the web, drop in a PDF or Markdown note, pick a voice you enjoy, and listen anywhere around the house.";

const MARKUP_DEMO_TITLE = "Pronunciation & Pacing Demo";
const MARKUP_DEMO_TEXT =
  "Welcome to [Kokoro](/kəkˈɔːɹoʊ/) on your [Nginx|engine ex] homelab server. [pause 1.2s]\n\n" +
  "[speed 0.82]Notice how this line slows down calmly for emphasis,[/speed] " +
  "and then returns smoothly to normal pace! [pause 600ms] " +
  "You can even teach tricky names like [Saoirse|Seer-sha] right in the text.";

const state = {
  voices: [],
  accentFilter: "British",
  selectedVoiceId: "bm_lewis",
  format: "mp3",
  ffmpegAvailable: true,
  maxTextChars: 200_000,
  sourceFilename: null,
  activeJobId: null,
  liveStreamStartedJobId: null,
  stopWatchingJob: null,
  previewAudio: new Audio(),
  previewVoiceId: null,
  healthPollTimer: null,
};

// DOM References
const dom = {
  enginePill: document.getElementById("engine-pill"),
  enginePillText: document.getElementById("engine-pill-text"),
  storagePillText: document.getElementById("storage-pill-text"),
  themeToggle: document.getElementById("theme-toggle"),
  connectBtn: document.getElementById("connect-btn"),
  connectModal: document.getElementById("connect-modal"),
  connectCloseBtn: document.getElementById("connect-close-btn"),
  connectDoneBtn: document.getElementById("connect-done-btn"),
  connectTabs: document.querySelectorAll("[data-connect-tab]"),
  connectPanelMcp: document.getElementById("tab-panel-mcp"),
  connectPanelApi: document.getElementById("tab-panel-api"),
  mcpEndpointUrl: document.getElementById("mcp-endpoint-url"),
  mcpConfigSnippet: document.getElementById("mcp-config-snippet"),
  mcpToolsSchema: document.getElementById("mcp-tools-schema"),
  openaiSpeechUrl: document.getElementById("openai-speech-url"),
  openaiBaseUrl: document.getElementById("openai-base-url"),
  apiCurlSnippet: document.getElementById("api-curl-snippet"),
  apiPythonSnippet: document.getElementById("api-python-snippet"),

  studioForm: document.getElementById("studio-form"),
  titleInput: document.getElementById("clip-title"),
  textInput: document.getElementById("text-input"),
  editorWrap: document.getElementById("editor-wrap"),
  fileInput: document.getElementById("file-input"),
  uploadBtn: document.getElementById("upload-btn"),
  sampleBtn: document.getElementById("sample-btn"),
  clearBtn: document.getElementById("clear-btn"),
  toolbarBtns: document.querySelectorAll("[data-insert]"),
  guideToggleBtn: document.getElementById("guide-toggle-btn"),
  syntaxGuide: document.getElementById("syntax-guide"),
  guideDemoBtn: document.getElementById("guide-demo-btn"),
  sourceBadge: document.getElementById("source-badge"),
  wordCount: document.getElementById("word-count"),
  charCount: document.getElementById("char-count"),
  estDuration: document.getElementById("est-duration"),

  voiceGrid: document.getElementById("voice-grid"),
  selectedVoiceSummary: document.getElementById("selected-voice-summary"),
  accentTabs: document.querySelectorAll("[data-accent]"),

  speedRange: document.getElementById("speed-range"),
  speedValue: document.getElementById("speed-value"),
  speedPresets: document.querySelectorAll("[data-speed]"),
  fmtMp3: document.getElementById("fmt-mp3"),
  fmtWav: document.getElementById("fmt-wav"),

  generateBtn: document.getElementById("generate-btn"),
  generateBtnLabel: document.getElementById("generate-btn-label"),
  progressCard: document.getElementById("progress-card"),
  progressMessage: document.getElementById("progress-message"),
  progressPct: document.getElementById("progress-pct"),
  progressBarWrap: document.getElementById("progress-bar-wrap"),
  progressFill: document.getElementById("progress-fill"),
  cancelJobBtn: document.getElementById("cancel-job-btn"),
};

let player = null;
let library = null;

function updateEditorMetrics() {
  const text = dom.textInput.value;
  const words = countWords(text);
  const chars = text.length;
  const speed = Number(dom.speedRange.value) || 1.0;
  const estSeconds = estimateDurationSeconds(text, speed);

  dom.wordCount.textContent = `${words.toLocaleString()} ${words === 1 ? "word" : "words"}`;
  dom.charCount.textContent = `${chars.toLocaleString()} chars`;
  dom.charCount.classList.toggle("is-warning", chars > state.maxTextChars);
  dom.estDuration.textContent = `${formatFriendlyDuration(estSeconds)} listen`;
  dom.clearBtn.disabled = !text.trim() && !dom.titleInput.value.trim();

  if (state.sourceFilename) {
    dom.sourceBadge.hidden = false;
    dom.sourceBadge.textContent = `Imported: ${state.sourceFilename}`;
  } else {
    dom.sourceBadge.hidden = true;
  }
}

function setFormat(fmt) {
  if (fmt === "mp3" && !state.ffmpegAvailable) {
    fmt = "wav";
  }
  state.format = fmt;
  dom.fmtMp3.classList.toggle("is-active", fmt === "mp3");
  dom.fmtMp3.setAttribute("aria-checked", String(fmt === "mp3"));
  dom.fmtWav.classList.toggle("is-active", fmt === "wav");
  dom.fmtWav.setAttribute("aria-checked", String(fmt === "wav"));
}

function setSpeed(value) {
  const numeric = Math.max(0.5, Math.min(2.0, Number(value) || 1.0));
  dom.speedRange.value = String(numeric);
  dom.speedValue.textContent = `${numeric.toFixed(2)}\u00d7`;
  for (const chip of dom.speedPresets) {
    chip.classList.toggle("is-active", Math.abs(Number(chip.dataset.speed) - numeric) < 0.01);
  }
  updateEditorMetrics();
}

function stopVoicePreview() {
  state.previewAudio.pause();
  state.previewAudio.currentTime = 0;
  state.previewVoiceId = null;
  renderVoiceGrid();
}

function toggleVoicePreview(voiceId) {
  if (state.previewVoiceId === voiceId && !state.previewAudio.paused) {
    stopVoicePreview();
    return;
  }

  state.previewVoiceId = voiceId;
  renderVoiceGrid();
  state.previewAudio.src = `/api/voices/${encodeURIComponent(voiceId)}/preview`;
  state.previewAudio.play().catch(() => {
    state.previewVoiceId = null;
    renderVoiceGrid();
    showToast("Could not play voice preview yet.", "error");
  });
}

function renderVoiceGrid() {
  dom.voiceGrid.replaceChildren();
  const filtered = state.voices.filter(
    (v) => state.accentFilter === "all" || v.accent === state.accentFilter,
  );

  const selected = state.voices.find((v) => v.id === state.selectedVoiceId);
  dom.selectedVoiceSummary.textContent = selected
    ? `${selected.name} \u00b7 ${selected.accent} ${selected.gender}`
    : "";

  const fragment = document.createDocumentFragment();
  for (const voice of filtered) {
    const isSelected = voice.id === state.selectedVoiceId;
    const isPreviewing = voice.id === state.previewVoiceId;

    const card = document.createElement("div");
    card.className = `voice-card${isSelected ? " is-selected" : ""}`;
    card.setAttribute("role", "radio");
    card.setAttribute("aria-checked", String(isSelected));
    card.tabIndex = 0;

    const selectVoice = () => {
      state.selectedVoiceId = voice.id;
      try {
        localStorage.setItem("hearthvoice-voice", voice.id);
      } catch {}
      renderVoiceGrid();
    };

    card.addEventListener("click", selectVoice);
    card.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectVoice();
      }
    });

    const top = document.createElement("div");
    top.className = "voice-card-top";

    const name = document.createElement("span");
    name.className = "voice-name";
    name.textContent = voice.name;

    const previewBtn = document.createElement("button");
    previewBtn.type = "button";
    previewBtn.className = `voice-preview-btn${isPreviewing ? " is-playing" : ""}`;
    previewBtn.title = isPreviewing ? "Stop preview" : `Preview ${voice.name}`;
    previewBtn.setAttribute("aria-label", isPreviewing ? `Stop ${voice.name} preview` : `Preview ${voice.name}`);
    previewBtn.textContent = isPreviewing ? "\u25a0" : "\u25b6";
    previewBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      toggleVoicePreview(voice.id);
    });

    top.append(name, previewBtn);

    const meta = document.createElement("span");
    meta.className = "voice-meta";
    meta.textContent = `${voice.accent} \u00b7 ${voice.gender === "female" ? "Female" : "Male"}`;

    const desc = document.createElement("span");
    desc.className = "voice-desc";
    desc.textContent = voice.description;

    card.append(top, meta, desc);
    fragment.appendChild(card);
  }

  dom.voiceGrid.appendChild(fragment);
}

async function refreshHealth() {
  try {
    const health = await api.getHealth();
    const eng = health.engine;
    state.ffmpegAvailable = eng.ffmpeg_available;
    state.maxTextChars = eng.max_text_chars;

    dom.fmtMp3.disabled = !eng.ffmpeg_available;
    dom.fmtMp3.title = eng.ffmpeg_available ? "MP3 audio (compact)" : "ffmpeg is not available; using WAV";
    if (!eng.ffmpeg_available && state.format === "mp3") {
      setFormat("wav");
    }

    dom.enginePill.classList.remove("is-ready", "is-busy", "is-error");
    dom.enginePill.title = eng.detail;

    if (eng.state === "ready") {
      dom.enginePill.classList.add("is-ready");
      dom.enginePillText.textContent = eng.engine === "mock" ? "Demo Engine Ready" : "Kokoro CPU Ready";
      if (state.healthPollTimer) {
        window.clearInterval(state.healthPollTimer);
        state.healthPollTimer = null;
      }
    } else if (eng.state === "downloading" || eng.state === "not_downloaded") {
      dom.enginePill.classList.add("is-busy");
      dom.enginePillText.textContent = eng.state === "downloading" ? "Downloading model..." : "Model pending";
      if (!state.healthPollTimer) {
        state.healthPollTimer = window.setInterval(refreshHealth, 3000);
      }
    } else {
      dom.enginePill.classList.add("is-error");
      dom.enginePillText.textContent = "Engine issue";
    }
  } catch {
    dom.enginePill.classList.remove("is-ready", "is-busy");
    dom.enginePill.classList.add("is-error");
    dom.enginePillText.textContent = "Offline";
  }
}

async function refreshStats() {
  try {
    const stats = await api.getStats();
    const label = `${stats.total_clips} ${stats.total_clips === 1 ? "clip" : "clips"}`;
    dom.storagePillText.textContent = stats.total_size_bytes > 0
      ? `${label} \u00b7 ${formatBytes(stats.total_size_bytes)}`
      : label;
  } catch {
    // Non-fatal.
  }
}

function setGeneratingUI(active, job = null) {
  dom.generateBtn.disabled = active;
  dom.generateBtnLabel.textContent = active ? "Generating..." : "Generate Speech";
  dom.progressCard.hidden = !active;

  if (job) {
    const pct = Math.round((job.progress || 0) * 100);
    dom.progressMessage.textContent = job.message || "Generating speech...";
    dom.progressPct.textContent = `${pct}%`;
    dom.progressFill.style.width = `${pct}%`;
    dom.progressBarWrap.setAttribute("aria-valuenow", String(pct));
  }
}

async function handleGenerate(event) {
  event.preventDefault();
  if (state.activeJobId) return;

  const text = dom.textInput.value;
  if (!text.trim()) {
    showToast("Please enter or import some text first.", "error");
    dom.textInput.focus();
    return;
  }

  if (text.length > state.maxTextChars) {
    showToast(`Text exceeds the ${state.maxTextChars.toLocaleString()}-character limit.`, "error");
    return;
  }

  stopVoicePreview();
  setGeneratingUI(true, { progress: 0.03, message: "Starting synthesis..." });

  try {
    const job = await api.synthesize({
      text,
      voice_id: state.selectedVoiceId,
      speed: Number(dom.speedRange.value) || 1.0,
      format: state.format,
      title: dom.titleInput.value.trim() || null,
      source_filename: state.sourceFilename,
    });

    state.activeJobId = job.id;
    state.liveStreamStartedJobId = null;
    setGeneratingUI(true, job);

    state.stopWatchingJob = api.watchJob(job.id, async (snapshot) => {
      if (snapshot.status === "completed") {
        const startedLive = state.liveStreamStartedJobId === job.id;
        state.activeJobId = null;
        state.liveStreamStartedJobId = null;
        setGeneratingUI(false);
        showToast(`"${snapshot.title}" saved to Library.`, "success");
        await Promise.all([library.refresh(), refreshStats(), refreshHealth()]);
        if (snapshot.clip) {
          if (player.isStreamingJob(job.id)) {
            player.finishLiveStream(snapshot.clip);
          } else if (!startedLive) {
            player.loadClip(snapshot.clip, { autoplay: true });
          }
        }
      } else if (snapshot.status === "failed") {
        state.activeJobId = null;
        state.liveStreamStartedJobId = null;
        setGeneratingUI(false);
        player.stopLiveStream(job.id);
        showToast(snapshot.error || "Speech synthesis failed.", "error", 5500);
        refreshHealth();
      } else if (snapshot.status === "cancelled") {
        state.activeJobId = null;
        state.liveStreamStartedJobId = null;
        setGeneratingUI(false);
        player.stopLiveStream(job.id);
        showToast("Synthesis cancelled.", "info");
      } else {
        setGeneratingUI(true, snapshot);
        if (snapshot.ready_chunks >= 1) {
          if (state.liveStreamStartedJobId !== job.id) {
            state.liveStreamStartedJobId = job.id;
            player.startLiveStream(snapshot);
          } else {
            player.updateLiveStream(snapshot);
          }
        }
      }
    });
  } catch (err) {
    state.activeJobId = null;
    setGeneratingUI(false);
    showToast(err.message, "error", 5000);
  }
}

async function handleFileUpload(file) {
  if (!file) return;
  dom.uploadBtn.disabled = true;
  try {
    const extracted = await api.extractFile(file);
    dom.textInput.value = extracted.text;
    if (!dom.titleInput.value.trim()) {
      dom.titleInput.value = extracted.suggested_title;
    }
    state.sourceFilename = extracted.source_filename;
    updateEditorMetrics();
    showToast(
      `Imported ${extracted.source_filename} (${extracted.word_count.toLocaleString()} words).`,
      "success",
    );
  } catch (err) {
    showToast(err.message, "error", 5000);
  } finally {
    dom.uploadBtn.disabled = false;
    dom.fileInput.value = "";
  }
}

function insertMarkupSnippet(kind) {
  const el = dom.textInput;
  const start = el.selectionStart ?? el.value.length;
  const end = el.selectionEnd ?? el.value.length;
  const selected = el.value.slice(start, end);

  let snippet = "";
  let selectOffsetStart = 0;
  let selectOffsetEnd = 0;

  if (kind === "pause") {
    snippet = "[pause 1.0s]";
    selectOffsetStart = 7;
    selectOffsetEnd = 11;
  } else if (kind === "speed") {
    const inner = selected || "slower phrase";
    snippet = `[speed 0.85]${inner}[/speed]`;
    if (selected) {
      selectOffsetStart = 7;
      selectOffsetEnd = 11;
    } else {
      selectOffsetStart = 12;
      selectOffsetEnd = 12 + inner.length;
    }
  } else if (kind === "respell") {
    const word = selected || "Nginx";
    const spoken = selected ? "spoken like" : "engine ex";
    snippet = `[${word}|${spoken}]`;
    selectOffsetStart = word.length + 2;
    selectOffsetEnd = word.length + 2 + spoken.length;
  } else if (kind === "ipa") {
    const word = selected || "Kokoro";
    const ipa = selected ? "IPA" : "k\u0259k\u02c8\u0254\u02d0\u0279o\u028a";
    snippet = `[${word}](/${ipa}/)`;
    selectOffsetStart = word.length + 4;
    selectOffsetEnd = word.length + 4 + ipa.length;
  } else {
    return;
  }

  const before = el.value.slice(0, start);
  const after = el.value.slice(end);
  const needsLeadingSpace =
    kind === "pause" && before.length > 0 && !/\s$/.test(before);
  const prefix = needsLeadingSpace ? " " : "";

  el.value = `${before}${prefix}${snippet}${after}`;
  const base = start + prefix.length;
  el.focus();
  el.setSelectionRange(base + selectOffsetStart, base + selectOffsetEnd);
  updateEditorMetrics();
}

function populateConnectivitySnippets() {
  const origin = window.location.origin;
  const mcpUrl = `${origin}/mcp`;
  const speechUrl = `${origin}/v1/audio/speech`;
  const baseUrl = `${origin}/v1`;

  dom.mcpEndpointUrl.textContent = mcpUrl;
  dom.mcpConfigSnippet.textContent = JSON.stringify(
    {
      mcpServers: {
        hearthvoice: {
          url: mcpUrl,
        },
      },
    },
    null,
    2,
  );

  dom.openaiSpeechUrl.textContent = speechUrl;
  dom.openaiBaseUrl.textContent = baseUrl;
  dom.apiCurlSnippet.textContent =
    `curl -X POST ${speechUrl} \\\n` +
    `  -H "Content-Type: application/json" \\\n` +
    `  -d '{\n` +
    `    "model": "kokoro",\n` +
    `    "voice": "bm_lewis",\n` +
    `    "input": "Hello from HearthVoice! [pause 500ms] Ready to speak.",\n` +
    `    "response_format": "mp3",\n` +
    `    "speed": 1.0\n` +
    `  }' --output speech.mp3`;

  dom.apiPythonSnippet.textContent =
    `from openai import OpenAI\n\n` +
    `client = OpenAI(base_url="${baseUrl}", api_key="not-needed")\n` +
    `with client.audio.speech.with_streaming_response.create(\n` +
    `    model="kokoro",\n` +
    `    voice="bm_lewis",\n` +
    `    input="Good evening from your local homelab.",\n` +
    `    response_format="mp3",\n` +
    `) as response:\n` +
    `    response.stream_to_file("speech.mp3")`;
}

async function loadMcpToolsSchema() {
  if (dom.mcpToolsSchema.dataset.loaded === "true") return;
  dom.mcpToolsSchema.textContent = "Loading live MCP tool schemas...";
  try {
    const resp = await fetch("/mcp", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }),
    });
    const payload = await resp.json();
    const tools = payload?.result?.tools || [];
    dom.mcpToolsSchema.replaceChildren();

    const fragment = document.createDocumentFragment();
    for (const tool of tools) {
      const card = document.createElement("div");
      card.className = "tool-schema-card";

      const name = document.createElement("div");
      name.className = "tool-schema-name";
      name.textContent = tool.name;

      const desc = document.createElement("p");
      desc.className = "tool-schema-desc";
      desc.textContent = tool.description || "";

      card.append(name, desc);

      const props = tool.inputSchema?.properties || {};
      const required = new Set(tool.inputSchema?.required || []);
      const propEntries = Object.entries(props);
      if (propEntries.length > 0) {
        const wrap = document.createElement("div");
        wrap.className = "schema-table-wrap";
        const table = document.createElement("table");
        table.className = "schema-table";

        const thead = document.createElement("thead");
        const headRow = document.createElement("tr");
        for (const label of ["Argument", "Type", "Details"]) {
          const th = document.createElement("th");
          th.textContent = label;
          headRow.appendChild(th);
        }
        thead.appendChild(headRow);
        table.appendChild(thead);

        const tbody = document.createElement("tbody");
        for (const [key, spec] of propEntries) {
          const tr = document.createElement("tr");

          const tdArg = document.createElement("td");
          const code = document.createElement("code");
          code.textContent = key;
          tdArg.appendChild(code);
          if (required.has(key)) {
            const req = document.createElement("span");
            req.className = "req-pill";
            req.textContent = "required";
            tdArg.appendChild(req);
          }

          const tdType = document.createElement("td");
          const typeCode = document.createElement("code");
          typeCode.textContent = Array.isArray(spec.enum)
            ? spec.enum.join(" | ")
            : spec.type || "any";
          tdType.appendChild(typeCode);

          const tdDesc = document.createElement("td");
          const extras = [];
          if (spec.default !== undefined) extras.push(`default: ${JSON.stringify(spec.default)}`);
          if (spec.minimum !== undefined && spec.maximum !== undefined) {
            extras.push(`${spec.minimum}\u2013${spec.maximum}`);
          }
          const suffix = extras.length > 0 ? ` (${extras.join(", ")})` : "";
          tdDesc.textContent = `${spec.description || ""}${suffix}`;

          tr.append(tdArg, tdType, tdDesc);
          tbody.appendChild(tr);
        }

        table.appendChild(tbody);
        wrap.appendChild(table);
        card.appendChild(wrap);
      }

      fragment.appendChild(card);
    }

    dom.mcpToolsSchema.appendChild(fragment);
    dom.mcpToolsSchema.dataset.loaded = "true";
  } catch {
    dom.mcpToolsSchema.textContent = "Could not load MCP tool schemas from /mcp.";
  }
}

function setConnectTab(tabName) {
  for (const btn of dom.connectTabs) {
    const active = btn.dataset.connectTab === tabName;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  }
  dom.connectPanelMcp.hidden = tabName !== "mcp";
  dom.connectPanelApi.hidden = tabName !== "api";
}

function bindEvents() {
  dom.themeToggle.addEventListener("click", () => {
    toggleTheme();
    player.drawWaveform();
  });

  // External Connectivity modal (MCP & OpenAI/REST API)
  dom.connectBtn.addEventListener("click", () => {
    populateConnectivitySnippets();
    dom.connectModal.showModal();
    loadMcpToolsSchema();
  });
  dom.connectCloseBtn.addEventListener("click", () => dom.connectModal.close());
  dom.connectDoneBtn.addEventListener("click", () => dom.connectModal.close());
  dom.connectModal.addEventListener("click", (event) => {
    if (event.target === dom.connectModal) dom.connectModal.close();
  });
  for (const tab of dom.connectTabs) {
    tab.addEventListener("click", () => setConnectTab(tab.dataset.connectTab));
  }
  dom.connectModal.addEventListener("click", async (event) => {
    const btn = event.target.closest("[data-copy-target]");
    if (!btn) return;
    const target = document.getElementById(btn.dataset.copyTarget);
    if (!target) return;
    try {
      await navigator.clipboard.writeText(target.textContent || "");
      showToast("Copied to clipboard.", "success", 2000);
    } catch {
      showToast("Clipboard copy unavailable in this browser context.", "error");
    }
  });

  dom.textInput.addEventListener("input", () => {
    if (!dom.textInput.value.trim()) {
      state.sourceFilename = null;
    }
    updateEditorMetrics();
  });

  dom.titleInput.addEventListener("input", updateEditorMetrics);

  dom.textInput.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
      event.preventDefault();
      dom.studioForm.requestSubmit();
    }
  });

  dom.sampleBtn.addEventListener("click", () => {
    dom.titleInput.value = SAMPLE_TITLE;
    dom.textInput.value = SAMPLE_TEXT;
    state.sourceFilename = null;
    updateEditorMetrics();
    dom.textInput.focus();
  });

  dom.clearBtn.addEventListener("click", () => {
    dom.titleInput.value = "";
    dom.textInput.value = "";
    state.sourceFilename = null;
    updateEditorMetrics();
    dom.textInput.focus();
  });

  // Inline markup toolbar buttons
  for (const btn of dom.toolbarBtns) {
    btn.addEventListener("click", () => insertMarkupSnippet(btn.dataset.insert));
  }

  dom.guideToggleBtn.addEventListener("click", () => {
    const willOpen = dom.syntaxGuide.hidden;
    dom.syntaxGuide.hidden = !willOpen;
    dom.guideToggleBtn.setAttribute("aria-expanded", String(willOpen));
  });

  dom.guideDemoBtn.addEventListener("click", () => {
    dom.titleInput.value = MARKUP_DEMO_TITLE;
    dom.textInput.value = MARKUP_DEMO_TEXT;
    state.sourceFilename = null;
    updateEditorMetrics();
    dom.textInput.focus();
    showToast("Loaded pronunciation & pacing demo.", "info");
  });

  // File upload button & drag-and-drop onto editor
  dom.uploadBtn.addEventListener("click", () => dom.fileInput.click());
  dom.fileInput.addEventListener("change", () => {
    if (dom.fileInput.files && dom.fileInput.files[0]) {
      handleFileUpload(dom.fileInput.files[0]);
    }
  });

  let dragDepth = 0;
  dom.editorWrap.addEventListener("dragenter", (event) => {
    event.preventDefault();
    dragDepth += 1;
    dom.editorWrap.classList.add("is-dragging");
  });
  dom.editorWrap.addEventListener("dragover", (event) => {
    event.preventDefault();
  });
  dom.editorWrap.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) dom.editorWrap.classList.remove("is-dragging");
  });
  dom.editorWrap.addEventListener("drop", (event) => {
    event.preventDefault();
    dragDepth = 0;
    dom.editorWrap.classList.remove("is-dragging");
    const file = event.dataTransfer?.files?.[0];
    if (file) handleFileUpload(file);
  });

  // Accent tabs
  for (const tab of dom.accentTabs) {
    tab.addEventListener("click", () => {
      state.accentFilter = tab.dataset.accent;
      for (const btn of dom.accentTabs) {
        const active = btn === tab;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-selected", String(active));
      }
      renderVoiceGrid();
    });
  }

  // Speed controls
  dom.speedRange.addEventListener("input", () => setSpeed(dom.speedRange.value));
  for (const chip of dom.speedPresets) {
    chip.addEventListener("click", () => setSpeed(chip.dataset.speed));
  }

  // Format toggle
  dom.fmtMp3.addEventListener("click", () => setFormat("mp3"));
  dom.fmtWav.addEventListener("click", () => setFormat("wav"));

  // Form submit & cancel
  dom.studioForm.addEventListener("submit", handleGenerate);
  dom.cancelJobBtn.addEventListener("click", async () => {
    if (!state.activeJobId) return;
    try {
      await api.cancelJob(state.activeJobId);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  state.previewAudio.addEventListener("ended", () => {
    state.previewVoiceId = null;
    renderVoiceGrid();
  });
}

async function init() {
  player = new AudioPlayerController({
    onStateChange: (clipId, isPlaying) => {
      library.setPlaybackState(clipId, isPlaying);
    },
  });

  library = new LibraryController({
    onPlayClip: (clip) => {
      stopVoicePreview();
      if (player.activeClipId === clip.id) {
        player.togglePlay();
      } else {
        player.loadClip(clip, { autoplay: true });
      }
    },
    onLoadIntoEditor: (detail) => {
      dom.titleInput.value = detail.title;
      dom.textInput.value = detail.text;
      state.sourceFilename = detail.source_filename || null;
      if (state.voices.some((v) => v.id === detail.voice_id)) {
        state.selectedVoiceId = detail.voice_id;
        renderVoiceGrid();
      }
      setSpeed(detail.speed);
      updateEditorMetrics();
      dom.textInput.focus();
      showToast("Loaded clip text into the reading desk.", "info");
    },
    onClipMutated: ({ type, clip, clipId }) => {
      if (type === "rename" && clip) {
        player.updateTitle(clip.id, clip.title);
      } else if (type === "delete" && clipId) {
        player.clearIfActive(clipId);
      }
      refreshStats();
    },
  });

  bindEvents();
  setSpeed(1.0);
  updateEditorMetrics();

  try {
    const [health, voices] = await Promise.all([api.getHealth(), api.getVoices()]);
    state.voices = voices;

    let preferredVoice = health.engine.default_voice || "bm_lewis";
    state.selectedVoiceId = voices.some((v) => v.id === preferredVoice)
      ? preferredVoice
      : voices[0]?.id || "bm_lewis";

    const activeVoice = voices.find((v) => v.id === state.selectedVoiceId);
    state.accentFilter = activeVoice?.accent || "British";
    for (const btn of dom.accentTabs) {
      const active = btn.dataset.accent === state.accentFilter;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    }

    setFormat(health.engine.default_format);
    library.populateVoiceFilter(voices);
    renderVoiceGrid();
  } catch (err) {
    showToast(`Failed to initialize studio: ${err.message}`, "error");
  }

  await Promise.all([refreshHealth(), library.refresh(), refreshStats()]);
}

init();
