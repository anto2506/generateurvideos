const SAMPLE_TEXT =
  "Bienvenue dans ton générateur de vidéos ! Ici, tu écris simplement ton texte, tu choisis une voix, et l'application s'occupe du reste. La voix off est créée automatiquement. Les sous-titres sont découpés en phrases courtes, puis incrustés directement dans l'image. Tu peux ensuite télécharger ta vidéo au format MP4, en vertical pour ton téléphone ou en horizontal pour YouTube. Prêt à essayer ?";

const els = {
  form: document.getElementById("video-form"),
  text: document.getElementById("text"),
  charCount: document.getElementById("char-count"),
  textError: document.getElementById("text-error"),
  formatOptions: document.getElementById("format-options"),
  voice: document.getElementById("voice"),
  themeOptions: document.getElementById("theme-options"),
  submit: document.getElementById("submit-button"),
  submitLabel: document.querySelector("#submit-button .button-label"),
  sampleButton: document.getElementById("sample-button"),
  resultPanel: document.getElementById("result-panel"),
  resultBadge: document.getElementById("result-badge"),
  resultEmpty: document.getElementById("result-empty"),
  resultLoading: document.getElementById("result-loading"),
  resultError: document.getElementById("result-error"),
  resultDone: document.getElementById("result-done"),
  loadingMessage: document.getElementById("loading-message"),
  progressTrack: document.getElementById("progress-track"),
  progressFill: document.getElementById("progress-fill"),
  steps: Array.from(document.querySelectorAll("#steps li")),
  errorMessage: document.getElementById("error-message"),
  retryButton: document.getElementById("retry-button"),
  videoFrame: document.getElementById("video-frame"),
  resultVideo: document.getElementById("result-video"),
  doneDetails: document.getElementById("done-details"),
  downloadVideo: document.getElementById("download-video"),
  downloadSrt: document.getElementById("download-srt"),
};

const state = {
  maxChars: 2000,
  loaded: false,
  busy: false,
  formats: new Map(),
  pollTimer: null,
  jobId: null,
};

const PROGRESS = {
  queued: { step: -1, value: 8, message: "En attente de ton tour…" },
  voice: { step: 0, value: 30, message: "Création de la voix off…" },
  subtitles: { step: 1, value: 56, message: "Préparation des sous-titres…" },
  render: { step: 2, value: 76, message: "Montage de la vidéo…" },
  done: { step: 3, value: 100, message: "Ta vidéo est prête." },
};

const PANELS = {
  empty: els.resultEmpty,
  loading: els.resultLoading,
  error: els.resultError,
  done: els.resultDone,
};

function showPanel(name) {
  Object.entries(PANELS).forEach(([key, panel]) => {
    panel.hidden = key !== name;
  });
}

function countText() {
  const cleaned = els.text.value.replace(/\s+/g, " ").trim();
  return Array.from(cleaned).length;
}

function showTextError(message) {
  els.textError.textContent = message;
  els.textError.hidden = false;
}

function hideTextError() {
  els.textError.textContent = "";
  els.textError.hidden = true;
}

function refreshFormState(options = {}) {
  const length = countText();
  const limitText = state.maxChars.toLocaleString("fr-FR");
  els.charCount.textContent = `${length.toLocaleString("fr-FR")} / ${limitText}`;

  const tooLong = length > state.maxChars;
  const empty = length === 0;
  els.charCount.classList.toggle("is-over", tooLong);

  if (tooLong) {
    showTextError(
      `Ton texte dépasse la limite de ${limitText} caractères. Raccourcis-le un peu.`,
    );
  } else if (options.showEmptyError && empty) {
    showTextError("Écris quelques mots avant de générer la vidéo.");
  } else {
    hideTextError();
  }

  els.submit.disabled = state.busy || !state.loaded || empty || tooLong;
  els.submitLabel.textContent = state.busy ? "Création en cours…" : "Générer la vidéo";
}

function setBusy(value) {
  state.busy = value;
  els.sampleButton.disabled = value;
  refreshFormState();
}

function stopPolling() {
  if (state.pollTimer !== null) {
    window.clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
}

function updateProgress(status, message) {
  const info = PROGRESS[status] || PROGRESS.queued;
  els.progressFill.style.width = `${info.value}%`;
  els.progressTrack.setAttribute("aria-valuenow", String(info.value));
  els.loadingMessage.textContent = message || info.message;

  els.steps.forEach((step) => {
    const index = Number(step.dataset.step);
    step.classList.toggle("done", index < info.step || status === "done");
    step.classList.toggle("active", index === info.step && status !== "done");
  });
}

function extractError(data, status) {
  if (data && typeof data.detail === "string") {
    return data.detail;
  }
  if (data && Array.isArray(data.detail)) {
    return "Certains champs ne sont pas valides. Vérifie ton texte et tes choix.";
  }
  if (status === 429) {
    return "Le serveur est occupé. Réessaie dans quelques minutes.";
  }
  if (status >= 500) {
    return "Le serveur a rencontré un problème. Regarde la console du serveur pour plus de détails.";
  }
  return `Le serveur n'a pas répondu correctement (code ${status}).`;
}

function resetVideo() {
  els.resultVideo.pause();
  els.resultVideo.removeAttribute("src");
  els.resultVideo.load();
  els.videoFrame.classList.remove("format-vertical", "format-horizontal");
}

function showError(message, allowRetry = true) {
  stopPolling();
  state.jobId = null;
  setBusy(false);
  els.resultBadge.hidden = true;
  els.errorMessage.textContent = message;
  els.retryButton.hidden = !allowRetry;
  showPanel("error");
}

function finishJob(job) {
  stopPolling();
  state.jobId = null;
  setBusy(false);

  const format = state.formats.get(job.format);
  els.videoFrame.classList.remove("format-vertical", "format-horizontal");
  els.videoFrame.classList.add(`format-${job.format}`);
  els.resultVideo.src = `${job.video_url}?t=${Date.now()}`;
  els.resultVideo.load();

  const seconds = Math.max(1, Math.round(Number(job.duration) || 0));
  els.doneDetails.textContent = `${format ? format.label : job.format} · ${seconds} s`;

  els.downloadVideo.href = `${job.video_url}?download=1`;
  els.downloadSrt.href = job.srt_url;

  els.resultBadge.textContent = "Prête";
  els.resultBadge.hidden = false;
  showPanel("done");
}

function pollJob(jobId) {
  let failures = 0;

  const tick = async () => {
    if (state.jobId !== jobId) {
      return;
    }

    try {
      const response = await fetch(`/api/jobs/${jobId}`, { cache: "no-store" });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(extractError(data, response.status));
      }

      failures = 0;
      const job = await response.json();
      if (state.jobId !== jobId) {
        return;
      }

      if (job.status === "done") {
        finishJob(job);
        return;
      }

      if (job.status === "error") {
        showError(job.message || "La génération a échoué. Réessaie avec un texte plus court.");
        return;
      }

      updateProgress(job.status, job.message);
      state.pollTimer = window.setTimeout(tick, 900);
    } catch (error) {
      failures += 1;
      if (failures >= 4) {
        const message =
          error instanceof Error && !/fetch|network/i.test(error.message)
            ? error.message
            : "Impossible de joindre le serveur. Vérifie qu'il est toujours lancé, puis réessaie.";
        showError(message);
        return;
      }
      state.pollTimer = window.setTimeout(tick, 1500);
    }
  };

  state.pollTimer = window.setTimeout(tick, 500);
}

function selectedValue(name) {
  const input = els.form.querySelector(`input[name="${name}"]:checked`);
  return input ? input.value : "";
}

async function handleSubmit(event) {
  event.preventDefault();
  if (state.busy || !state.loaded) {
    return;
  }

  refreshFormState({ showEmptyError: true });
  const length = countText();
  if (length === 0 || length > state.maxChars) {
    els.text.focus();
    return;
  }

  stopPolling();
  state.jobId = null;
  resetVideo();
  els.resultBadge.hidden = true;
  setBusy(true);
  showPanel("loading");
  updateProgress("queued", "Envoi du texte au serveur…");

  if (window.matchMedia("(max-width: 900px)").matches) {
    els.resultPanel.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  const payload = {
    text: els.text.value,
    voice: els.voice.value,
    format: selectedValue("format"),
    theme: selectedValue("theme"),
  };

  try {
    const response = await fetch("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(extractError(data, response.status));
    }

    state.jobId = data.id;
    updateProgress(data.status || "queued", data.message);
    pollJob(data.id);
  } catch (error) {
    const message =
      error instanceof TypeError
        ? "Le serveur n'a pas répondu. Vérifie qu'il est lancé, puis réessaie."
        : error instanceof Error
          ? error.message
          : "La génération n'a pas pu démarrer. Réessaie.";
    showError(message);
  }
}

function addFormatOption(format, defaultId) {
  state.formats.set(format.id, format);

  const label = document.createElement("label");
  label.className = "choice-card format-card";

  const input = document.createElement("input");
  input.type = "radio";
  input.name = "format";
  input.value = format.id;
  input.checked = format.id === defaultId;

  const shape = document.createElement("span");
  shape.className = `format-shape shape-${format.id}`;
  shape.setAttribute("aria-hidden", "true");

  const copy = document.createElement("span");
  copy.className = "choice-copy";
  const strong = document.createElement("strong");
  strong.textContent = format.label;
  const small = document.createElement("small");
  small.textContent = format.hint;
  copy.append(strong, small);

  label.append(input, shape, copy);
  els.formatOptions.append(label);
}

function addThemeOption(theme, defaultId) {
  const label = document.createElement("label");
  label.className = "theme-card";

  const input = document.createElement("input");
  input.type = "radio";
  input.name = "theme";
  input.value = theme.id;
  input.checked = theme.id === defaultId;

  const swatch = document.createElement("span");
  swatch.className = "theme-swatch";
  swatch.style.backgroundImage = theme.gradient;

  const check = document.createElement("span");
  check.className = "theme-check";
  check.setAttribute("aria-hidden", "true");
  check.textContent = "✓";
  swatch.append(check);

  const name = document.createElement("span");
  name.className = "theme-name";
  name.textContent = theme.label;

  label.append(input, swatch, name);
  els.themeOptions.append(label);
}

async function loadOptions() {
  try {
    const response = await fetch("/api/options", { cache: "no-store" });
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }
    const data = await response.json();

    state.maxChars = Number(data.max_text_chars) || 2000;

    els.voice.replaceChildren();
    data.voices.forEach((voice) => {
      els.voice.append(new Option(voice.label, voice.id));
    });
    els.voice.value = data.defaults.voice;

    els.formatOptions.replaceChildren();
    data.formats.forEach((format) => addFormatOption(format, data.defaults.format));

    els.themeOptions.replaceChildren();
    data.themes.forEach((theme) => addThemeOption(theme, data.defaults.theme));

    state.loaded = true;
    refreshFormState();
  } catch (error) {
    state.loaded = false;
    showError(
      "Les options n'ont pas pu être chargées. Vérifie que le serveur est lancé, puis recharge la page.",
      false,
    );
  }
}

els.text.addEventListener("input", () => refreshFormState());
els.form.addEventListener("submit", handleSubmit);

els.sampleButton.addEventListener("click", () => {
  if (state.busy) {
    return;
  }
  els.text.value = SAMPLE_TEXT;
  refreshFormState();
  els.text.focus();
  els.text.setSelectionRange(els.text.value.length, els.text.value.length);
});

els.retryButton.addEventListener("click", () => {
  if (!state.loaded || state.busy) {
    return;
  }
  els.form.requestSubmit();
});

refreshFormState();
loadOptions();
