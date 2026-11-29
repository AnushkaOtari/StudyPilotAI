import { describe, it, expect } from "vitest";
import { computeLayout } from "../src/utils/graphLayout";
import {
  READABLE_ZOOM,
  keyPanDelta,
  layoutBounds,
  minZoomFor,
  translateExtentFor,
  zoomPercent,
} from "../src/utils/mindMapView";

// A radial map like the backend's: one main topic, branches, concepts, examples.
function makeGraph(branches, kids, leaves) {
  const nodes = [{ id: "root", label: "Cell Biology", type: "main_topic" }];
  const edges = [];
  let e = 0;
  for (let b = 0; b < branches; b++) {
    nodes.push({ id: `b${b}`, label: `Branch ${b}`, type: "subtopic" });
    edges.push({ id: `e${e++}`, source: `b${b}`, target: "root", relationship: "PART_OF" });
    for (let k = 0; k < kids; k++) {
      nodes.push({ id: `c${b}_${k}`, label: `Concept ${b}.${k}`, type: "concept" });
      edges.push({ id: `e${e++}`, source: `c${b}_${k}`, target: `b${b}`, relationship: "PART_OF" });
      for (let l = 0; l < leaves; l++) {
        nodes.push({ id: `l${b}_${k}_${l}`, label: `Example ${b}.${k}.${l}`, type: "example" });
        edges.push({ id: `e${e++}`, source: `l${b}_${k}_${l}`, target: `c${b}_${k}`, relationship: "EXAMPLE_OF" });
      }
    }
  }
  return { nodes, edges };
}

const layoutOf = (g) => computeLayout(g.nodes, g.edges);

describe("layoutBounds", () => {
  it("is null for an empty layout", () => {
    expect(layoutBounds(computeLayout([], []))).toBeNull();
    expect(layoutBounds(undefined)).toBeNull();
  });

  it("contains every node box of a real layout", () => {
    const layout = layoutOf(makeGraph(5, 3, 2));
    const b = layoutBounds(layout);
    for (const [id, p] of layout.positions) {
      const size = layout.info.get(id);
      expect(p.x).toBeGreaterThanOrEqual(b.x);
      expect(p.y).toBeGreaterThanOrEqual(b.y);
      expect(p.x + size.width).toBeLessThanOrEqual(b.x + b.width + 1e-6);
      expect(p.y + size.height).toBeLessThanOrEqual(b.y + b.height + 1e-6);
    }
  });
});

describe("minZoomFor", () => {
  it("keeps the usual 0.1 floor for small maps", () => {
    expect(minZoomFor(layoutBounds(layoutOf(makeGraph(2, 2, 1))))).toBe(0.1);
    expect(minZoomFor(null)).toBe(0.1);
  });

  it("lets a very large map zoom out far enough to fit entirely", () => {
    const bounds = layoutBounds(layoutOf(makeGraph(10, 6, 2))); // ~190 nodes
    const longest = Math.max(bounds.width, bounds.height);
    const min = minZoomFor(bounds);

    expect(longest).toBeGreaterThan(3600); // the old 0.1 floor could not fit this in a 360px view
    expect(min).toBeLessThan(0.1);
    expect(min * longest).toBeLessThanOrEqual(360); // fits even a phone-sized viewport
  });

  it("never goes below the hard floor", () => {
    expect(minZoomFor({ x: 0, y: 0, width: 1e7, height: 1e7 })).toBe(0.01);
  });
});

describe("translateExtentFor", () => {
  it("surrounds the map with a margin and is undefined for no map", () => {
    expect(translateExtentFor(null)).toBeUndefined();
    const bounds = { x: -100, y: -50, width: 1000, height: 500 };
    const [[x0, y0], [x1, y1]] = translateExtentFor(bounds);
    expect(x0).toBeLessThan(-100);
    expect(y0).toBeLessThan(-50);
    expect(x1).toBeGreaterThan(900);
    expect(y1).toBeGreaterThan(450);
  });

  it("scales the margin with the map so huge maps stay reachable", () => {
    const small = translateExtentFor({ x: 0, y: 0, width: 500, height: 500 });
    const huge = translateExtentFor({ x: 0, y: 0, width: 20000, height: 20000 });
    expect(0 - small[0][0]).toBe(300);
    expect(0 - huge[0][0]).toBe(2000);
  });
});

describe("keyPanDelta", () => {
  it("moves the map opposite to the arrow so the view moves that way", () => {
    expect(keyPanDelta("ArrowRight")).toEqual({ x: -100, y: 0 });
    expect(keyPanDelta("ArrowLeft")).toEqual({ x: 100, y: 0 });
    expect(keyPanDelta("ArrowDown")).toEqual({ x: 0, y: -100 });
    expect(keyPanDelta("ArrowUp")).toEqual({ x: 0, y: 100 });
  });

  it("takes a bigger step with a modifier and ignores other keys", () => {
    expect(keyPanDelta("ArrowRight", true).x).toBeLessThan(-100);
    expect(keyPanDelta("a")).toBeNull();
  });
});

describe("misc", () => {
  it("formats zoom as a percentage", () => {
    expect(zoomPercent(0.4)).toBe("40%");
    expect(zoomPercent(1.234)).toBe("123%");
    expect(zoomPercent(NaN)).toBe("");
  });

  it("opens at a readable zoom", () => {
    expect(READABLE_ZOOM).toBeGreaterThanOrEqual(0.3);
  });
});
