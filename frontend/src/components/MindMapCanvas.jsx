import { useEffect, useMemo, useRef } from "react";
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  Controls,
  MiniMap,
  Panel,
  useReactFlow,
  useStore,
} from "@xyflow/react";
import { LocateFixed } from "lucide-react";
import "@xyflow/react/dist/style.css";

import ConceptNode from "./ConceptNode";
import FloatingEdge from "./FloatingEdge";
import { computeLayout } from "../utils/graphLayout";
import { graphSignature, toFlowElements } from "../utils/knowledgeGraph";
import {
  MAX_ZOOM,
  OPEN_MAX_ZOOM,
  READABLE_ZOOM,
  keyPanDelta,
  layoutBounds,
  minZoomFor,
  translateExtentFor,
  zoomPercent,
} from "../utils/mindMapView";

import "./MindMapCanvas.css";

// Defined once, outside the component, so React Flow does not rebuild them.
const nodeTypes = { concept: ConceptNode };
const edgeTypes = { floating: FloatingEdge };

const miniMapColor = (node) => node.data?.color || "#D8D2C2";

const zoomSelector = (state) => state.transform[2];

// Shows how far in the student is, and puts the map back in a readable,
// centred view. (The Controls' "Fit view" button shows the whole map.)
function ViewStatus({ onReset }) {
  const zoom = useStore(zoomSelector);

  return (
    <Panel position="top-left" className="mindmap-viewstatus">
      <span className="mindmap-zoom" aria-live="off" title="Current zoom">
        {zoomPercent(zoom)}
      </span>
      <button
        type="button"
        className="mindmap-reset"
        onClick={onReset}
        title="Reset view: centre the map at a readable size"
      >
        <LocateFixed size={14} aria-hidden="true" />
        <span>Reset view</span>
      </button>
    </Panel>
  );
}

function Canvas({ graph, selectedId, focusTick, onSelect }) {
  const reactFlow = useReactFlow();
  const handledFocus = useRef(0);

  // `graph` keeps the same identity until its content changes, so the
  // layout is computed once per real change (never on a plain re-poll).
  const layout = useMemo(
    () => computeLayout(graph.nodes, graph.edges),
    [graph]
  );

  // How big the map is decides how far out the student may zoom and how far
  // the camera may travel.
  const bounds = useMemo(() => layoutBounds(layout), [layout]);
  const minZoom = useMemo(() => minZoomFor(bounds), [bounds]);
  const translateExtent = useMemo(() => translateExtentFor(bounds), [bounds]);

  // The opening view and "Reset view": the whole map if it is readable that
  // way, otherwise centred at a readable zoom instead of an unreadable speck.
  const readableView = useMemo(
    () => ({ padding: 0.15, minZoom: READABLE_ZOOM, maxZoom: OPEN_MAX_ZOOM }),
    []
  );
  // The "Fit view" control: everything, however small that makes it.
  const fitAllView = useMemo(
    () => ({ padding: 0.08, minZoom, maxZoom: OPEN_MAX_ZOOM, duration: 300 }),
    [minZoom]
  );

  const resetView = () => reactFlow.fitView({ ...readableView, duration: 300 });

  // Arrow keys pan, + / - zoom, 0 resets (while the map has focus).
  const onKeyDown = (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(event.target?.tagName)) return;

    const delta = keyPanDelta(event.key, event.shiftKey);
    if (delta) {
      event.preventDefault();
      const { x, y, zoom } = reactFlow.getViewport();
      reactFlow.setViewport({ x: x + delta.x, y: y + delta.y, zoom }, { duration: 120 });
    } else if (event.key === "+" || event.key === "=") {
      event.preventDefault();
      reactFlow.zoomIn({ duration: 150 });
    } else if (event.key === "-" || event.key === "_") {
      event.preventDefault();
      reactFlow.zoomOut({ duration: 150 });
    } else if (event.key === "0") {
      event.preventDefault();
      resetView();
    }
  };

  const { nodes, edges } = useMemo(
    () => toFlowElements(graph, layout, selectedId),
    [graph, layout, selectedId]
  );

  // Selecting a concept from the details list brings it into view. Clicking
  // a node on the canvas does not move the camera.
  useEffect(() => {
    if (!focusTick || focusTick === handledFocus.current) return;
    handledFocus.current = focusTick;

    const position = layout.positions.get(selectedId);
    const size = layout.info.get(selectedId);
    if (!position || !size) return;

    reactFlow.setCenter(
      position.x + size.width / 2,
      position.y + size.height / 2,
      { zoom: Math.max(reactFlow.getZoom(), 1), duration: 400 }
    );
  }, [focusTick, selectedId, layout, reactFlow]);

  return (
    <ReactFlow
      // A different set of concepts is a different picture: refit the view.
      key={graphSignature(graph)}
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      edgeTypes={edgeTypes}
      onNodeClick={(_, node) => onSelect(node.id)}
      onPaneClick={() => onSelect(null)}
      nodesDraggable={false}
      nodesConnectable={false}
      edgesFocusable={false}
      elementsSelectable
      minZoom={minZoom}
      maxZoom={MAX_ZOOM}
      translateExtent={translateExtent}
      // Scrolling (wheel or two-finger trackpad) moves the view up, down, left
      // and right. Zoom with Ctrl/Cmd + scroll, a pinch, or the +/- buttons.
      panOnScroll
      zoomOnScroll={false}
      panOnDrag
      fitView
      fitViewOptions={readableView}
      onKeyDown={onKeyDown}
      tabIndex={0}
      onlyRenderVisibleElements={nodes.length > 150}
      aria-label="Mind map. Drag or scroll to move around, Ctrl or Cmd with scroll, or pinch, to zoom. Arrow keys pan, plus and minus zoom, 0 resets the view. Select a concept for details."
    >
      <Background gap={24} size={1.5} />
      <Controls
        showInteractive={false}
        position="bottom-left"
        fitViewOptions={fitAllView}
      />
      <ViewStatus onReset={resetView} />
      <MiniMap
        pannable
        zoomable
        nodeColor={miniMapColor}
        nodeStrokeWidth={2}
        className="mindmap-minimap"
      />
    </ReactFlow>
  );
}

/**
 * The interactive graph. Loaded lazily (see MindMapPanel) so React Flow
 * only downloads when the Mind Map tab is first opened.
 */
function MindMapCanvas(props) {
  return (
    <div className="mindmap-canvas">
      <ReactFlowProvider>
        <Canvas {...props} />
      </ReactFlowProvider>
    </div>
  );
}

export default MindMapCanvas;
