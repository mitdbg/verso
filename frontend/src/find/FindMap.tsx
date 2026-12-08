/**
 * The places of a Find result on a map. It draws what it is given and reports a place picked or pointed at; the
 * question, the counts and the list beside it belong to Find.
 */
import maplibregl, { type GeoJSONSource, type Map as MapLibreMap } from "maplibre-gl";
import { useEffect, useRef, useState } from "react";
import { fitOf, type MapMark } from "./mapModel";

/** A plain light basemap, so the marks carry the colour. */
const STYLE = "https://tiles.openfreemap.org/styles/positron";
const SOURCE = "pv-places", LIT = "pv-lit";
const ACCENT = "#2f6fde", ACCENT_DEEP = "#164a9a";

function collection(marks: MapMark[]) {
  return { type: "FeatureCollection" as const, features: marks.map(m => ({ type: "Feature" as const, id: m.n, geometry: { type: "Point" as const, coordinates: [m.lon, m.lat] },
    properties: { id: m.id, name: m.name, works: m.works, note: m.note } })) };
}

export default function FindMap({ marks, chosen, pointed, fitKey, settled, onPick, onPoint }: {
  /** The marks are those of the question asked now, not of the one before it still on screen. */ settled: boolean;
  marks: MapMark[]; /** The place the list is narrowed to. */ chosen: string; /** The place pointed at in the list beside the map. */ pointed: string;
  /** Changes when the question changes: the map then moves to hold every mark. */ fitKey: string;
  onPick: (id: string) => void; onPoint: (id: string) => void;
}) {
  const box = useRef<HTMLDivElement | null>(null);
  const map = useRef<MapLibreMap | null>(null);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  const handlers = useRef({ onPick, onPoint }); handlers.current = { onPick, onPoint };
  const marksRef = useRef(marks); marksRef.current = marks;

  useEffect(() => {
    if (!box.current) return;
    let m: MapLibreMap;
    try {
      m = new maplibregl.Map({ container: box.current, style: STYLE, center: [9, 49], zoom: 3.6, minZoom: 1.5, maxZoom: 14, dragRotate: false, pitchWithRotate: false, attributionControl: { compact: true } });
    } catch { setFailed(true); return; }
    map.current = m;
    m.touchZoomRotate.disableRotation();
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    const tip = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 12, className: "pv-map-tip" });
    // No style after a while means the map's host did not answer: say so, since the list beside it is still whole.
    const late = setTimeout(() => { if (!m.isStyleLoaded()) setFailed(true); }, 12000);
    m.on("load", () => {
      // Places that would overlap at this zoom are drawn as one mark with their works added up; zooming in parts them.
      m.addSource(SOURCE, { type: "geojson", data: collection(marksRef.current), cluster: true, clusterRadius: 38, clusterMaxZoom: 9, clusterProperties: { works: ["+", ["get", "works"]] } });
      m.addSource(LIT, { type: "geojson", data: collection([]) });
      const size = ["interpolate", ["linear"], ["sqrt", ["get", "works"]], 1, 7, 10, 11, 40, 16, 120, 24, 260, 34] as unknown as number;
      const short = ["case", [">=", ["get", "works"], 10000], ["concat", ["to-string", ["floor", ["/", ["get", "works"], 1000]]], "k"],
        [">=", ["get", "works"], 1000], ["concat", ["to-string", ["/", ["floor", ["/", ["get", "works"], 100]], 10]], "k"], ["to-string", ["get", "works"]]] as unknown as string;
      m.addLayer({ id: "pv-marks", type: "circle", source: SOURCE, layout: { "circle-sort-key": ["-", 0, ["get", "works"]] },
        paint: { "circle-radius": size, "circle-color": ACCENT, "circle-opacity": 0.86, "circle-stroke-color": "#ffffff", "circle-stroke-width": 2 } });
      m.addLayer({ id: "pv-mark-counts", type: "symbol", source: SOURCE, filter: [">=", ["get", "works"], 40],
        layout: { "text-field": short, "text-font": ["Noto Sans Bold"], "text-size": 11, "text-allow-overlap": false, "symbol-sort-key": ["-", 0, ["get", "works"]] }, paint: { "text-color": "#ffffff" } });
      // The place chosen and the place pointed at: a ring and the name, over everything, whether or not the place is drawn inside a larger mark.
      m.addLayer({ id: "pv-lit", type: "circle", source: LIT, paint: { "circle-radius": ["+", size, 3] as unknown as number, "circle-color": ACCENT_DEEP, "circle-opacity": 0.25, "circle-stroke-color": ACCENT_DEEP, "circle-stroke-width": 2 } });
      m.addLayer({ id: "pv-lit-names", type: "symbol", source: LIT,
        layout: { "text-field": ["get", "name"], "text-font": ["Noto Sans Bold"], "text-size": 12.5, "text-anchor": "top", "text-offset": [0, 1.4], "text-allow-overlap": true, "text-max-width": 12 },
        paint: { "text-color": "#14181d", "text-halo-color": "#ffffff", "text-halo-width": 2 } });
      m.on("mousemove", "pv-marks", e => {
        const f = e.features?.[0];
        if (!f) return;
        m.getCanvas().style.cursor = "pointer";
        const p = f.properties as { id?: string; name?: string; works: number; note?: string; point_count?: number };
        handlers.current.onPoint(p.id || "");
        const node = document.createElement("div");
        const name = document.createElement("b"); name.textContent = p.name || `${Number(p.point_count).toLocaleString("en-US")} places`;
        const line = document.createElement("span"); line.textContent = [p.name ? p.note : "Zoom in to part them", `${Number(p.works).toLocaleString("en-US")} ${Number(p.works) === 1 ? "work" : "works"}`].filter(Boolean).join(" · ");
        node.append(name, line);
        tip.setLngLat((f.geometry as unknown as { coordinates: [number, number] }).coordinates).setDOMContent(node).addTo(m);
      });
      m.on("mouseleave", "pv-marks", () => { m.getCanvas().style.cursor = ""; tip.remove(); handlers.current.onPoint(""); });
      m.on("click", "pv-marks", e => {
        const f = e.features?.[0];
        const p = f?.properties as { id?: string; cluster_id?: number } | undefined;
        if (p?.id) { handlers.current.onPick(p.id); return; }
        if (!f || p?.cluster_id === undefined) return;
        const at = (f.geometry as unknown as { coordinates: [number, number] }).coordinates;
        void (m.getSource(SOURCE) as GeoJSONSource).getClusterExpansionZoom(p.cluster_id).then(zoom => m.easeTo({ center: at, zoom: Math.min(zoom + 0.3, 12), duration: 500 })).catch(() => undefined);
      });
      clearTimeout(late); setFailed(false); setReady(true);
    });
    const resize = new ResizeObserver(() => m.resize());
    resize.observe(box.current);
    return () => { clearTimeout(late); resize.disconnect(); tip.remove(); m.remove(); map.current = null; setReady(false); };
  }, []);

  // The marks follow the result.
  useEffect(() => {
    const m = map.current;
    if (!m || !ready) return;
    (m.getSource(SOURCE) as GeoJSONSource | undefined)?.setData(collection(marks));
  }, [marks, ready]);

  // A new question moves the map to hold its places; choosing one place moves to it.
  const fitted = useRef("");
  useEffect(() => {
    const m = map.current;
    if (!m || !ready || !settled || !marks.length || fitted.current === fitKey) return;
    fitted.current = fitKey;
    const fit = fitOf(marks);
    if (fit) m.fitBounds(fit, { padding: 56, maxZoom: 9, duration: 600 });
  }, [fitKey, marks, ready, settled]);
  // The map moves to a chosen place once, when that place's mark is known; later answers do not move it again.
  const movedTo = useRef("");
  useEffect(() => {
    if (!chosen) { movedTo.current = ""; return; }
    const m = map.current, at = marks.find(x => x.id === chosen);
    if (!m || !ready || !at || movedTo.current === chosen) return;
    movedTo.current = chosen;
    m.easeTo({ center: [at.lon, at.lat], zoom: Math.max(m.getZoom(), 6), duration: 600 });
  }, [chosen, marks, ready]);

  // The chosen place and the one pointed at in the list stand out.
  useEffect(() => {
    const m = map.current;
    if (!m || !ready) return;
    (m.getSource(LIT) as GeoJSONSource | undefined)?.setData(collection(marks.filter(x => x.id === chosen || x.id === pointed)));
  }, [chosen, pointed, marks, ready]);

  return <div className="pv-map" role="region" aria-label="Map of the places in this result">
    <div ref={box} className="pv-map-canvas" />
    {failed && <p className="pv-map-note" role="alert">The map could not be drawn. The list of places beside it is complete.</p>}
    {!failed && !ready && <p className="pv-map-note" role="status">Loading the map…</p>}
  </div>;
}
