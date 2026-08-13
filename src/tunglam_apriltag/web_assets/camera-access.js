/**
 * Điều khiển lớp xác thực thứ hai dành riêng cho cấu hình camera/MQTT.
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
    this.form.addEventListener("submit", event => this.login(event));
  }

  async check() {
    const status = await this.request("/api/auth/camera/status");
    this.authorized = status.authorized === true;
    return this.authorized;
  }

  /** Chuẩn bị form mở khóa; chỉ tự focus trên thiết bị có con trỏ chính xác. */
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
    this.authorized = false;
    this.token.value = "";
  }

  /** Gửi mật khẩu quản trị camera rồi nạp lại cấu hình đã được giải khóa. */
  async login(event) {
    event.preventDefault();
    this.notice.textContent = "";
    this.submitButton.disabled = true;
    this.submitButton.textContent = this.text("cameraAccessSigningIn");
    try {
      await this.request("/api/auth/camera/login", {
        method: "POST",
        body: JSON.stringify({token: this.token.value}),
      });
      this.authorized = true;
      this.token.value = "";
      const config = await this.request("/api/config");
      this.onUnlocked(config);
    } catch (error) {
      this.authorized = false;
      this.notice.textContent = this.errorMessage(error);
      this.token.value = "";
      this.token.focus({preventScroll: true});
    } finally {
      this.submitButton.disabled = false;
      this.submitButton.textContent = this.text("cameraAccessSignIn");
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
