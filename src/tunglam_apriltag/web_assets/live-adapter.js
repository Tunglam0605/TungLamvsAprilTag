/** Safe, dependency-free adapter from the isolated Live service to shared camera widgets. */
export function mapLiveCameras(configured, runtime, running) {
  const byId = new Map((runtime || []).map(item => [item.id, item]));
  const config = (configured || []).map(camera => ({
    id: camera.id,
    label: camera.label,
    zone: byId.get(camera.id)?.zone || "Live Monitor",
    enabled: camera.enabled !== false,
    role: "live_monitor",
    ptz_enabled: camera.ptz_enabled === true,
    resolution_mode: "auto",
  }));
  const cameras = config.map(camera => {
    const observed = byId.get(camera.id) || {};
    return {
      ...observed,
      ...camera,
      state: running ? (observed.state || "offline") : "stopped",
      fps: Number(observed.fps || 0),
      has_frame: Boolean(observed.has_frame),
    };
  });
  return {config, cameras};
}

/** Persist only excluded Live IDs; newly commissioned cameras remain visible by default. */
export function parseHiddenLiveCameras(raw) {
  try {
    const ids = JSON.parse(raw);
    return Array.isArray(ids)
      ? [...new Set(ids.filter(id => typeof id === "string" && id.length > 0))]
      : [];
  } catch (_) {
    return [];
  }
}

export function visibleLiveCameras(cameras, hiddenIds) {
  const hidden = new Set(hiddenIds);
  return (cameras || []).filter(camera => !hidden.has(camera.id));
}

/** Hidden cards must release their HTTP connections, not just disappear from the DOM. */
export function releaseHiddenLiveStreams(streams, host, previousCameras, visibleCameras) {
  const visible = new Set(visibleCameras.map(camera => camera.id));
  previousCameras.forEach(camera => {
    if (!visible.has(camera.id) && streams.isActive(host, camera.id)) {
      streams.setActive(host, camera.id, false);
    }
  });
}

/** Layout activation is explicit; polling must not reopen a view a user paused. */
export function shouldAutoPlayLive(camera, layout, index, selected) {
  return camera?.state === "online" && (layout !== "single" || index === selected);
}

/** Live token sessions are independent of the Warehouse application's login route. */
export async function liveApi(path, options = {}, transport = fetch, timeoutMs = 8000) {
  const abort = new AbortController();
  const timeout = setTimeout(() => abort.abort(), timeoutMs);
  try {
    const response = await transport(path, {
      credentials: "same-origin",
      ...options,
      headers: {"Content-Type": "application/json", ...(options.headers || {})},
      signal: abort.signal,
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(body.error || `HTTP ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return body;
  } finally {
    clearTimeout(timeout);
  }
}
