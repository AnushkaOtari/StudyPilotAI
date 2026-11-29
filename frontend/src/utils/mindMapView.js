// Camera maths for the Mind Map. Pure functions (no React, no React Flow), so
// they can be tested without a browser.

// The smallest zoom at which concept labels are still readable. The opening
// view and "Reset view" never zoom out further than this; a map too big to fit
// at this zoom opens centred and the student explores it (pan, zoom, or "Fit
// all" to see the whole thing).
export const READABLE_ZOOM = 0.4;
export const MAX_ZOOM = 2.5;
export const OPEN_MAX_ZOOM = 1.2;

// Hard floor for zooming out, however large the map is.
const ZOOM_FLOOR = 0.01;
const DEFAULT_MIN_ZOOM = 0.1;

// How far one arrow-key press moves the view, in screen pixels.
export const KEY_PAN_STEP = 100;
export const KEY_PAN_STEP_LARGE = 320;

/**
 * Bounding box of every node box in the layout, or null for an empty layout.
 * { x, y, width, height } in flow coordinates.
 */
export function layoutBounds(layout) {
  const positions = layout?.positions;
  const info = layout?.info;
  if (!positions || positions.size === 0) return null;

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  for (const [id, p] of positions) {
    const size = info?.get(id);
    const w = size?.width ?? 0;
    const h = size?.height ?? 0;
    minX = Math.min(minX, p.x);
    minY = Math.min(minY, p.y);
    maxX = Math.max(maxX, p.x + w);
    maxY = Math.max(maxY, p.y + h);
  }

  if (![minX, minY, maxX, maxY].every(Number.isFinite)) return null;
  return { x: minX, y: minY, width: maxX - minX, height: maxY - minY };
}

/**
 * Zoom-out limit for a map. A fixed 0.1 floor made big maps impossible to
 * fit: "Fit view" stopped at 0.1 and the outer nodes stayed off screen. This
 * picks a floor low enough that the whole map fits even in a small viewport.
 */
export function minZoomFor(bounds) {
  if (!bounds || !(bounds.width > 0) || !(bounds.height > 0)) return DEFAULT_MIN_ZOOM;

  const SMALL_VIEWPORT = 360; // px, roughly a phone's narrower side
  const fits = (SMALL_VIEWPORT / Math.max(bounds.width, bounds.height)) * 0.8;
  return Math.max(ZOOM_FLOOR, Math.min(DEFAULT_MIN_ZOOM, fits));
}

/**
 * How far the camera may travel: the map plus some air, so a student can reach
 * every node but cannot drift into empty space and lose the map.
 * Returns [[minX, minY], [maxX, maxY]] for React Flow's translateExtent.
 */
export function translateExtentFor(bounds) {
  if (!bounds) return undefined;
  const margin = Math.max(300, 0.1 * Math.max(bounds.width, bounds.height));
  return [
    [bounds.x - margin, bounds.y - margin],
    [bounds.x + bounds.width + margin, bounds.y + bounds.height + margin],
  ];
}

/** Arrow key -> how the viewport translate changes (screen px), or null. */
export function keyPanDelta(key, large = false) {
  const step = large ? KEY_PAN_STEP_LARGE : KEY_PAN_STEP;
  // Moving the view right means the map moves left, hence the sign.
  switch (key) {
    case "ArrowLeft":
      return { x: step, y: 0 };
    case "ArrowRight":
      return { x: -step, y: 0 };
    case "ArrowUp":
      return { x: 0, y: step };
    case "ArrowDown":
      return { x: 0, y: -step };
    default:
      return null;
  }
}

export const zoomPercent = (zoom) =>
  Number.isFinite(zoom) ? `${Math.round(zoom * 100)}%` : "";
