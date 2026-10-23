/**
 * Operational views show live runtime state and therefore must not rely on a
 * snapshot that may have been captured while a camera was still warming up.
 */
export function shouldRefreshStatusOnRouteActivation(view) {
  return ["overview", "cameras", "camera", "warehouse", "integration"].includes(view);
}

