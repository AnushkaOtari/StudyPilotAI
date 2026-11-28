import { describe, it, expect, vi, beforeAll } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import MindMapCanvas from "../src/components/MindMapCanvas";

// Real React Flow, with the two browser APIs jsdom lacks.
beforeAll(() => {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  globalThis.DOMMatrixReadOnly = class {
    constructor() {
      this.m22 = 1;
    }
  };
});

const graph = {
  nodes: [
    { id: "a", label: "Cell", description: "", type: "main_topic", sources: [] },
    { id: "b", label: "Mitochondria", description: "", type: "concept", sources: [] },
    { id: "c", label: "Nucleus", description: "", type: "concept", sources: [] },
  ],
  edges: [
    { id: "e1", source: "b", target: "a", relationship: "PART_OF", label: "is part of", documents: [] },
    { id: "e2", source: "c", target: "a", relationship: "PART_OF", label: "is part of", documents: [] },
  ],
};

function setup(props = {}) {
  const onSelect = vi.fn();
  const view = render(
    <div style={{ width: 800, height: 600 }}>
      <MindMapCanvas graph={graph} selectedId={null} focusTick={0} onSelect={onSelect} {...props} />
    </div>
  );
  return { onSelect, ...view };
}

describe("MindMapCanvas (real React Flow)", () => {
  it("renders a node for every concept", () => {
    setup();

    expect(screen.getByText("Cell")).toBeInTheDocument();
    expect(screen.getByText("Mitochondria")).toBeInTheDocument();
    expect(screen.getByText("Nucleus")).toBeInTheDocument();
  });

  it("exposes zoom controls", () => {
    setup();

    expect(screen.getByRole("button", { name: /zoom in/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /zoom out/i })).toBeInTheDocument();
  });

  it("offers a Reset view button and shows the zoom level", () => {
    setup();

    expect(screen.getByRole("button", { name: /reset view/i })).toBeInTheDocument();
    expect(document.querySelector(".mindmap-zoom").textContent).toMatch(/^\d+%$/);
  });

  it("can be focused and moved with the arrow keys without leaving the page scroll to the browser", () => {
    const { container } = setup();
    const map = container.querySelector(".react-flow");

    expect(map).toHaveAttribute("tabindex", "0");
    // fireEvent returns false when the handler called preventDefault.
    expect(fireEvent.keyDown(map, { key: "ArrowRight" })).toBe(false);
    expect(fireEvent.keyDown(map, { key: "ArrowUp" })).toBe(false);
    expect(fireEvent.keyDown(map, { key: "+" })).toBe(false);
    expect(fireEvent.keyDown(map, { key: "0" })).toBe(false);
    // Other keys are left alone.
    expect(fireEvent.keyDown(map, { key: "a" })).toBe(true);
    // Browser shortcuts (Ctrl/Cmd + key) are never hijacked.
    expect(fireEvent.keyDown(map, { key: "0", ctrlKey: true })).toBe(true);
  });

  it("describes how to move around for assistive technology", () => {
    const { container } = setup();
    const label = container.querySelector(".react-flow").getAttribute("aria-label");

    expect(label).toMatch(/arrow keys pan/i);
    expect(label).toMatch(/zoom/i);
  });

  it("selects a concept when its node is clicked", () => {
    const { onSelect } = setup();

    fireEvent.click(screen.getByText("Mitochondria"));

    expect(onSelect).toHaveBeenCalledWith("b");
  });

  it("clears the selection when the background is clicked", () => {
    const { onSelect, container } = setup();

    fireEvent.click(container.querySelector(".react-flow__pane"));

    expect(onSelect).toHaveBeenCalledWith(null);
  });

  it("makes the main topic the prominent centre and colours branches differently", () => {
    setup();

    const root = screen.getByText("Cell").closest(".concept-node");
    const other = screen.getByText("Mitochondria").closest(".concept-node");

    expect(root).toHaveAttribute("data-root", "true");
    expect(other).not.toHaveAttribute("data-root");
    expect(other).toHaveAttribute("data-depth", "1");
    expect(Number.parseFloat(root.style.height)).toBeGreaterThan(Number.parseFloat(other.style.height));
    expect(root.style.getPropertyValue("--branch")).not.toBe(other.style.getPropertyValue("--branch"));
    // the two first-level branches get different pastel colours
    expect(other.style.getPropertyValue("--branch")).not.toBe(
      screen.getByText("Nucleus").closest(".concept-node").style.getPropertyValue("--branch")
    );
  });

  it("draws every concept on the minimap", () => {
    const { container } = setup();

    expect(container.querySelectorAll(".react-flow__minimap-node")).toHaveLength(3);
  });

  it("marks the selected node", () => {
    setup({ selectedId: "a" });

    expect(screen.getByText("Cell").closest(".react-flow__node")).toHaveClass("selected");
  });
});
