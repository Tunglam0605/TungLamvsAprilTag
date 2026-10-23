import {api} from "./api.js";
import {PtzMotion} from "./ptz-motion.js";

const DIRECTIONS = [
  [-1, 1, "↖", "ptzUpLeft"], [0, 1, "↑", "ptzUp"], [1, 1, "↗", "ptzUpRight"],
  [-1, 0, "←", "ptzLeft"], [0, 0, "■", "ptzStop"], [1, 0, "→", "ptzRight"],
  [-1, -1, "↙", "ptzDownLeft"], [0, -1, "↓", "ptzDown"], [1, -1, "↘", "ptzDownRight"],
];
const ARROWS = {ArrowUp: [0, 1], ArrowDown: [0, -1], ArrowLeft: [-1, 0], ArrowRight: [1, 0]};

/** Camera-local UI; CameraStreams owns lifecycle and page-level stop events. */
export class PtzControls {
  constructor(frame, cameraId, text, request = api) {
    this.text = text;
    this.request = request;
    this.base = `/api/cameras/${encodeURIComponent(cameraId)}/ptz`;
    this.disposed = false;
    this.capabilities = null;
    this.pointerId = null;
    this.root = document.createElement("div");
    this.root.className = "camera-ptz";
    this.root.addEventListener("dblclick", event => event.stopPropagation());
    this.toggle = document.createElement("button");
    this.toggle.type = "button";
    this.toggle.className = "camera-ptz-toggle";
    this.toggle.setAttribute("aria-expanded", "false");
    this.panel = document.createElement("div");
    this.panel.className = "camera-ptz-panel";
    this.panel.hidden = true;
    this.panel.id = `ptz-${cameraId}-${Math.random().toString(36).slice(2, 8)}`;
    this.toggle.setAttribute("aria-controls", this.panel.id);
    this.status = document.createElement("p");
    this.status.className = "camera-ptz-status";
    this.status.setAttribute("role", "status");
    this.status.setAttribute("aria-live", "polite");
    this.pad = document.createElement("div");
    this.pad.className = "camera-ptz-joystick";
    this.pad.setAttribute("role", "group");
    this.buttons = DIRECTIONS.map(([pan, tilt, _glyph, label]) => {
      const button = document.createElement("button");
      button.type = "button";
      const angle = Math.atan2(pan, tilt) * 180 / Math.PI;
      button.innerHTML = pan || tilt
        ? `<svg viewBox="0 0 24 24" aria-hidden="true"><path transform="rotate(${angle} 12 12)" d="M12 20V4M5 11l7-7 7 7"/></svg>`
        : '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="6" width="12" height="12"/></svg>';
      button.dataset.ptzLabel = label;
      button.disabled = true;
      if (!pan && !tilt) {
        button.className = "camera-ptz-stop";
        button.addEventListener("click", () => this.stop());
      } else {
        button.addEventListener("pointerdown", event => {
          if (event.button !== 0 || this.pointerId !== null) return;
          event.preventDefault();
          event.stopPropagation();
          this.pointerId = event.pointerId;
          button.setPointerCapture(event.pointerId);
          this.begin(button, pan, tilt);
        });
        ["pointerup", "pointercancel", "lostpointercapture"].forEach(name => {
          button.addEventListener(name, event => {
            if (this.pointerId === event.pointerId) this.stop();
          });
        });
        button.addEventListener("keydown", event => {
          const direction = ARROWS[event.key] || ([" ", "Enter"].includes(event.key) ? [pan, tilt] : null);
          if (!direction || event.repeat) return;
          event.preventDefault();
          this.begin(button, ...direction);
        });
        button.addEventListener("keyup", event => {
          if (ARROWS[event.key] || [" ", "Enter"].includes(event.key)) {
            event.preventDefault();
            this.stop();
          }
        });
        button.addEventListener("blur", () => this.stop());
      }
      this.pad.append(button);
      return button;
    });
    this.panel.append(this.pad, this.status);
    this.root.append(this.toggle, this.panel);
    frame.append(this.root);
    this.motion = new PtzMotion(
      (action, vector) => this.request(`${this.base}/${action}`, {
        method: "POST", body: JSON.stringify(vector || {}), keepalive: action === "stop",
      }),
      () => {
        this.clearPressed();
        if (!this.disposed) this.status.textContent = this.text("ptzCommandFailed");
      },
    );
    this.toggle.addEventListener("click", () => this.togglePanel());
    this.root.addEventListener("keydown", event => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        this.close();
        this.toggle.focus();
      }
    });
    this.applyLanguage();
  }

  applyLanguage() {
    this.toggle.textContent = "PTZ";
    this.toggle.setAttribute("aria-label", this.text("ptzControl"));
    this.toggle.title = this.text("ptzControl");
    this.pad.setAttribute("aria-label", this.text("ptzControl"));
    this.buttons.forEach(button => {
      button.setAttribute("aria-label", this.text(button.dataset.ptzLabel));
      button.title = this.text(button.dataset.ptzLabel);
    });
  }

  begin(button, pan, tilt) {
    if (this.disposed || this.panel.hidden || !this.capabilities?.pan_tilt) return;
    button.classList.add("is-pressed");
    this.motion.start({pan: pan * 0.35, tilt: tilt * 0.35, zoom: 0});
  }

  clearPressed() {
    this.pointerId = null;
    this.buttons.forEach(button => button.classList.remove("is-pressed"));
  }

  stop() {
    this.clearPressed();
    return this.motion.stop();
  }

  close() {
    this.stop();
    this.panel.hidden = true;
    this.toggle.setAttribute("aria-expanded", "false");
  }

  async togglePanel() {
    if (!this.panel.hidden) { this.close(); return; }
    this.panel.hidden = false;
    this.toggle.setAttribute("aria-expanded", "true");
    this.buttons.forEach(button => { button.disabled = true; });
    this.status.textContent = this.text("ptzChecking");
    try {
      const capabilities = await this.request(`${this.base}/capabilities`);
      if (this.disposed || this.panel.hidden) return;
      this.capabilities = capabilities;
      this.buttons.forEach(button => { button.disabled = !capabilities.pan_tilt; });
      this.status.textContent = this.text(capabilities.pan_tilt ? "ptzHoldHint" : "ptzUnavailable");
    } catch (_) {
      if (!this.disposed && !this.panel.hidden) this.status.textContent = this.text("ptzUnavailable");
    }
  }

  dispose() {
    this.disposed = true;
    this.close();
    this.root.remove();
  }
}

