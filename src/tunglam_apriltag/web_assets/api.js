/**
 * Lớp truy cập HTTP dùng chung của WebUI.
 *
 * Mọi yêu cầu API đều có timeout, gửi cookie phiên cùng nguồn và chuyển về
 * trang đăng nhập khi phiên hết hạn. Ảnh snapshot dùng timeout riêng vì dữ
 * liệu nhị phân thường cần nhiều thời gian hơn JSON.
 */
const API_TIMEOUT_MS = 8000;
export const CAMERA_SCAN_TIMEOUT_MS = 30000;
const IMAGE_TIMEOUT_MS = 10000;
const SAFE_APP_HASH = /^#\/(?:overview|cameras|warehouse|integration|camera\/new|camera\/[A-Za-z0-9][A-Za-z0-9_-]{0,39})$/;

function loginUrlForCurrentRoute() {
  // Chỉ giữ lại các hash do ứng dụng sở hữu để tránh open redirect sau login.
  const returnHash = SAFE_APP_HASH.test(location.hash) ? location.hash : "#/warehouse";
  return `/login?next=${encodeURIComponent(returnHash)}`;
}

async function request(path, options, timeoutMs) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(path, {...options, signal: controller.signal});
  } finally {
    clearTimeout(timeout);
  }
}

/** Gọi API JSON và chuẩn hóa lỗi nghiệp vụ thành Error có thuộc tính `code`. */
export async function api(path, options = {}, timeoutMs = API_TIMEOUT_MS) {
  const response = await request(path, {
    credentials: "same-origin",
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  }, timeoutMs);
  if (response.status === 401) {
    location.replace(loginUrlForCurrentRoute());
    throw new Error("Unauthorized");
  }
  const isJson = response.headers.get("content-type")?.includes("json");
  const body = isJson ? await response.json() : null;
  if (!response.ok) {
    const error = new Error(body?.error || "Request failed");
    error.code = body?.code || null;
    if (error.code === "camera_admin_required") {
      window.dispatchEvent(new CustomEvent("camera-admin-required"));
    }
    throw error;
  }
  return body;
}

/** Tải ảnh nhị phân có kiểm soát phiên và timeout, trả về Blob cho URL tạm. */
export async function fetchImage(path) {
  const response = await request(
    path,
    {credentials: "same-origin", cache: "no-store"},
    IMAGE_TIMEOUT_MS,
  );
  if (response.status === 401) {
    location.replace(loginUrlForCurrentRoute());
    throw new Error("Unauthorized");
  }
  if (!response.ok) throw new Error("Image request failed");
  return response.blob();
}

