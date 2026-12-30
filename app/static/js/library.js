/**
 * Library panel rendering, search/filter, detail/rename modal, and delete modal.
 */

import { api } from "./api.js";
import {
  debounce,
  formatBytes,
  formatDuration,
  formatRelativeDate,
  showToast,
} from "./utils.js";

export class LibraryController {
  constructor({ onPlayClip, onLoadIntoEditor, onClipMutated }) {
    this.onPlayClip = onPlayClip;
    this.onLoadIntoEditor = onLoadIntoEditor;
    this.onClipMutated = onClipMutated;

    this.items = [];
    this.activeClipId = null;
    this.activeIsPlaying = false;
    this.modalClip = null;
    this.pendingDeleteClip = null;

    this.listEl = document.getElementById("library-list");
    this.countEl = document.getElementById("library-count");
    this.searchEl = document.getElementById("library-search");
    this.voiceFilterEl = document.getElementById("library-voice-filter");

    // Detail & rename modal
    this.clipModal = document.getElementById("clip-modal");
    this.modalCloseBtn = document.getElementById("modal-close-btn");
    this.renameForm = document.getElementById("rename-form");
    this.modalTitleInput = document.getElementById("modal-title-input");
    this.modalMeta = document.getElementById("modal-meta");
    this.modalText = document.getElementById("modal-text");
    this.modalLoadBtn = document.getElementById("modal-load-editor-btn");
    this.modalDownloadBtn = document.getElementById("modal-download-btn");

    // Delete modal
    this.deleteModal = document.getElementById("delete-modal");
    this.deleteCloseBtn = document.getElementById("delete-close-btn");
    this.deleteCancelBtn = document.getElementById("delete-cancel-btn");
    this.deleteConfirmBtn = document.getElementById("delete-confirm-btn");
    this.deleteMessage = document.getElementById("delete-message");

    this._bindEvents();
  }

  _bindEvents() {
    const debouncedRefresh = debounce(() => this.refresh(), 220);
    this.searchEl.addEventListener("input", debouncedRefresh);
    this.voiceFilterEl.addEventListener("change", () => this.refresh());

    // Close dialogs on button or backdrop click.
    this.modalCloseBtn.addEventListener("click", () => this.clipModal.close());
    this.clipModal.addEventListener("click", (event) => {
      if (event.target === this.clipModal) this.clipModal.close();
    });

    this.deleteCloseBtn.addEventListener("click", () => this.deleteModal.close());
    this.deleteCancelBtn.addEventListener("click", () => this.deleteModal.close());
    this.deleteModal.addEventListener("click", (event) => {
      if (event.target === this.deleteModal) this.deleteModal.close();
    });

    this.renameForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!this.modalClip) return;
      const newTitle = this.modalTitleInput.value.trim();
      if (!newTitle) return;
      try {
        const updated = await api.renameClip(this.modalClip.id, newTitle);
        this.modalClip = updated;
        showToast("Clip title updated.", "success");
        await this.refresh();
        this.onClipMutated({ type: "rename", clip: updated });
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    this.modalLoadBtn.addEventListener("click", () => {
      if (!this.modalClip) return;
      this.onLoadIntoEditor(this.modalClip);
      this.clipModal.close();
    });

    this.deleteConfirmBtn.addEventListener("click", async () => {
      if (!this.pendingDeleteClip) return;
      const target = this.pendingDeleteClip;
      this.deleteConfirmBtn.disabled = true;
      try {
        await api.deleteClip(target.id);
        this.deleteModal.close();
        this.pendingDeleteClip = null;
        showToast("Clip deleted.", "success");
        await this.refresh();
        this.onClipMutated({ type: "delete", clipId: target.id });
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        this.deleteConfirmBtn.disabled = false;
      }
    });
  }

  populateVoiceFilter(voices) {
    this.voiceFilterEl.replaceChildren();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "All voices";
    this.voiceFilterEl.appendChild(allOpt);

    for (const voice of voices) {
      const opt = document.createElement("option");
      opt.value = voice.id;
      opt.textContent = `${voice.name} (${voice.accent})`;
      this.voiceFilterEl.appendChild(opt);
    }
  }

  setPlaybackState(clipId, isPlaying) {
    this.activeClipId = clipId;
    this.activeIsPlaying = isPlaying;
    this.render();
  }

  async refresh() {
    try {
      const response = await api.listHistory({
        q: this.searchEl.value.trim(),
        voiceId: this.voiceFilterEl.value,
      });
      this.items = response.items || [];
      this.countEl.textContent = String(response.total ?? this.items.length);
      this.render();
    } catch (err) {
      showToast(`Could not load library: ${err.message}`, "error");
    }
  }

  async openClipModal(clipId) {
    try {
      const detail = await api.getClip(clipId);
      this.modalClip = detail;
      this.modalTitleInput.value = detail.title;
      this.modalMeta.textContent = [
        `${detail.voice_name} (${detail.speed}\u00d7)`,
        formatDuration(detail.duration_seconds),
        `${detail.word_count.toLocaleString()} words`,
        `${detail.format.toUpperCase()} \u00b7 ${formatBytes(detail.file_size_bytes)}`,
        formatRelativeDate(detail.created_at),
      ].join(" \u00b7 ");
      this.modalText.textContent = detail.text;
      this.modalDownloadBtn.href = detail.download_url;
      this.clipModal.showModal();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  openDeleteModal(clip) {
    this.pendingDeleteClip = clip;
    this.deleteMessage.textContent = `This will permanently remove "${clip.title}" and its audio file from your homelab server.`;
    this.deleteModal.showModal();
  }

  render() {
    this.listEl.replaceChildren();

    if (this.items.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      const h = document.createElement("p");
      h.className = "empty-state-title";
      h.textContent = this.searchEl.value.trim() || this.voiceFilterEl.value
        ? "No matching clips"
        : "Your library is empty";
      const p = document.createElement("p");
      p.textContent = this.searchEl.value.trim() || this.voiceFilterEl.value
        ? "Try clearing your search or voice filter."
        : "Generated readings appear here so anyone at home can replay or download them.";
      empty.append(h, p);
      this.listEl.appendChild(empty);
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const clip of this.items) {
      const isActive = this.activeClipId === clip.id;
      const card = document.createElement("article");
      card.className = `clip-card${isActive ? " is-playing" : ""}`;

      const head = document.createElement("div");
      head.className = "clip-card-head";
      const title = document.createElement("h3");
      title.className = "clip-title";
      title.textContent = clip.title;
      head.appendChild(title);

      const badges = document.createElement("div");
      badges.className = "clip-badges";
      const voiceTag = document.createElement("span");
      voiceTag.className = "pill-tag";
      voiceTag.textContent = clip.voice_name;

      const meta = document.createElement("span");
      meta.className = "tabular-num";
      meta.textContent = `${formatDuration(clip.duration_seconds)} \u00b7 ${clip.format.toUpperCase()} \u00b7 ${formatRelativeDate(clip.created_at)}`;
      badges.append(voiceTag, meta);

      const excerpt = document.createElement("p");
      excerpt.className = "clip-excerpt";
      excerpt.textContent = clip.excerpt;

      const actions = document.createElement("div");
      actions.className = "clip-actions";

      const left = document.createElement("div");
      left.className = "clip-actions-left";

      const playBtn = document.createElement("button");
      playBtn.type = "button";
      playBtn.className = "clip-play-btn";
      playBtn.textContent = isActive && this.activeIsPlaying ? "Pause" : "Play";
      playBtn.addEventListener("click", () => this.onPlayClip(clip));

      const viewBtn = document.createElement("button");
      viewBtn.type = "button";
      viewBtn.className = "mini-btn";
      viewBtn.textContent = "Text";
      viewBtn.addEventListener("click", () => this.openClipModal(clip.id));

      left.append(playBtn, viewBtn);

      const right = document.createElement("div");
      right.className = "clip-actions-right";

      const dl = document.createElement("a");
      dl.className = "mini-btn";
      dl.href = clip.download_url;
      dl.setAttribute("download", "");
      dl.textContent = "Save";

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "mini-btn is-danger";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", () => this.openDeleteModal(clip));

      right.append(dl, delBtn);
      actions.append(left, right);

      card.append(head, badges, excerpt, actions);
      fragment.appendChild(card);
    }

    this.listEl.appendChild(fragment);
  }
}
