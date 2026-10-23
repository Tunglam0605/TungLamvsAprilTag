/**
 * Trang cấu hình đầu ra MQTT của hệ thống Vision.
 *
 * UI tạo ba topic (`status/json`, `status/bits` và `alerts/json`). Mật khẩu
 * broker không được điền ngược từ server; giá trị trống khi lưu có semantics
 * giữ nguyên bí mật hiện có ở backend.
 */
export class OutputIntegration {
  constructor({request, text, toast}) {
    this.request = request;
    this.text = text;
    this.toast = toast;
    this.form = document.getElementById("integrationForm");
    this.enabled = document.getElementById("integrationEnabled");
    this.interval = document.getElementById("integrationInterval");
    this.heartbeat = document.getElementById("integrationHeartbeat");
    this.companyId = document.getElementById("integrationCompanyId");
    this.siteId = document.getElementById("integrationSiteId");
    this.warehouseId = document.getElementById("integrationWarehouseId");
    this.warehouseName = document.getElementById("integrationWarehouseName");
    this.mqttHost = document.getElementById("integrationMqttHost");
    this.mqttPort = document.getElementById("integrationMqttPort");
    this.mqttJsonTopic = document.getElementById("integrationMqttJsonTopic");
    this.mqttBitsTopic = document.getElementById("integrationMqttBitsTopic");
    this.mqttAlertsTopic = document.getElementById("integrationMqttAlertsTopic");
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
    this.lastStatus = {};
    this.requestGeneration = 0;

    this.enabled.addEventListener("change", () => this.updateRequirements());
    this.companyId.addEventListener("input", () => this.updateTopicPreview());
    this.siteId.addEventListener("input", () => this.updateTopicPreview());
    this.warehouseId.addEventListener("input", () => this.updateTopicPreview());
    this.form.addEventListener("submit", event => this.save(event));
    this.updateRequirements();
  }

  async open() {
    // Chặn hai lần nạp khi người dùng điều hướng hoặc bấm nhanh liên tiếp.
    if (this.loading) return;
    const requestGeneration = this.requestGeneration;
    this.loading = true;
    this.notice.textContent = "";
    try {
      const payload = await this.request("/api/integration");
      if (requestGeneration !== this.requestGeneration) return;
      this.fill(payload.integration || {});
      this.renderStatus(payload.status || {});
    } catch (error) {
      if (requestGeneration === this.requestGeneration) {
        this.notice.textContent = error.message || this.text("requestFailed");
      }
    } finally {
      if (requestGeneration === this.requestGeneration) this.loading = false;
    }
  }

  /** Clear broker/account details immediately when administrator access ends. */
  clearPrivateState() {
    this.requestGeneration += 1;
    this.form.reset();
    this.companyId.value = "";
    this.siteId.value = "";
    this.warehouseId.value = "";
    this.warehouseName.textContent = "-";
    this.mqttHost.value = "";
    this.mqttUsername.value = "";
    this.mqttPassword.value = "";
    this.mqttClientId.value = "";
    this.mqttJsonTopic.textContent = "";
    this.mqttBitsTopic.textContent = "";
    this.mqttAlertsTopic.textContent = "";
    this.notice.textContent = "";
    this.status.textContent = "";
    this.lastStatus = {};
    this.loading = false;
    this.saveButton.disabled = false;
    this.updateRequirements();
  }

  fill(config) {
    const mqtt = config.mqtt || {};
    this.enabled.checked = config.enabled === true;
    this.interval.value = String(config.interval_s ?? 1.0);
    this.heartbeat.value = String(config.heartbeat_s ?? 10.0);
    this.companyId.value = config.company_id || "";
    this.siteId.value = config.site_id || "";
    this.warehouseId.value = config.warehouse_id || "";
    this.warehouseName.textContent = config.warehouse_name || "-";
    this.mqttHost.value = mqtt.host || "";
    this.mqttPort.value = String(mqtt.port ?? 1883);
    this.mqttUsername.value = mqtt.username || "";
    // Không hiển thị lại credential nhạy cảm trong DOM.
    this.mqttPassword.value = "";
    this.mqttQos.value = String(mqtt.qos ?? 1);
    this.mqttClientId.value = mqtt.client_id || "";
    this.mqttTls.checked = mqtt.tls === true;
    this.mqttRetain.checked = mqtt.retain !== false;
    this.updateTopicPreview();
    this.updateRequirements();
  }

  updateRequirements() {
    this.mqttHost.required = this.enabled.checked;
    this.companyId.required = this.enabled.checked;
    this.siteId.required = this.enabled.checked;
    this.warehouseId.required = this.enabled.checked;
  }

  updateTopicPreview() {
    // Các placeholder giúp người vận hành thấy cấu trúc topic trước khi nhập đủ ID.
    const company = this.companyId.value.trim() || "{company_id}";
    const site = this.siteId.value.trim() || "{site_id}";
    const warehouse = this.warehouseId.value.trim() || "{warehouse_id}";
    const base = `warehouse/vision/${company}/${site}/${warehouse}`;
    this.mqttJsonTopic.textContent = `${base}/status/json`;
    this.mqttBitsTopic.textContent = `${base}/status/bits`;
    this.mqttAlertsTopic.textContent = `${base}/alerts/json`;
  }

  async save(event) {
    event.preventDefault();
    const requestGeneration = this.requestGeneration;
    this.notice.textContent = "";
    this.saveButton.disabled = true;
    try {
      const body = {
        integration: {
          enabled: this.enabled.checked,
          interval_s: Number(this.interval.value),
          heartbeat_s: Number(this.heartbeat.value),
          company_id: this.companyId.value.trim(),
          site_id: this.siteId.value.trim(),
          warehouse_id: this.warehouseId.value.trim(),
          mqtt: {
            host: this.mqttHost.value.trim(),
            port: Number(this.mqttPort.value),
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
      if (requestGeneration !== this.requestGeneration) return;
      this.fill(saved.integration || body.integration);
      this.renderStatus(saved.status || {});
      this.toast(this.text("integrationSaved"));
    } catch (error) {
      if (requestGeneration === this.requestGeneration) {
        this.notice.textContent = error.message || this.text("requestFailed");
      }
    } finally {
      if (requestGeneration === this.requestGeneration) {
        this.saveButton.disabled = false;
      }
    }
  }

  renderStatus(status) {
    // Ưu tiên lỗi kết nối gần nhất hơn trạng thái enabled chung.
    this.lastStatus = status || {};
    this.status.title = "";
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
  }

  applyLanguage() {
    this.renderStatus(this.lastStatus);
  }
}

