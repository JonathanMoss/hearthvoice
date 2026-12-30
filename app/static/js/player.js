/**
 * Custom editorial audio player with interactive canvas waveform scrubber.
 */

import { formatDuration } from "./utils.js";

const PLAYBACK_RATES = [0.75, 1.0, 1.25, 1.5, 2.0];

export class AudioPlayerController {
  constructor({ onStateChange } = {}) {
    this.onStateChange = onStateChange || (() => {});
    this.currentClip = null;
    this.peaks = [];
    this.hoverRatio = null;
    this.rateIndex = 1;
    this.dragging = false;

    this.dock = document.getElementById("player-dock");
    this.audio = document.getElementById("audio-element");
    this.playBtn = document.getElementById("player-play-btn");
    this.iconPlay = document.getElementById("player-icon-play");
    this.iconPause = document.getElementById("player-icon-pause");
    this.backBtn = document.getElementById("player-back-btn");
    this.fwdBtn = document.getElementById("player-fwd-btn");
    this.rateBtn = document.getElementById("player-rate-btn");
    this.muteBtn = document.getElementById("player-mute-btn");
    this.volOn = document.getElementById("vol-icon-on");
    this.volOff = document.getElementById("vol-icon-off");
    this.downloadLink = document.getElementById("player-download-link");
    this.titleEl = document.getElementById("player-title");
    this.subEl = document.getElementById("player-sub");
    this.currentEl = document.getElementById("player-current");
    this.durationEl = document.getElementById("player-duration");
    this.waveWrap = document.getElementById("waveform-wrap");
    this.canvas = document.getElementById("waveform-canvas");
    this.ctx = this.canvas.getContext("2d");

    this._bindEvents();
  }

  _bindEvents() {
    this.playBtn.addEventListener("click", () => this.togglePlay());
    this.backBtn.addEventListener("click", () => this.seekBy(-15));
    this.fwdBtn.addEventListener("click", () => this.seekBy(15));

    this.rateBtn.addEventListener("click", () => {
      this.rateIndex = (this.rateIndex + 1) % PLAYBACK_RATES.length;
      const rate = PLAYBACK_RATES[this.rateIndex];
      this.audio.playbackRate = rate;
      this.rateBtn.textContent = `${rate.toFixed(rate % 1 === 0 ? 1 : 2).replace(/0$/, "")}\u00d7`;
    });

    this.muteBtn.addEventListener("click", () => {
      this.audio.muted = !this.audio.muted;
      this.volOn.hidden = this.audio.muted;
      this.volOff.hidden = !this.audio.muted;
    });

    this.audio.addEventListener("play", () => {
      this._syncPlayIcons();
      this.onStateChange(this.currentClip?.id || null, true);
    });

    this.audio.addEventListener("pause", () => {
      this._syncPlayIcons();
      this.onStateChange(this.currentClip?.id || null, false);
    });

    this.audio.addEventListener("ended", () => {
      this._syncPlayIcons();
      this.drawWaveform();
      this.onStateChange(this.currentClip?.id || null, false);
    });

    this.audio.addEventListener("timeupdate", () => {
      this._updateTimeDisplay();
      this.drawWaveform();
    });

    this.audio.addEventListener("loadedmetadata", () => {
      this._updateTimeDisplay();
      this.drawWaveform();
    });

    // Interactive waveform scrubbing (pointer + keyboard).
    const ratioFromEvent = (event) => {
      const rect = this.waveWrap.getBoundingClientRect();
      if (rect.width <= 0) return 0;
      return Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
    };

    this.waveWrap.addEventListener("pointerdown", (event) => {
      this.dragging = true;
      this.waveWrap.setPointerCapture(event.pointerId);
      this.seekToRatio(ratioFromEvent(event));
    });

    this.waveWrap.addEventListener("pointermove", (event) => {
      const ratio = ratioFromEvent(event);
      this.hoverRatio = ratio;
      if (this.dragging) {
        this.seekToRatio(ratio);
      } else {
        this.drawWaveform();
      }
    });

    this.waveWrap.addEventListener("pointerup", () => {
      this.dragging = false;
    });

    this.waveWrap.addEventListener("pointerleave", () => {
      this.hoverRatio = null;
      this.dragging = false;
      this.drawWaveform();
    });

    this.waveWrap.addEventListener("keydown", (event) => {
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        this.seekBy(-5);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        this.seekBy(5);
      } else if (event.key === " ") {
        event.preventDefault();
        this.togglePlay();
      }
    });

    window.addEventListener("resize", () => this.drawWaveform());
  }

  get activeClipId() {
    return this.currentClip ? this.currentClip.id : null;
  }

  get isPlaying() {
    return Boolean(this.currentClip && !this.audio.paused && !this.audio.ended);
  }

  loadClip(clip, { autoplay = true } = {}) {
    const isSameClip = this.currentClip && this.currentClip.id === clip.id;
    this.currentClip = clip;
    this.peaks = Array.isArray(clip.peaks) && clip.peaks.length > 0
      ? clip.peaks
      : new Array(72).fill(0.3);

    this.dock.hidden = false;
    document.body.classList.add("has-player");

    this.titleEl.textContent = clip.title;
    this.subEl.textContent = `${clip.voice_name} \u00b7 ${clip.format.toUpperCase()}`;
    this.downloadLink.href = clip.download_url;
    this.durationEl.textContent = formatDuration(clip.duration_seconds);

    if (!isSameClip) {
      this.audio.src = clip.audio_url;
      this.audio.playbackRate = PLAYBACK_RATES[this.rateIndex];
      this.audio.load();
    }

    if (autoplay) {
      this.audio.play().catch(() => {
        // Autoplay may be blocked before user gesture.
      });
    }

    this._syncPlayIcons();
    this.drawWaveform();
  }

  updateTitle(clipId, newTitle) {
    if (this.currentClip && this.currentClip.id === clipId) {
      this.currentClip = { ...this.currentClip, title: newTitle };
      this.titleEl.textContent = newTitle;
    }
  }

  clearIfActive(clipId) {
    if (!this.currentClip || this.currentClip.id !== clipId) return;
    this.audio.pause();
    this.audio.removeAttribute("src");
    this.audio.load();
    this.currentClip = null;
    this.dock.hidden = true;
    document.body.classList.remove("has-player");
    this.onStateChange(null, false);
  }

  togglePlay() {
    if (!this.currentClip) return;
    if (this.audio.paused || this.audio.ended) {
      this.audio.play().catch(() => {});
    } else {
      this.audio.pause();
    }
  }

  seekBy(deltaSeconds) {
    const duration = this._effectiveDuration();
    if (!duration) return;
    const target = Math.max(0, Math.min(duration, (this.audio.currentTime || 0) + deltaSeconds));
    this.audio.currentTime = target;
    this._updateTimeDisplay();
    this.drawWaveform();
  }

  seekToRatio(ratio) {
    const duration = this._effectiveDuration();
    if (!duration) return;
    this.audio.currentTime = Math.max(0, Math.min(duration, ratio * duration));
    this._updateTimeDisplay();
    this.drawWaveform();
  }

  _effectiveDuration() {
    if (Number.isFinite(this.audio.duration) && this.audio.duration > 0) {
      return this.audio.duration;
    }
    return this.currentClip ? Number(this.currentClip.duration_seconds) || 0 : 0;
  }

  _syncPlayIcons() {
    const playing = !this.audio.paused && !this.audio.ended;
    this.iconPlay.hidden = playing;
    this.iconPause.hidden = !playing;
    this.playBtn.setAttribute("aria-label", playing ? "Pause" : "Play");
  }

  _updateTimeDisplay() {
    const duration = this._effectiveDuration();
    const current = this.audio.currentTime || 0;
    this.currentEl.textContent = formatDuration(current);
    this.durationEl.textContent = formatDuration(duration);
    const pct = duration > 0 ? Math.round((current / duration) * 100) : 0;
    this.waveWrap.setAttribute("aria-valuenow", String(pct));
  }

  drawWaveform() {
    if (this.dock.hidden || !this.ctx) return;

    const dpr = window.devicePixelRatio || 1;
    const width = Math.max(100, Math.floor(this.waveWrap.clientWidth));
    const height = 40;
    if (this.canvas.width !== Math.floor(width * dpr) || this.canvas.height !== Math.floor(height * dpr)) {
      this.canvas.width = Math.floor(width * dpr);
      this.canvas.height = Math.floor(height * dpr);
    }

    const ctx = this.ctx;
    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, width, height);

    const styles = getComputedStyle(document.documentElement);
    const unplayedColor = styles.getPropertyValue("--wave-unplayed").trim() || "#d8cfc2";
    const playedColor = styles.getPropertyValue("--wave-played").trim() || "#b84f2d";
    const hoverColor = styles.getPropertyValue("--wave-hover").trim() || "#d37a5b";

    const duration = this._effectiveDuration();
    const progress = duration > 0 ? Math.max(0, Math.min(1, (this.audio.currentTime || 0) / duration)) : 0;

    const count = this.peaks.length || 64;
    const gap = 2.5;
    const barWidth = Math.max(2, (width - gap * (count - 1)) / count);
    const midY = height / 2;

    for (let i = 0; i < count; i += 1) {
      const peak = Math.max(0.08, Math.min(1, this.peaks[i] ?? 0.25));
      const barHeight = Math.max(4, peak * (height - 6));
      const x = i * (barWidth + gap);
      const y = midY - barHeight / 2;
      const barRatio = (i + 0.5) / count;

      if (barRatio <= progress) {
        ctx.fillStyle = playedColor;
      } else if (this.hoverRatio !== null && barRatio <= this.hoverRatio) {
        ctx.fillStyle = hoverColor;
      } else {
        ctx.fillStyle = unplayedColor;
      }

      const radius = Math.min(barWidth / 2, 2.5);
      ctx.beginPath();
      ctx.roundRect(x, y, barWidth, barHeight, radius);
      ctx.fill();
    }

    ctx.restore();
  }
}
