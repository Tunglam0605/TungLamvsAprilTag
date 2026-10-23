import {api} from "./api.js";

/** Compact, explicitly labelled diagnostic capture panel. */
export class QualificationPanel {
  constructor({host, getConfig, text}) {
    this.host = host; this.getConfig = getConfig; this.text = text;
    this.host.addEventListener("change", event => { if (event.target.id === "qualificationCamera") this.render(); });
    this.host.addEventListener("submit", event => this.capture(event));
  }

  async refresh() {
    try { this.status = await api("/api/qualification/status"); }
    catch (_) { this.status = {enabled: false}; }
    this.render();
  }

  render() {
    if (!this.status?.enabled) { this.host.hidden = true; return; }
    const config = this.getConfig();
    const currentCamera = this.host.querySelector("#qualificationCamera")?.value || config.cameras?.find(c => c.enabled)?.id || "";
    const cameras = (config.cameras || []).filter(camera => camera.enabled);
    const slots = (config.slots || []).filter(slot => slot.enabled && slot.views?.some(view => view.camera_id === currentCamera));
    this.host.hidden = false;
    this.host.innerHTML = `<div class="section-heading compact"><div><h3>${this.text("qualificationTitle")}</h3><p class="qualification-warning">${this.text("qualificationSafety")}</p></div></div>
      <form id="qualificationForm" class="qualification-form">
        <div class="field"><label for="qualificationCamera">${this.text("qualificationCamera")}</label><select id="qualificationCamera" required>${cameras.map(c => `<option value="${escapeHtml(c.id)}" ${c.id === currentCamera ? "selected" : ""}>${escapeHtml(c.label || c.id)}</option>`).join("")}</select></div>
        <div class="field"><label for="qualificationSlot">${this.text("qualificationSlot")}</label><select id="qualificationSlot" required>${slots.map(s => `<option value="${escapeHtml(s.id)}">${escapeHtml(s.id)} · Tag ${s.tag_id}</option>`).join("")}</select></div>
        <div class="field"><label for="qualificationTruth">${this.text("qualificationTruth")}</label><select id="qualificationTruth" required><option>EMPTY</option><option>OCCUPIED</option><option>UNKNOWN</option></select></div>
        <div class="field"><label for="qualificationScenario">${this.text("qualificationScenario")}</label><input id="qualificationScenario" maxlength="160"></div>
        <div class="field"><label for="qualificationNotes">${this.text("qualificationNotes")}</label><input id="qualificationNotes" maxlength="1000"></div>
        <button class="button primary" type="submit" ${slots.length ? "" : "disabled"}>${this.text("qualificationCapture")}</button>
        <p id="qualificationResult" class="form-notice" role="status" aria-live="polite"></p>
      </form>`;
  }

  async capture(event) {
    event.preventDefault();
    const result = this.host.querySelector("#qualificationResult");
    const form = event.currentTarget; const button = form.querySelector("button");
    button.disabled = true; result.textContent = "";
    try {
      const saved = await api("/api/qualification/capture", {method: "POST", body: JSON.stringify({
        camera_id: form.querySelector("#qualificationCamera").value, slot_id: form.querySelector("#qualificationSlot").value,
        ground_truth: form.querySelector("#qualificationTruth").value, scenario: form.querySelector("#qualificationScenario").value,
        notes: form.querySelector("#qualificationNotes").value,
      })});
      result.textContent = `${this.text("qualificationSaved")}: ${saved.sample_id} · ${saved.image_quality?.status || "UNKNOWN"}`;
      await this.refresh();
    } catch (error) { result.textContent = error.message; }
    finally { button.disabled = false; }
  }
}
function escapeHtml(value) { const node = document.createElement("span"); node.textContent = String(value); return node.innerHTML; }

