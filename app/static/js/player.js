/**
 * Custom editorial audio player with interactive canvas waveform scrubber
 * and progressive "listen while generating" chunk playback.
 */

import { formatDuration } from "./utils.js";

const PLAYBACK_RATES = [0.75, 1.0, 1.25, 1.5, 2.0];

export class AudioPlayerController {
  constructor({ onStateChange } = {}) {
    this.onStateChange = onStateChange || (() => {});
    this.currentClip = null;
    this.liveJob = null;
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
    this.downloadLabel = this.downloadLink.querySelector("span");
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
      if (this.liveJob) {
        this.liveJob.userPaused = false;
        this.liveJob.waitingForChunk = false;
      }
      this._syncPlayIcons();
      this.onStateChange(this.currentClip?.id || null, true);
    });

    this.audio.addEventListener("pause", () => {
      this._syncPlayIcons();
      this.onStateChange(this.currentClip?.id || null, false);
    });

    this.audio.addEventListener("ended", () => {
      if (this.liveJob) {
        this._handleLiveChunkEnded();
        return;
      }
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
    return Boolean((this.currentClip || this.liveJob) && !this.audio.paused && !this.audio.ended);
  }

  isStreamingJob(jobId) {
    return Boolean(this.liveJob && this.liveJob.jobId === jobId);
  }

  // ---- Progressive "Listen While Generating" Mode ----

  startLiveStream(job) {
    this.currentClip = null;
    this.onStateChange(null, false);

    this.liveJob = {
      jobId: job.id,
      title: job.title || "Generating reading",
      voiceName: job.voice_name || job.voice_id,
      format: job.format || "mp3",
      totalChunks: Math.max(1, Number(job.total_chunks) || 1),
      readyChunks: Math.max(0, Number(job.ready_chunks) || 0),
      chunkDurations: Array.isArray(job.chunk_durations) ? [...job.chunk_durations] : [],
      currentIndex: 0,
      waitingForChunk: false,
      userPaused: false,
      prefetchAudio: new Audio(),
      prefetchedIndex: -1,
    };

    // Soft rhythmic bars for the live timeline until final peaks arrive.
    this.peaks = Array.from({ length: 84 }, (_, i) => {
      const wave = 0.45 + 0.32 * Math.sin(i * 0.55) + 0.16 * Math.cos(i * 1.15);
      return Math.max(0.18, Math.min(0.95, wave));
    });

    this.dock.hidden = false;
    document.body.classList.add("has-player");
    this.titleEl.textContent = this.liveJob.title;
    this._setDownloadState(false, "#");
    this._updateLiveSubtitle();

    if (this.liveJob.readyChunks > 0) {
      this._loadLiveChunk(0, { offsetSeconds: 0, autoplay: true });
    }
  }

  updateLiveStream(job) {
    if (!this.liveJob || this.liveJob.jobId !== job.id) return;

    this.liveJob.totalChunks = Math.max(1, Number(job.total_chunks) || this.liveJob.totalChunks);
    this.liveJob.readyChunks = Math.max(
      this.liveJob.readyChunks,
      Number(job.ready_chunks) || 0,
    );
    if (Array.isArray(job.chunk_durations)) {
      this.liveJob.chunkDurations = [...job.chunk_durations];
    }

    this._updateLiveSubtitle();
    this._prefetchNextChunk();

    // If playback caught up to the generator and a new chunk just landed, resume seamlessly.
    if (
      this.liveJob.waitingForChunk &&
      !this.liveJob.userPaused &&
      this.liveJob.readyChunks > this.liveJob.currentIndex + 1
    ) {
      this.liveJob.waitingForChunk = false;
      this._loadLiveChunk(this.liveJob.currentIndex + 1, {
        offsetSeconds: 0,
        autoplay: true,
      });
    } else {
      this._updateTimeDisplay();
      this.drawWaveform();
    }
  }

  finishLiveStream(clip) {
    if (!this.liveJob || !clip) return;

    const resumeTime = this._liveCurrentTime();
    const shouldResume =
      !this.liveJob.userPaused && (!this.audio.paused || this.liveJob.waitingForChunk);

    this.liveJob = null;
    this.currentClip = clip;
    this.peaks = Array.isArray(clip.peaks) && clip.peaks.length > 0
      ? clip.peaks
      : new Array(72).fill(0.3);

    this.titleEl.textContent = clip.title;
    this.subEl.classList.remove("is-live");
    this.subEl.textContent = `${clip.voice_name} \u00b7 ${clip.format.toUpperCase()}`;
    this._setDownloadState(true, clip.download_url);

    this.audio.src = clip.audio_url;
    this.audio.playbackRate = PLAYBACK_RATES[this.rateIndex];

    const onReady = () => {
      const dur = this._effectiveDuration();
      if (resumeTime > 0.15 && dur > 0.5) {
        this.audio.currentTime = Math.min(resumeTime, Math.max(0, dur - 0.15));
      }
      this._updateTimeDisplay();
      this.drawWaveform();
      if (shouldResume) {
        this.audio.play().catch(() => {});
      }
    };

    this.audio.addEventListener("loadedmetadata", onReady, { once: true });
    this.audio.load();
    this._syncPlayIcons();
    this.drawWaveform();
  }

  stopLiveStream(jobId) {
    if (!this.liveJob || (jobId && this.liveJob.jobId !== jobId)) return;
    this.audio.pause();
    this.audio.removeAttribute("src");
    this.audio.load();
    this.liveJob = null;
    this.subEl.classList.remove("is-live");
    this.dock.hidden = true;
    document.body.classList.remove("has-player");
    this.onStateChange(null, false);
  }

  _liveChunkUrl(index) {
    return `/api/jobs/${encodeURIComponent(this.liveJob.jobId)}/chunks/${index}`;
  }

  _loadLiveChunk(index, { offsetSeconds = 0, autoplay = true } = {}) {
    if (!this.liveJob) return;
    this.liveJob.currentIndex = index;
    this.liveJob.waitingForChunk = false;
    this._updateLiveSubtitle();

    this.audio.src = this._liveChunkUrl(index);
    this.audio.playbackRate = PLAYBACK_RATES[this.rateIndex];

    if (offsetSeconds > 0.05) {
      this.audio.addEventListener(
        "loadedmetadata",
        () => {
          const dur = Number.isFinite(this.audio.duration) ? this.audio.duration : 0;
          this.audio.currentTime = Math.min(offsetSeconds, Math.max(0, dur - 0.05));
          this._updateTimeDisplay();
          this.drawWaveform();
        },
        { once: true },
      );
    }

    this.audio.load();
    this._prefetchNextChunk();

    if (autoplay && !this.liveJob.userPaused) {
      this.audio.play().catch(() => {});
    }
    this._syncPlayIcons();
    this._updateTimeDisplay();
    this.drawWaveform();
  }

  _prefetchNextChunk() {
    if (!this.liveJob) return;
    const nextIdx = this.liveJob.currentIndex + 1;
    if (
      nextIdx < this.liveJob.readyChunks &&
      this.liveJob.prefetchedIndex !== nextIdx
    ) {
      this.liveJob.prefetchedIndex = nextIdx;
      this.liveJob.prefetchAudio.preload = "auto";
      this.liveJob.prefetchAudio.src = this._liveChunkUrl(nextIdx);
      this.liveJob.prefetchAudio.load();
    }
  }

  _handleLiveChunkEnded() {
    if (!this.liveJob) return;
    const nextIdx = this.liveJob.currentIndex + 1;
    if (nextIdx < this.liveJob.readyChunks) {
      this._loadLiveChunk(nextIdx, { offsetSeconds: 0, autoplay: !this.liveJob.userPaused });
      return;
    }

    if (nextIdx < this.liveJob.totalChunks) {
      this.liveJob.waitingForChunk = true;
      this._updateLiveSubtitle();
      this._syncPlayIcons();
      this.drawWaveform();
      return;
    }

    // All chunks have finished playing while final file encoding completes.
    this.liveJob.waitingForChunk = false;
    this._syncPlayIcons();
    this.drawWaveform();
  }

  _liveLoadedDuration() {
    if (!this.liveJob) return 0;
    return this.liveJob.chunkDurations.reduce((sum, d) => sum + (Number(d) || 0), 0);
  }

  _liveEstimatedTotalDuration() {
    if (!this.liveJob) return 0;
    const loaded = this._liveLoadedDuration();
    const ready = this.liveJob.readyChunks;
    if (ready <= 0) return 0;
    return (loaded / ready) * this.liveJob.totalChunks;
  }

  _liveCurrentTime() {
    if (!this.liveJob) return 0;
    let offset = 0;
    for (let i = 0; i < this.liveJob.currentIndex; i += 1) {
      offset += Number(this.liveJob.chunkDurations[i]) || 0;
    }
    return offset + (this.audio.currentTime || 0);
  }

  _seekLiveToTime(targetSeconds) {
    if (!this.liveJob || this.liveJob.readyChunks <= 0) return;
    const maxPlayable = Math.max(0, this._liveLoadedDuration() - 0.05);
    const clamped = Math.max(0, Math.min(maxPlayable, targetSeconds));

    let acc = 0;
    let targetIdx = 0;
    let localOffset = 0;
    for (let i = 0; i < this.liveJob.readyChunks; i += 1) {
      const dur = Number(this.liveJob.chunkDurations[i]) || 0;
      if (clamped < acc + dur || i === this.liveJob.readyChunks - 1) {
        targetIdx = i;
        localOffset = Math.max(0, clamped - acc);
        break;
      }
      acc += dur;
    }

    if (targetIdx === this.liveJob.currentIndex) {
      this.audio.currentTime = localOffset;
      this._updateTimeDisplay();
      this.drawWaveform();
    } else {
      const shouldPlay = !this.liveJob.userPaused && (!this.audio.paused || this.liveJob.waitingForChunk);
      this._loadLiveChunk(targetIdx, { offsetSeconds: localOffset, autoplay: shouldPlay });
    }
  }

  _updateLiveSubtitle() {
    if (!this.liveJob) return;
    this.subEl.classList.add("is-live");
    if (this.liveJob.waitingForChunk) {
      this.subEl.textContent = `Live \u00b7 Buffering part ${this.liveJob.currentIndex + 2} of ${this.liveJob.totalChunks}...`;
    } else {
      this.subEl.textContent = `Live \u00b7 ${this.liveJob.voiceName} \u00b7 ${this.liveJob.readyChunks}/${this.liveJob.totalChunks} parts ready`;
    }
  }

  _setDownloadState(enabled, href) {
    if (enabled) {
      this.downloadLink.href = href;
      this.downloadLink.classList.remove("is-disabled");
      this.downloadLink.removeAttribute("aria-disabled");
      if (this.downloadLabel) this.downloadLabel.textContent = "Download";
    } else {
      this.downloadLink.href = "#";
      this.downloadLink.classList.add("is-disabled");
      this.downloadLink.setAttribute("aria-disabled", "true");
      if (this.downloadLabel) this.downloadLabel.textContent = "Finalizing...";
    }
  }

  // ---- Standard Saved Library Clip Mode ----

  loadClip(clip, { autoplay = true } = {}) {
    if (this.liveJob) {
      this.liveJob = null;
      this.subEl.classList.remove("is-live");
    }

    const isSameClip = this.currentClip && this.currentClip.id === clip.id;
    this.currentClip = clip;
    this.peaks = Array.isArray(clip.peaks) && clip.peaks.length > 0
      ? clip.peaks
      : new Array(72).fill(0.3);

    this.dock.hidden = false;
    document.body.classList.add("has-player");

    this.titleEl.textContent = clip.title;
    this.subEl.textContent = `${clip.voice_name} \u00b7 ${clip.format.toUpperCase()}`;
    this._setDownloadState(true, clip.download_url);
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
    if (!this.currentClip && !this.liveJob) return;
    if (this.audio.paused || this.audio.ended) {
      if (this.liveJob) {
        this.liveJob.userPaused = false;
      }
      this.audio.play().catch(() => {});
    } else {
      if (this.liveJob) {
        this.liveJob.userPaused = true;
      }
      this.audio.pause();
    }
  }

  seekBy(deltaSeconds) {
    if (this.liveJob) {
      this._seekLiveToTime(this._liveCurrentTime() + deltaSeconds);
      return;
    }
    const duration = this._effectiveDuration();
    if (!duration) return;
    const target = Math.max(0, Math.min(duration, (this.audio.currentTime || 0) + deltaSeconds));
    this.audio.currentTime = target;
    this._updateTimeDisplay();
    this.drawWaveform();
  }

  seekToRatio(ratio) {
    if (this.liveJob) {
      const estTotal = this._liveEstimatedTotalDuration();
      if (!estTotal) return;
      this._seekLiveToTime(ratio * estTotal);
      return;
    }
    const duration = this._effectiveDuration();
    if (!duration) return;
    this.audio.currentTime = Math.max(0, Math.min(duration, ratio * duration));
    this._updateTimeDisplay();
    this.drawWaveform();
  }

  _effectiveDuration() {
    if (this.liveJob) {
      return this._liveEstimatedTotalDuration();
    }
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
    if (this.liveJob) {
      const current = this._liveCurrentTime();
      const loaded = this._liveLoadedDuration();
      const estTotal = this._liveEstimatedTotalDuration();
      this.currentEl.textContent = formatDuration(current);
      this.durationEl.textContent =
        this.liveJob.readyChunks < this.liveJob.totalChunks
          ? `${formatDuration(loaded)} / ~${formatDuration(estTotal)}`
          : formatDuration(loaded);
      const pct = estTotal > 0 ? Math.round((current / estTotal) * 100) : 0;
      this.waveWrap.setAttribute("aria-valuenow", String(pct));
      return;
    }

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

    let progress = 0;
    let bufferedRatio = 1;
    if (this.liveJob) {
      const estTotal = this._liveEstimatedTotalDuration();
      progress = estTotal > 0 ? Math.max(0, Math.min(1, this._liveCurrentTime() / estTotal)) : 0;
      bufferedRatio = Math.max(0, Math.min(1, this.liveJob.readyChunks / this.liveJob.totalChunks));
    } else {
      const duration = this._effectiveDuration();
      progress = duration > 0 ? Math.max(0, Math.min(1, (this.audio.currentTime || 0) / duration)) : 0;
    }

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

      ctx.globalAlpha = barRatio > bufferedRatio ? 0.3 : 1.0;

      if (barRatio <= progress) {
        ctx.fillStyle = playedColor;
      } else if (this.hoverRatio !== null && barRatio <= this.hoverRatio && barRatio <= bufferedRatio) {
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
