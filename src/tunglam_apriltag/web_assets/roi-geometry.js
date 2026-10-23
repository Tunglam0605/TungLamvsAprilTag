/** Pure normalized ROI and quadrilateral geometry helpers. */

export function clampRoi(roi) {
  const x = Math.max(0, Math.min(1, Number(roi.x) || 0));
  const y = Math.max(0, Math.min(1, Number(roi.y) || 0));
  const width = Math.max(0.001, Math.min(1 - x, Number(roi.width) || 1));
  const height = Math.max(0.001, Math.min(1 - y, Number(roi.height) || 1));
  return {x, y, width, height};
}

export function translateRoi(roi, delta) {
  // Move a ROI without changing its size or allowing it outside the frame.
  const current = clampRoi(roi);
  const deltaX = Number(delta?.x) || 0;
  const deltaY = Number(delta?.y) || 0;
  return {
    ...current,
    x: Math.max(0, Math.min(1 - current.width, current.x + deltaX)),
    y: Math.max(0, Math.min(1 - current.height, current.y + deltaY)),
  };
}

export function resizeRoiFromHandle(roi, handle, point) {
  // Resize one rectangle corner while preserving a small valid work area.
  const current = clampRoi(roi);
  const minimum = 0.001;
  const right = current.x + current.width;
  const bottom = current.y + current.height;
  const x = Math.max(0, Math.min(1, Number(point?.x) || 0));
  const y = Math.max(0, Math.min(1, Number(point?.y) || 0));
  let left = current.x;
  let top = current.y;
  let nextRight = right;
  let nextBottom = bottom;
  if (handle.includes("w")) left = Math.min(x, right - minimum);
  if (handle.includes("e")) nextRight = Math.max(x, current.x + minimum);
  if (handle.includes("n")) top = Math.min(y, bottom - minimum);
  if (handle.includes("s")) nextBottom = Math.max(y, current.y + minimum);
  return clampRoi({
    x: left,
    y: top,
    width: nextRight - left,
    height: nextBottom - top,
  });
}

export function moveQuadCorner(corners, index, point) {
  // Return a quadrilateral with one perspective corner clamped to the frame.
  if (!Array.isArray(corners) || corners.length !== 4 || index < 0 || index >= 4) {
    return corners;
  }
  const x = Math.max(0, Math.min(1, Number(point?.x) || 0));
  const y = Math.max(0, Math.min(1, Number(point?.y) || 0));
  return corners.map((corner, cornerIndex) => (
    cornerIndex === index ? [x, y] : [Number(corner[0]), Number(corner[1])]
  ));
}

export function normalizedCanvasPoint(canvas, event) {
  const bounds = canvas.getBoundingClientRect();
  return {
    x: Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width)),
    y: Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height)),
  };
}

export function roiFromCorners(corners) {
  const xs = corners.map(point => Number(point[0]));
  const ys = corners.map(point => Number(point[1]));
  const x = Math.min(...xs);
  const y = Math.min(...ys);
  return {
    x,
    y,
    width: Math.max(...xs) - x,
    height: Math.max(...ys) - y,
  };
}

export function orderQuadCorners(points) {
  const center = points.reduce(
    (total, point) => ({x: total.x + point.x / 4, y: total.y + point.y / 4}),
    {x: 0, y: 0},
  );
  const around = [...points].sort((left, right) => (
    Math.atan2(left.y - center.y, left.x - center.x)
    - Math.atan2(right.y - center.y, right.x - center.x)
  ));
  let bottomLeft = 0;
  around.forEach((point, index) => {
    if (point.y - point.x > around[bottomLeft].y - around[bottomLeft].x) {
      bottomLeft = index;
    }
  });
  return Array.from({length: 4}, (_value, offset) => {
    const point = around[(bottomLeft - offset + 4) % 4];
    return [point.x, point.y];
  });
}

export function polygonArea(corners) {
  return Math.abs(corners.reduce((area, point, index) => {
    const next = corners[(index + 1) % corners.length];
    return area + point[0] * next[1] - next[0] * point[1];
  }, 0)) / 2;
}

export function isConvexQuad(corners) {
  const crosses = corners.map((point, index) => {
    const next = corners[(index + 1) % 4];
    const after = corners[(index + 2) % 4];
    return (next[0] - point[0]) * (after[1] - next[1])
      - (next[1] - point[1]) * (after[0] - next[0]);
  });
  return crosses.every(value => value > 1e-7)
    || crosses.every(value => value < -1e-7);
}

