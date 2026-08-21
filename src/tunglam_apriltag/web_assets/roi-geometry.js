/** Pure normalized ROI and quadrilateral geometry helpers. */

export function clampRoi(roi) {
  const x = Math.max(0, Math.min(1, Number(roi.x) || 0));
  const y = Math.max(0, Math.min(1, Number(roi.y) || 0));
  const width = Math.max(0.001, Math.min(1 - x, Number(roi.width) || 1));
  const height = Math.max(0.001, Math.min(1 - y, Number(roi.height) || 1));
  return {x, y, width, height};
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
