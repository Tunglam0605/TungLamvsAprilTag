/**
 * Merge edited ROI assignments without treating an absent draft ROI as deletion.
 * A camera view is removed only when its slot ID is explicitly listed.
 */
export function mergeRoiAssignments({
  slots,
  cameraId,
  draftRois,
  draftRoiAssignments,
  draftScanDetections,
  removedSlotIds = [],
}) {
  const removed = new Set(removedSlotIds);
  const draftBySlot = new Map();
  draftRoiAssignments.forEach((slotId, index) => {
    if (slotId) draftBySlot.set(slotId, index);
  });

  return slots.map(slot => {
    const views = Array.isArray(slot.views) ? slot.views : [];
    const existing = views.find(view => view.camera_id === cameraId);
    const otherViews = views.filter(view => view.camera_id !== cameraId);
    const roiIndex = draftBySlot.get(slot.id);

    if (roiIndex === undefined) {
      if (removed.has(slot.id)) return {...slot, views: otherViews};
      return {...slot, views: [...views]};
    }

    const roi = draftRois[roiIndex];
    const detection = draftScanDetections[roiIndex];
    const view = {
      ...(existing || {}),
      camera_id: cameraId,
      roi_x: roi.x,
      roi_y: roi.y,
      roi_width: roi.width,
      roi_height: roi.height,
      priority: Number(existing?.priority || 0),
    };
    if (
      detection
      && detection.tag_id === slot.tag_id
      && Array.isArray(detection.corners)
      && detection.corners.length === 4
    ) {
      Object.assign(view, {
        reference_version: 1,
        reference_family: detection.family,
        reference_tag_id: detection.tag_id,
        reference_expected_bits: detection.expected_bits,
        reference_corners: detection.corners,
        reference_source: detection.reference_source || "scan",
        reference_status: detection.reference_status || "ACTIVE",
      });
    }
    return {...slot, views: [...otherViews, view]};
  });
}

