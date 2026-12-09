/**
 * Compact embedded MapLibre route mini-map for Record Dossiers.
 * Plots numbered provenance stops and directed trajectory arcs inline
 * inside the Locations section without leaving the dossier.
 */
import maplibregl, { type Map as MapLibreMap } from "maplibre-gl";
import { useEffect, useMemo, useRef, useState } from "react";
import type { WorkStop } from "../provenanceWorks";
import { placeUrl } from "./placesModel";
import { navigateTo } from "./router";

const STYLE = "https://tiles.openfreemap.org/styles/positron";

interface MappedStop {
  n: number;
  id: string;
  name: string;
  lat: number;
  lon: number;
  date: string;
  words: string;
}

export default function DossierMiniMap({ stops }: { stops: WorkStop[] }) {
  const mapped = useMemo<MappedStop[]>(() => {
    const out: MappedStop[] = [];
    const byCoord = new Map<string, MappedStop>();
    for (const s of stops) {
      const p = s.place;
      const lat = p?.lat;
      const lon = p?.lon;
      if (typeof lat === "number" && typeof lon === "number" && Number.isFinite(lat) && Number.isFinite(lon)) {
        const row = s.rows?.[0];
        const coordKey = `${lat.toFixed(3)},${lon.toFixed(3)}`;
        const existing = byCoord.get(coordKey);
        if (existing) continue;
        const stop: MappedStop = {
          n: out.length + 1,
          id: p?.id || "",
          name: p?.name || row?.written || row?.words || "Recorded place",
          lat,
          lon,
          date: row?.date_words || "undated",
          words: row?.words || row?.written || "",
        };
        byCoord.set(coordKey, stop);
        out.push(stop);
      }
    }
    return out;
  }, [stops]);

  const box = useRef<HTMLDivElement | null>(null);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!box.current || mapped.length === 0) return;
    let m: MapLibreMap;
    try {
      m = new maplibregl.Map({
        container: box.current,
        style: STYLE,
        center: [mapped[0].lon, mapped[0].lat],
        zoom: 4.5,
        minZoom: 1.5,
        maxZoom: 13,
        dragRotate: false,
        pitchWithRotate: false,
        attributionControl: { compact: true },
      });
    } catch {
      setFailed(true);
      return;
    }

    m.touchZoomRotate.disableRotation();
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    const tip = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 12, className: "pv-map-tip" });
    const late = window.setTimeout(() => {
      if (!m.isStyleLoaded()) setFailed(true);
    }, 10000);

    m.on("load", () => {
      const pointFeatures = mapped.map(s => ({
        type: "Feature" as const,
        geometry: { type: "Point" as const, coordinates: [s.lon, s.lat] },
        properties: { n: String(s.n), id: s.id, name: s.name, date: s.date, words: s.words },
      }));

      const lineCoords: [number, number][] = [];
      for (const s of mapped) {
        const prev = lineCoords[lineCoords.length - 1];
        if (!prev || prev[0] !== s.lon || prev[1] !== s.lat) {
          lineCoords.push([s.lon, s.lat]);
        }
      }

      if (lineCoords.length >= 2) {
        m.addSource("pv-dossier-route", {
          type: "geojson",
          data: {
            type: "FeatureCollection",
            features: [{
              type: "Feature",
              geometry: { type: "LineString", coordinates: lineCoords },
              properties: {},
            }],
          },
        });
        m.addLayer({
          id: "pv-dossier-route-line",
          type: "line",
          source: "pv-dossier-route",
          paint: {
            "line-color": "#936c33",
            "line-width": 2.2,
            "line-opacity": 0.8,
            "line-dasharray": [2.5, 1.5],
          },
        });
      }

      m.addSource("pv-dossier-stops", {
        type: "geojson",
        data: { type: "FeatureCollection", features: pointFeatures },
      });
      m.addLayer({
        id: "pv-dossier-stop-dots",
        type: "circle",
        source: "pv-dossier-stops",
        paint: {
          "circle-radius": 11,
          "circle-color": "#1c1917",
          "circle-stroke-color": "#fdfcf9",
          "circle-stroke-width": 2,
        },
      });
      m.addLayer({
        id: "pv-dossier-stop-nums",
        type: "symbol",
        source: "pv-dossier-stops",
        layout: {
          "text-field": ["get", "n"],
          "text-font": ["Noto Sans Bold"],
          "text-size": 11,
          "text-allow-overlap": true,
        },
        paint: { "text-color": "#ffffff" },
      });

      m.on("mousemove", "pv-dossier-stop-dots", e => {
        const f = e.features?.[0];
        if (!f) return;
        const p = f.properties as { n: string; id: string; name: string; date: string; words: string };
        m.getCanvas().style.cursor = p.id ? "pointer" : "";
        const node = document.createElement("div");
        const titleEl = document.createElement("b");
        titleEl.textContent = `${p.n}. ${p.name}`;
        const subEl = document.createElement("span");
        subEl.textContent = [p.date, p.words ? `“${p.words}”` : ""].filter(Boolean).join(" · ");
        node.append(titleEl, subEl);
        tip.setLngLat((f.geometry as unknown as { coordinates: [number, number] }).coordinates).setDOMContent(node).addTo(m);
      });
      m.on("mouseleave", "pv-dossier-stop-dots", () => {
        m.getCanvas().style.cursor = "";
        tip.remove();
      });
      m.on("click", "pv-dossier-stop-dots", e => {
        const f = e.features?.[0];
        const p = f?.properties as { id?: string } | undefined;
        if (p?.id) navigateTo(placeUrl(p.id));
      });

      if (lineCoords.length >= 2) {
        const lons = lineCoords.map(c => c[0]);
        const lats = lineCoords.map(c => c[1]);
        m.fitBounds(
          [[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]],
          { padding: 48, maxZoom: 8.5, duration: 0 },
        );
      } else {
        m.jumpTo({ center: [mapped[0].lon, mapped[0].lat], zoom: 6.5 });
      }

      clearTimeout(late);
      setFailed(false);
      setReady(true);
    });

    const resize = new ResizeObserver(() => m.resize());
    resize.observe(box.current);
    return () => {
      clearTimeout(late);
      resize.disconnect();
      tip.remove();
      m.remove();
      setReady(false);
    };
  }, [mapped]);

  if (mapped.length === 0) return null;

  return (
    <div className="pv-minimap" role="region" aria-label="Documented route map">
      <div ref={box} className="pv-minimap-canvas" />
      {failed && <p className="pv-map-note" role="alert">Map tiles could not load. Every recorded location is listed below.</p>}
      {!failed && !ready && <p className="pv-map-note" role="status">Loading route map…</p>}
    </div>
  );
}
