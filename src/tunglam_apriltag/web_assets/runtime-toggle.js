/* Warehouse-specific engine controls. Legacy combined installs without the API
 * simply keep the switch hidden; only split-mode HTTP enables it. */
const root = document.getElementById("warehouseEngineControl");
const stateChip = document.getElementById("warehouseEngineState");
const switchButton = document.getElementById("warehouseEngineToggle");
let engineEnabled = false;
let isAdmin = false;

async function request(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function refreshEngine() {
  try {
    const [status, identity] = await Promise.all([
      request("/api/engine"), request("/api/v1/me"),
    ]);
    engineEnabled = status.state === "RUNNING";
    isAdmin = identity.role === "admin";
    root.hidden = false;
    stateChip.textContent = `Xử lý kho: ${status.state}`;
    switchButton.hidden = !isAdmin;
    switchButton.textContent = engineEnabled ? "Tắt xử lý kho" : "Bật xử lý kho";
  } catch (_) {
    root.hidden = true;
  }
}

switchButton.addEventListener("click", async () => {
  if (!isAdmin) return;
  switchButton.disabled = true;
  try {
    await request("/api/engine", {enabled: !engineEnabled});
    await refreshEngine();
  } catch (_) {
    stateChip.textContent = "Không thay đổi được trạng thái engine";
  } finally {
    switchButton.disabled = false;
  }
});

setInterval(refreshEngine, 2500);
refreshEngine();
