const typeSelect = document.querySelector("[data-project-type]");
const keychain = document.querySelector("[data-keychain]");
const standee = document.querySelector("[data-standee]");
const keychainDimensionNote = document.querySelector("[data-keychain-dimensions]");
const promptFields = document.querySelectorAll("textarea[name='prompt']");

function updateProductFields() {
  if (!typeSelect) return;
  const isStandee = typeSelect.value === "standee";
  if (keychain) keychain.hidden = isStandee;
  if (standee) standee.hidden = !isStandee;
  if (keychainDimensionNote) keychainDimensionNote.hidden = isStandee;
}
if (typeSelect) {
  typeSelect.addEventListener("change", updateProductFields);
  updateProductFields();
}

let keychainDimensionRequest = 0;
async function updateKeychainDimensions() {
  if (!keychainDimensionNote) return;
  const value = (name) => Number(document.querySelector(`[name="${name}"]`)?.value);
  const width = value("width_mm");
  const height = value("height_mm");
  const diameter = value("hole_diameter_mm");
  const web = value("safe_web_mm");
  if (![width, height, diameter, web].every(Number.isFinite) || width <= 0 || height <= 0 || diameter <= 0 || web < 0) {
    keychainDimensionNote.textContent = "Artwork dimensions are exact. The finished keychain adds a rounded punch tab above the artwork.";
    return;
  }
  if (!keychainDimensionNote.dataset.dimensionsUrl) return;
  const requestId = ++keychainDimensionRequest;
  const url = new URL(keychainDimensionNote.dataset.dimensionsUrl || "", window.location.href);
  url.search = new URLSearchParams({
    width_mm: width,
    height_mm: height,
    hole_diameter_mm: diameter,
    safe_web_mm: web,
  });
  try {
    const response = await fetch(url);
    if (!response.ok) throw new Error("The finished dimensions are outside the printable area.");
    const dimensions = await response.json();
    if (requestId !== keychainDimensionRequest) return;
    keychainDimensionNote.textContent =
      `Artwork dimensions are exact. Finished size: ${Number(dimensions.finished_width_mm).toFixed(1)} × ${Number(dimensions.finished_height_mm).toFixed(1)} mm (tab extension ${Number(dimensions.tab_extension_mm).toFixed(1)} mm).`;
  } catch (error) {
    if (requestId !== keychainDimensionRequest) return;
    keychainDimensionNote.textContent = error.message || "Finished dimensions are unavailable.";
  }
}

document.querySelectorAll("[name='width_mm'], [name='height_mm'], [name='hole_diameter_mm'], [name='safe_web_mm']")
  .forEach((field) => field.addEventListener("input", () => updateKeychainDimensions()));
updateKeychainDimensions();

function setupStandeeAspectRatio() {
  const form = document.querySelector("[data-standee-geometry]");
  if (!form) return;
  const ratio = Number(form.dataset.aspectRatio);
  const width = form.querySelector("[data-aspect-width]");
  const height = form.querySelector("[data-aspect-height]");
  const lock = form.querySelector("[data-aspect-lock]");
  const driver = form.querySelector("[data-aspect-ratio-driver]");
  if (!Number.isFinite(ratio) || ratio <= 0 || !width || !height || !lock || !driver) {
    throw new Error("Standee aspect-ratio controls are incomplete.");
  }

  const rounded = (value) => String(Math.round(value * 10) / 10);
  const updateFromWidth = () => {
    const value = Number(width.value);
    if (!lock.checked || !Number.isFinite(value) || value <= 0) return;
    driver.value = "width";
    height.value = rounded(value / ratio);
  };
  const updateFromHeight = () => {
    const value = Number(height.value);
    if (!lock.checked || !Number.isFinite(value) || value <= 0) return;
    driver.value = "height";
    width.value = rounded(value * ratio);
  };

  width.addEventListener("input", updateFromWidth);
  height.addEventListener("input", updateFromHeight);
  lock.addEventListener("change", () => {
    if (lock.checked) updateFromHeight();
    else driver.value = "";
  });
}
setupStandeeAspectRatio();

document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});
document.querySelectorAll("[data-token]").forEach((button) => {
  button.addEventListener("click", () => {
    promptFields.forEach((field) => {
      const start = field.selectionStart ?? field.value.length;
      field.value = `${field.value.slice(0, start)}[${button.dataset.token}]${field.value.slice(field.selectionEnd ?? start)}`;
      field.focus();
    });
  });
});

function setupGenerationProgress() {
  const generationForm = document.querySelector("[data-generation-form]");
  const progressPanel = document.querySelector("#generation-progress");
  const progressBar = document.querySelector("#generation-bar");
  const progressPercent = document.querySelector("#generation-percent");
  const progressMessage = document.querySelector("#generation-message");
  const progressEvents = document.querySelector("#generation-events");
  const progressError = document.querySelector("#generation-error");
  const transientArtwork = document.querySelector("#transient-artwork");
  const transientArtworkImage = document.querySelector("#transient-artwork-image");

  function setGenerationButtonsDisabled(disabled) {
    if (!generationForm) return;
    generationForm.querySelectorAll("input, select, textarea, button").forEach((control) => {
      control.disabled = disabled;
    });
  }

  function renderEvents(events) {
    if (!progressEvents) return;
    progressEvents.replaceChildren();
    (events || []).forEach((event) => {
      const item = document.createElement("li");
      const stage = document.createElement("strong");
      stage.textContent = event.stage;
      item.append(stage, ` — ${event.message}`);
      progressEvents.append(item);
    });
  }

  function renderGenerationStatus(status) {
    if (!progressPanel) return;
    progressPanel.hidden = false;
    progressPanel.dataset.active = status.active ? "true" : "false";
    progressBar.value = status.percent;
    progressPercent.textContent = `${status.percent}%`;
    progressMessage.textContent = status.message;
    renderEvents(status.events);
    if (transientArtwork) transientArtwork.hidden = !status.preview_available;
    if (status.preview_available && transientArtwork && transientArtworkImage) {
      transientArtworkImage.src = `${status.preview_url}?job_id=${encodeURIComponent(status.job_id)}&t=${Date.now()}`;
    }
    setGenerationButtonsDisabled(status.active);
    if (status.state === "failed" || status.state === "cancelled") {
      progressError.textContent = status.message;
      progressError.hidden = false;
      setGenerationButtonsDisabled(false);
    }
  }

  async function pollGenerationStatus() {
    if (!generationForm) return;
    const response = await fetch(generationForm.dataset.statusUrl, {
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error("The generation status could not be read.");
    const status = await response.json();
    renderGenerationStatus(status);
    if (status.state === "complete") {
      window.location.assign(status.reload_url || generationForm.dataset.projectUrl);
      return;
    }
    if (status.active) {
      window.setTimeout(() => pollGenerationStatus().catch(showGenerationError), 1000);
    }
  }

  function showGenerationError(error) {
    if (!progressPanel) return;
    progressPanel.hidden = false;
    progressError.textContent = error.message || "Generation status is unavailable.";
    progressError.hidden = false;
    setGenerationButtonsDisabled(false);
  }

  if (generationForm) {
    generationForm.addEventListener("submit", async (event) => {
      if (event.submitter && event.submitter.hasAttribute("formaction")) return;
      event.preventDefault();
      const formData = new FormData(generationForm);
      setGenerationButtonsDisabled(true);
      if (progressPanel) {
        progressPanel.hidden = false;
        progressError.hidden = true;
        progressMessage.textContent = "Starting generation…";
      }
      try {
        const response = await fetch(generationForm.action, {
          method: "POST",
          body: formData,
        });
        if (!response.ok) {
          throw new Error("The generation request was not accepted.");
        }
        await pollGenerationStatus();
      } catch (error) {
        showGenerationError(error);
      }
    });

    if (progressPanel.dataset.active === "true") {
      pollGenerationStatus().catch(showGenerationError);
    }
  }
}
setupGenerationProgress();
