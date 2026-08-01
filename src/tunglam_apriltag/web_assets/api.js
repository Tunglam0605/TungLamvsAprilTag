export async function api(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  if (response.status === 401) {
    location.replace("/");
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

export async function fetchImage(path) {
  const response = await fetch(path, {credentials: "same-origin", cache: "no-store"});
  if (response.status === 401) {
    location.replace("/");
    throw new Error("Unauthorized");
  }
  if (!response.ok) throw new Error("Image request failed");
  return response.blob();
}
