export class OutputIntegration {
  constructor({request, text, toast}) {
    this.request = request;
    this.text = text;
    this.toast = toast;
    this.form = document.getElementById("integrationForm");
    this.enabled = document.getElementById("integrationEnabled");
    this.mode = document.getElementById("integrationMode");
    this.interval = document.getElementById("integrationInterval");
    this.format = document.getElementById("integrationFormat");
    this.apiPanel = document.getElementById("integrationApiPanel");
    this.apiUrl = document.getElementById("integrationApiUrl");
    this.apiMethod = document.getElementById("integrationApiMethod");
    this.apiTimeout = document.getElementById("integrationApiTimeout");
    this.apiToken = document.getElementById("integrationApiToken");
    this.mqttPanel = document.getElementById("integrationMqttPanel");
    this.mqttHost = document.getElementById("integrationMqttHost");
    this.mqttPort = document.getElementById("integrationMqttPort");
    this.mqttTopic = document.getElementById("integrationMqttTopic");
    this.mqttUsername = document.getElementById("integrationMqttUsername");
    this.mqttPassword = document.getElementById("integrationMqttPassword");
    this.mqttQos = document.getElementById("integrationMqttQos");
    this.mqttClientId = document.getElementById("integrationMqttClientId");
    this.mqttTls = document.getElementById("integrationMqttTls");
    this.mqttRetain = document.getElementById("integrationMqttRetain");
    this.notice = document.getElementById("integrationNotice");
    this.status = document.getElementById("integrationStatus");
    this.saveButton = document.getElementById("integrationSave");
    this.loading = false;

    this.mode.addEventListener("change", () => this.updateMode());
    this.enabled.addEventListener("change", () => this.updateMode());
    this.form.addEventListener("submit", event => this.save(event));
    this.updateMode();
  }

  async open() {
    if (this.loading) return;
    this.loading = true;
    this.notice.textContent = "";
    try {
      const payload = await this.request("/api/integration");
      this.fill(payload.integration || {});
      this.renderStatus(payload.status || {});
    } catch (error) {
      this.notice.textContent = error.message || this.text("requestFailed");
    } finally {
      this.loading = false;
    }
  }

  fill(config) {
    const api = config.api || {};
    const mqtt = config.mqtt || {};
    this.enabled.checked = config.enabled === true;
    this.mode.value = config.mode === "mqtt" ? "mqtt" : "api";
    this.interval.value = String(config.interval_s ?? 1.0);
    this.apiUrl.value = api.url || "";
    this.apiMethod.value = api.method || "POST";
    this.format.value = api.data_format || "json";
    this.apiTimeout.value = String(api.timeout_s ?? 5.0);
    this.apiToken.value = "";
    this.mqttHost.value = mqtt.host || "";
    this.mqttPort.value = String(mqtt.port ?? 1883);
    this.mqttTopic.value = mqtt.topic || "";
    this.mqttUsername.value = mqtt.username || "";
    this.mqttPassword.value = "";
    this.mqttQos.value = String(mqtt.qos ?? 0);
    this.mqttClientId.value = mqtt.client_id || "";
    this.mqttTls.checked = mqtt.tls === true;
    this.mqttRetain.checked = mqtt.retain === true;
    this.updateMode();
  }

  updateMode() {
    const mqtt = this.mode.value === "mqtt";
    this.apiPanel.hidden = mqtt;
    this.mqttPanel.hidden = !mqtt;
    this.apiUrl.required = !mqtt && this.enabled.checked;
    this.mqttHost.required = mqtt && this.enabled.checked;
    this.mqttTopic.required = mqtt && this.enabled.checked;
  }

  async save(event) {
    event.preventDefault();
    this.notice.textContent = "";
    this.saveButton.disabled = true;
    try {
      const body = {
        integration: {
          enabled: this.enabled.checked,
          mode: this.mode.value,
          interval_s: Number(this.interval.value),
          api: {
            url: this.apiUrl.value.trim(),
            method: this.apiMethod.value,
            data_format: this.format.value,
            token: this.apiToken.value,
            timeout_s: Number(this.apiTimeout.value),
          },
          mqtt: {
            host: this.mqttHost.value.trim(),
            port: Number(this.mqttPort.value),
            topic: this.mqttTopic.value.trim(),
            username: this.mqttUsername.value.trim(),
            password: this.mqttPassword.value,
            qos: Number(this.mqttQos.value),
            client_id: this.mqttClientId.value.trim(),
            tls: this.mqttTls.checked,
            retain: this.mqttRetain.checked,
          },
        },
      };
      const saved = await this.request("/api/integration", {
        method: "POST",
        body: JSON.stringify(body),
      });
      this.fill(saved.integration || body.integration);
      this.renderStatus(saved.status || {});
      this.toast(this.text("integrationSaved"));
    } catch (error) {
      this.notice.textContent = error.message || this.text("requestFailed");
    } finally {
      this.saveButton.disabled = false;
    }
  }

  renderStatus(status) {
    if (!status || !status.enabled) {
      this.status.textContent = this.text("integrationDisabled");
      this.status.className = "status-chip is-muted";
      return;
    }
    if (status.last_error) {
      this.status.textContent = this.text("integrationError");
      this.status.className = "status-chip is-danger";
      this.status.title = status.last_error;
      return;
    }
    this.status.textContent = this.text("integrationReady");
    this.status.className = "status-chip is-success";
    this.status.title = "";
  }

  applyLanguage() {
    if (this.status) this.renderStatus({enabled: this.enabled.checked});
  }
}
