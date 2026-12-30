/**
 * Formatting, estimation, theme, and notification helpers.
 */

const PAUSE_TAG_RE = /(?<!\\)\[pause\s+(\d+(?:\.\d+)?)\s*(ms|s)?\s*\]/gi;
const SPEED_TAG_RE = /(?<!\\)\[speed\s+\d+(?:\.\d+)?\s*x?\s*\]([\s\S]*?)\[\/speed\]/gi;
const IPA_TAG_RE = /(?<!\\)\[([^\[\]\n]+?)\]\(\/([^/\n]+)\/\)/g;
const RESPELL_TAG_RE = /(?<!\\)\[([^\[\]\n|]+?)\|([^\[\]\n|]+?)\]/g;

export function stripMarkup(text) {
  return String(text || "")
    .replace(SPEED_TAG_RE, "$1")
    .replace(PAUSE_TAG_RE, " ")
    .replace(IPA_TAG_RE, "$1")
    .replace(RESPELL_TAG_RE, "$1")
    .replace(/\\\[/g, "[");
}

export function extractPauseSeconds(text) {
  let totalMs = 0;
  for (const match of String(text || "").matchAll(PAUSE_TAG_RE)) {
    const val = Number(match[1]) || 0;
    const unit = (match[2] || "s").toLowerCase();
    const ms = unit === "ms" ? val : val * 1000;
    totalMs += Math.max(50, Math.min(10000, ms));
  }
  return totalMs / 1000;
}

export function countWords(text) {
  const cleaned = stripMarkup(text);
  const matches = cleaned.match(/\b[\w']+\b/g);
  return matches ? matches.length : 0;
}

export function estimateDurationSeconds(text, speed = 1.0) {
  const words = countWords(text);
  const pauses = extractPauseSeconds(text);
  if (words === 0 && pauses === 0) return 0;
  const clamped = Math.max(0.5, Math.min(2.0, Number(speed) || 1.0));
  const speechSeconds = words > 0 ? ((words / 155) * 60) / clamped : 0;
  return Math.max(1, Math.round(speechSeconds + pauses));
}

export function formatDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

export function formatFriendlyDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  if (total < 60) return `~${total}s`;
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  if (mins < 60) {
    return secs > 0 ? `~${mins}m ${secs}s` : `~${mins}m`;
  }
  const hrs = Math.floor(mins / 60);
  const remMins = mins % 60;
  return `~${hrs}h ${remMins}m`;
}

export function formatBytes(bytes) {
  const size = Math.max(0, Number(bytes) || 0);
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  if (size < 1024 * 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(1)} MB`;
  return `${(size / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function formatRelativeDate(isoString) {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "";
  const diffSec = Math.round((Date.now() - date.getTime()) / 1000);
  if (diffSec < 45) return "Just now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  if (diffSec < 86400 * 7) return `${Math.floor(diffSec / 86400)}d ago`;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function toggleTheme() {
  const root = document.documentElement;
  const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  const current = root.dataset.theme || (prefersDark ? "dark" : "light");
  const next = current === "dark" ? "light" : "dark";
  root.dataset.theme = next;
  try {
    localStorage.setItem("hearthvoice-theme", next);
  } catch {
    // Ignore storage restrictions.
  }
  return next;
}

export function showToast(message, variant = "info", durationMs = 3600) {
  const region = document.getElementById("toast-region");
  if (!region) return;
  const toast = document.createElement("div");
  toast.className = `toast is-${variant}`;
  toast.textContent = message;
  region.appendChild(toast);
  window.setTimeout(() => {
    toast.remove();
  }, durationMs);
}

export function debounce(fn, delayMs) {
  let timer = null;
  return (...args) => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => fn(...args), delayMs);
  };
}
