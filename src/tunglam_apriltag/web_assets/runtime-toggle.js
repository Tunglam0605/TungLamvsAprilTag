/** Warehouse recognition-engine controls, independent of WebUI connectivity.
 * Identity comes from the SPA's authenticated capability snapshot. */
const ENGINE_POLL_INTERVAL_MS = 15_000;

export class WarehouseEngineControl {
  constructor({
    root,
    stateChip,
    switchButton,
    request,
    text,
    confirmAction,
    now = () => Date.now(),
  }) {
    this.root = root;
    this.stateChip = stateChip;
    this.switchButton = switchButton;
    this.request = request;
    this.text = text;
    this.confirmAction = confirmAction;
    this.now = now;
    this.state = null;
    this.canControl = false;
    this.busy = false;
    this.inFlight = null;
    this.lastRefreshAt = 0;
    this.changeFailed = false;

    switchButton.addEventListener("click", () => {
      void this.toggle();
    });
    this.render();
  }

  setCanControl(allowed) {
    this.canControl = Boolean(allowed);
    this.render();
  }

  applyLanguage() {
    this.render();
  }

  render() {
    // Unknown engine state is not "engine stopped"; the WebUI may be online.
    this.root.hidden = false;
    this.stateChip.className = `connection-pill ${this.state === "RUNNING"
      ? "online"
      : this.state === "STOPPED" ? "offline" : "connecting"}`;
    this.stateChip.textContent = this.changeFailed
      ? this.text("engineChangeFailed")
      : this.text({
        RUNNING: "engineStateRunning",
        STOPPED: "engineStateStopped",
      }[this.state] || "engineStateUnknown");
    this.switchButton.hidden = !this.canControl || this.state === null;
    this.switchButton.disabled = this.busy;
    this.switchButton.textContent = this.text(
      this.state === "RUNNING" ? "engineStop" : "engineStart",
    );
  }

  async refresh() {
    if (this.inFlight) return this.inFlight;
    this.lastRefreshAt = this.now();
    const task = (async () => {
      try {
        const status = await this.request("/api/engine");
        this.state = ["RUNNING", "STOPPED"].includes(status?.state) ? status.state : null;
        this.changeFailed = false;
      } catch {
        this.state = null;
      } finally {
        this.render();
      }
    })();
    this.inFlight = task;
    try {
      await task;
    } finally {
      if (this.inFlight === task) this.inFlight = null;
    }
  }

  pollIfDue(now = this.now(), visible = true) {
    if (!visible || this.busy || this.inFlight) return;
    if (now - this.lastRefreshAt < ENGINE_POLL_INTERVAL_MS) return;
    return this.refresh();
  }

  async toggle() {
    if (!this.canControl || this.state === null || this.busy) return;
    this.busy = true;
    this.render();
    try {
      const enable = this.state !== "RUNNING";
      if (!enable) {
        const confirmed = await this.confirmAction({
          title: this.text("engineStopTitle"),
          message: this.text("engineStopWarning"),
          confirmLabel: this.text("engineStop"),
          tone: "danger",
        });
        if (!confirmed) return;
      }
      // Avoid applying a pre-toggle GET response after the POST.
      if (this.inFlight) await this.inFlight;
      await this.request("/api/engine", {
        method: "POST",
        body: JSON.stringify({enabled: enable}),
      });
      await this.refresh();
    } catch {
      this.changeFailed = true;
      this.state = null;
    } finally {
      this.busy = false;
      this.render();
    }
  }
}
