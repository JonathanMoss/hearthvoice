/**
 * API client for HearthVoice backend endpoints and SSE progress streams.
 */

async function requestJson(url, options = {}) {
  const response = await fetch(url, options);
  if (response.status === 204) return null;

  let data = null;
  try {
    data = await response.json();
  } catch {
    // Non-JSON response fallback.
  }

  if (!response.ok) {
    const detail = data && typeof data.detail === "string"
      ? data.detail
      : `Request failed (${response.status})`;
    throw new Error(detail);
  }
  return data;
}

export const api = {
  getHealth() {
    return requestJson("/api/health");
  },

  getStats() {
    return requestJson("/api/stats");
  },

  getVoices() {
    return requestJson("/api/voices");
  },

  synthesize(payload) {
    return requestJson("/api/synthesize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  getJob(jobId) {
    return requestJson(`/api/jobs/${encodeURIComponent(jobId)}`);
  },

  cancelJob(jobId) {
    return requestJson(`/api/jobs/${encodeURIComponent(jobId)}`, {
      method: "DELETE",
    });
  },

  async extractFile(file) {
    const formData = new FormData();
    formData.append("file", file);
    return requestJson("/api/extract", {
      method: "POST",
      body: formData,
    });
  },

  listHistory({ q = "", voiceId = "", limit = 60, offset = 0 } = {}) {
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (voiceId) params.set("voice_id", voiceId);
    params.set("limit", String(limit));
    params.set("offset", String(offset));
    return requestJson(`/api/history?${params.toString()}`);
  },

  getClip(clipId) {
    return requestJson(`/api/history/${encodeURIComponent(clipId)}`);
  },

  renameClip(clipId, title) {
    return requestJson(`/api/history/${encodeURIComponent(clipId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    });
  },

  deleteClip(clipId) {
    return requestJson(`/api/history/${encodeURIComponent(clipId)}`, {
      method: "DELETE",
    });
  },

  /**
   * Subscribe to job progress via SSE with automatic polling fallback.
   */
  watchJob(jobId, onUpdate) {
    let closed = false;
    let pollTimer = null;
    let source = null;

    const cleanup = () => {
      closed = true;
      if (source) {
        source.close();
        source = null;
      }
      if (pollTimer) {
        window.clearInterval(pollTimer);
        pollTimer = null;
      }
    };

    const handleSnapshot = (snapshot) => {
      if (closed) return;
      onUpdate(snapshot);
      if (["completed", "failed", "cancelled"].includes(snapshot.status)) {
        cleanup();
      }
    };

    const startPolling = () => {
      if (closed || pollTimer) return;
      const poll = async () => {
        if (closed) return;
        try {
          const snapshot = await api.getJob(jobId);
          handleSnapshot(snapshot);
        } catch {
          // Keep retrying briefly on transient network hiccups.
        }
      };
      poll();
      pollTimer = window.setInterval(poll, 700);
    };

    if (typeof window.EventSource === "function") {
      source = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);
      source.addEventListener("progress", (event) => {
        try {
          handleSnapshot(JSON.parse(event.data));
        } catch {
          // Ignore malformed event frame.
        }
      });
      source.onerror = () => {
        if (source) {
          source.close();
          source = null;
        }
        startPolling();
      };
    } else {
      startPolling();
    }

    return cleanup;
  },
};
