/**
 * Vẽ kết quả AprilTag lên đúng vùng ảnh MJPEG đang hiển thị.
 * Tọa độ detector giữ theo pixel frame gốc và được SVG viewBox tự co giãn theo ảnh.
 */

/** Phân loại chất lượng đọc theo số bit Hamming mà detector phải sửa. */
export function detectionQuality(hammingValue) {
  const hamming = Math.max(0, Number(hammingValue) || 0);
  if (hamming === 0) return {className: "quality-clean", hamming};
  if (hamming === 1) return {className: "quality-corrected", hamming};
  return {className: "quality-warning", hamming};
}

function evidenceQuality(detection) {
  if (detection.tag_visibility_percent === undefined) {
    const quality = detectionQuality(detection.hamming);
    return {
      className: quality.className,
      description: `ID ${detection.id}, Hamming ${quality.hamming}`,
    };
  }
  const confidence = Math.max(0, Math.min(
    100,
    Number(detection.confidence_percent ?? detection.tag_visibility_percent) || 0,
  ));
  const className = !detection.visible
    ? "quality-warning"
    : confidence >= 75
      ? "quality-clean"
      : "quality-corrected";
  return {
    className,
    description: `ID ${detection.id}, điểm chất lượng mẫu ${confidence.toFixed(1)}%`,
  };
}

/** Thay lớp SVG hiện tại bằng lớp phủ mới từ payload debug của camera. */
export function renderDetectionOverlay(frame, debugData) {
  if (!frame) return;
  frame.querySelectorAll(".detection-overlay").forEach(overlay => overlay.remove());
  const detections = debugData?.detections || [];
  if (!detections.length) return;
  const image = frame.querySelector("img.preview");
  if (!image) return;
  if (!image.complete || !image.clientWidth || !image.clientHeight) {
    // Chờ ảnh có kích thước thật để tránh đặt SVG lệch trong lần render đầu.
    if (!image.dataset.overlayLoadListener) {
      image.dataset.overlayLoadListener = "true";
      image.addEventListener("load", () => {
        delete image.dataset.overlayLoadListener;
        renderDetectionOverlay(frame, debugData);
      }, {once: true});
    }
    return;
  }
  const frameBounds = frame.getBoundingClientRect();
  const imageBounds = image.getBoundingClientRect();
  const width = Number(debugData.frame_width);
  const height = Number(debugData.frame_height);
  if (!width || !height) return;
  const namespace = "http://www.w3.org/2000/svg";
  const overlay = document.createElementNS(namespace, "svg");
  overlay.classList.add("detection-overlay");
  overlay.setAttribute("viewBox", `0 0 ${width} ${height}`);
  overlay.setAttribute("width", String(imageBounds.width));
  overlay.setAttribute("height", String(imageBounds.height));
  overlay.style.left = `${imageBounds.left - frameBounds.left}px`;
  overlay.style.top = `${imageBounds.top - frameBounds.top}px`;
  detections.forEach(detection => {
    if (!Array.isArray(detection.corners_px) || detection.corners_px.length !== 4) return;
    const quality = evidenceQuality(detection);
    const polygon = document.createElementNS(namespace, "polygon");
    polygon.classList.add(quality.className);
    polygon.setAttribute("points", detection.corners_px.map(point => point.join(",")).join(" "));
    polygon.setAttribute("aria-label", quality.description);
    const title = document.createElementNS(namespace, "title");
    title.textContent = quality.description;
    polygon.append(title);
    overlay.append(polygon);
    const measuredCorners = detection.geometry?.current_corners;
    if (Array.isArray(measuredCorners) && measuredCorners.length === 4) {
      const measured = document.createElementNS(namespace, "polygon");
      const geometryStatus = String(detection.geometry.status || "UNVERIFIED").toLowerCase();
      measured.classList.add("geometry-measured", `geometry-${geometryStatus}`);
      measured.setAttribute(
        "points",
        measuredCorners
          .map(point => `${Number(point[0]) * width},${Number(point[1]) * height}`)
          .join(" "),
      );
      measured.setAttribute("aria-label", `Geometry ${detection.geometry.status}`);
      overlay.append(measured);
    }
    const xCoordinates = detection.corners_px.map(point => Number(point[0]));
    const yCoordinates = detection.corners_px.map(point => Number(point[1]));
    const left = Math.min(...xCoordinates);
    const right = Math.max(...xCoordinates);
    const top = Math.min(...yCoordinates);
    // Kích thước nhãn bám theo cạnh mã nhưng bị chặn để luôn đọc được.
    const tagEdge = Number(detection.edge_px) || Math.min(right - left, Math.max(...yCoordinates) - top);
    const labelSize = Math.max(14, Math.min(26, tagEdge * .42));
    const text = document.createElementNS(namespace, "text");
    text.classList.add("detection-label", quality.className);
    text.setAttribute("x", String((left + right) / 2));
    text.setAttribute("y", String(Math.max(labelSize + 2, top - 3)));
    text.setAttribute("text-anchor", "middle");
    text.style.fontSize = `${labelSize}px`;
    text.style.setProperty("--detection-label-stroke", `${Math.max(1.2, labelSize * .27)}px`);
    text.textContent = `ID ${detection.id}`;
    overlay.append(text);
  });
  frame.append(overlay);
}

