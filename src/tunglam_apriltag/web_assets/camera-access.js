/**
 * Điều khiển bước nâng quyền quản trị cho cấu hình camera, kho và MQTT.
 * Quyền này độc lập với phiên đăng nhập WebUI chính và chỉ tồn tại phía server.
 */
export class CameraAccess {
  constructor({request, text, onUnlocked}) {
    this.request = request;
    this.text = text;
    this.onUnlocked = onUnlocked;
    this.authorized = false;
    this.form = document.getElementById("cameraAccessForm");
    this.token = document.getElementById("cameraAccessToken");
    this.submitButton = document.getElementById("cameraAccessSubmit");
    this.notice = document.getElementById("cameraAccessNotice");
    this.requestGeneration = 0;
    this.form.addEventListener("submit", event => this.login(event));
  }

  async check() {
    const requestGeneration = this.requestGeneration;
    const status = await this.request("/api/auth/camera/status");
    if (requestGeneration !== this.requestGeneration) return false;
    this.authorized = status.authorized === true;
    return this.authorized;
  }

  /** Chuẩn bị form mở khóa hệ thống; chỉ tự focus trên thiết bị có con trỏ chính xác. */
  show() {
    this.notice.textContent = "";
    this.submitButton.textContent = this.text("cameraAccessSignIn");
    if (window.matchMedia("(pointer: fine)").matches) {
      requestAnimationFrame(() => this.token.focus({preventScroll: true}));
    }
  }

  applyLanguage() {
    if (!this.submitButton.disabled) {
      this.submitButton.textContent = this.text("cameraAccessSignIn");
    }
  }

  lock() {
    this.requestGeneration += 1;
    this.authorized = false;
    this.token.value = "";
    this.notice.textContent = "";
    this.submitButton.disabled = false;
    this.submitButton.textContent = this.text("cameraAccessSignIn");
  }

  async discardStaleElevation() {
    // A successful stale login response may already have installed its
    // HttpOnly admin cookie. Revoke it server-side even though the UI ignores
    // the response, otherwise later status requests could regain diagnostics.
    try {
      await this.request("/api/auth/admin/lock", {method: "POST", body: "{}"});
    } catch {
      // The session may already be absent/expired; remaining locally locked is safe.
    }
  }

  /** Gửi mã quản trị hệ thống rồi nạp lại cấu hình đã được giải khóa. */
  async login(event) {
    event.preventDefault();
    const requestGeneration = this.requestGeneration;
    this.notice.textContent = "";
    this.submitButton.disabled = true;
    this.submitButton.textContent = this.text("cameraAccessSigningIn");
    try {
      await this.request("/api/auth/camera/login", {
        method: "POST",
        body: JSON.stringify({token: this.token.value}),
      });
      if (requestGeneration !== this.requestGeneration) {
        await this.discardStaleElevation();
        return;
      }
      this.authorized = true;
      this.token.value = "";
      const config = await this.request("/api/config");
      if (requestGeneration !== this.requestGeneration) {
        await this.discardStaleElevation();
        return;
      }
      await this.onUnlocked(config);
    } catch (error) {
      if (requestGeneration !== this.requestGeneration) return;
      this.authorized = false;
      this.notice.textContent = this.errorMessage(error);
      this.token.value = "";
      this.token.focus({preventScroll: true});
    } finally {
      if (requestGeneration === this.requestGeneration) {
        this.submitButton.disabled = false;
        this.submitButton.textContent = this.text("cameraAccessSignIn");
      }
    }
  }

  errorMessage(error) {
    if (error.code === "invalid_camera_admin_token") {
      return this.text("cameraAccessInvalid");
    }
    if (error.code === "camera_admin_rate_limited") {
      return this.text("cameraAccessRateLimited");
    }
    return error.message || this.text("requestFailed");
  }
}

