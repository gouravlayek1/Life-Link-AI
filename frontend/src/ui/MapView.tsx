import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useRef } from "react";
import { rankMap } from "../lib/derive";
import { SEVERITY_LABEL } from "../lib/format";
import { getState, setState, useStore } from "../lib/store";

type Entry = { marker: L.Marker; html: string };

interface Spec {
  id: string;
  pos: [number, number];
  html: string;
  size: [number, number];
  anchor?: [number, number];
  tip: string;
  z?: number;
}

/** Create, move and remove markers in place so ambulances glide instead of flickering. */
function syncMarkers(
  layer: L.LayerGroup,
  store: Map<string, Entry>,
  specs: Spec[],
  onClick: (id: string) => void,
): void {
  const seen = new Set<string>();
  for (const s of specs) {
    seen.add(s.id);
    const cur = store.get(s.id);
    if (!cur) {
      const marker = L.marker(s.pos, {
        icon: L.divIcon({ className: "pin-wrap", html: s.html, iconSize: s.size, iconAnchor: s.anchor ?? [s.size[0] / 2, s.size[1] / 2] }),
        zIndexOffset: s.z ?? 0,
        keyboard: true,
        title: s.tip,
      });
      marker.on("click", () => onClick(s.id));
      marker.addTo(layer);
      store.set(s.id, { marker, html: s.html });
    } else {
      cur.marker.setLatLng(s.pos);
      if (cur.html !== s.html) {
        cur.marker.setIcon(L.divIcon({ className: "pin-wrap", html: s.html, iconSize: s.size, iconAnchor: s.anchor ?? [s.size[0] / 2, s.size[1] / 2] }));
        cur.html = s.html;
      }
      cur.marker.options.title = s.tip;
      cur.marker.setZIndexOffset(s.z ?? 0);
    }
  }
  for (const [id, e] of store) {
    if (!seen.has(id)) {
      layer.removeLayer(e.marker);
      store.delete(id);
    }
  }
}

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]!));

export function MapView({ onPick }: { onPick?: (id: string) => void }) {
  const config = useStore((s) => s.config);
  const snap = useStore((s) => s.snap);
  const selectedId = useStore((s) => s.selectedId);
  const host = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layers = useRef<{
    inc: L.LayerGroup; unit: L.LayerGroup; hosp: L.LayerGroup; line: L.LayerGroup;
    incM: Map<string, Entry>; unitM: Map<string, Entry>; hospM: Map<string, Entry>;
  } | null>(null);

  // Create the map once the city is known.
  useEffect(() => {
    if (!config || !host.current || map.current) return;
    const m = L.map(host.current, { zoomControl: true, attributionControl: true, zoomSnap: 0.5 })
      .setView([config.city.lat, config.city.lon], config.city.zoom);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(m);
    layers.current = {
      line: L.layerGroup().addTo(m), hosp: L.layerGroup().addTo(m),
      unit: L.layerGroup().addTo(m), inc: L.layerGroup().addTo(m),
      incM: new Map(), unitM: new Map(), hospM: new Map(),
    };
    map.current = m;
    return () => { m.remove(); map.current = null; layers.current = null; };
  }, [config]);

  // Redraw on every snapshot.
  useEffect(() => {
    const L_ = layers.current;
    if (!snap || !L_) return;
    const pick = (id: string) => { setState({ selectedId: id }); onPick?.(id); };
    const ranks = rankMap(snap.plan);
    const byInc = new Map(snap.incidents.map((i) => [i.id, i]));

    syncMarkers(L_.hosp, L_.hospM, snap.hospitals.map((h) => ({
      id: h.id, pos: [h.lat, h.lon], size: [34, 34],
      html: `<div class="m-hosp${h.diversion ? " m-div" : ""}">H<small>${h.er_beds_free}</small></div>`,
      tip: `${h.name}: tier ${h.trauma_tier}, ${h.er_beds_free}/${h.er_beds_total} free beds${h.diversion ? ", on diversion" : ""}`,
    })), () => {});

    syncMarkers(L_.unit, L_.unitM, snap.ambulances.map((u) => ({
      id: u.id, pos: [u.lat, u.lon], size: [30, 22], anchor: [3, -4],
      html: `<div class="m-unit m-${u.status}">${esc(u.id)}</div>`,
      tip: `${u.callsign} (${u.type.toUpperCase()}), ${u.status.replace("_", " ")}`, z: 200,
    })), () => {});

    const incidents = snap.incidents.filter((i) => i.status !== "cancelled");
    syncMarkers(L_.inc, L_.incM, incidents.map((i) => {
      const done = i.status === "closed";
      const label = i.status === "awaiting_review" ? String(ranks[i.id] ?? "") : "";
      return {
        id: i.id, pos: [i.lat, i.lon] as [number, number], size: [36, 36] as [number, number],
        html: `<div class="m-inc m-${i.triage.level}${done ? " m-done" : ""}${i.id === selectedId ? " m-sel" : ""}${i.status === "pending_confirmation" ? " m-wait" : ""}">${label}</div>`,
        tip: `${i.title}. ${SEVERITY_LABEL[i.triage.level]} severity`, z: done ? 100 : 400 + (100 - (ranks[i.id] ?? 50)),
      };
    }), pick);

    L_.line.clearLayers();
    const style = { interactive: false as const, weight: 2 };
    for (const a of snap.plan.assignments) {
      const u = snap.ambulances.find((x) => x.id === a.ambulance_id);
      const i = byInc.get(a.incident_id);
      if (u && i) L.polyline([[u.lat, u.lon], [i.lat, i.lon]], { ...style, color: "#5B6672", dashArray: "2 7", opacity: 0.9 }).addTo(L_.line);
    }
    for (const i of incidents) {
      const u = i.assigned_unit_id ? snap.ambulances.find((x) => x.id === i.assigned_unit_id) : undefined;
      const h = i.hospital_id ? snap.hospitals.find((x) => x.id === i.hospital_id) : undefined;
      if (!u) continue;
      if (i.status === "dispatched") L.polyline([[u.lat, u.lon], [i.lat, i.lon]], { ...style, color: "#17212B" }).addTo(L_.line);
      if (h && i.status === "transporting") L.polyline([[u.lat, u.lon], [h.lat, h.lon]], { ...style, color: "#1F6F54" }).addTo(L_.line);
      if (h && i.status === "dispatched") L.polyline([[i.lat, i.lon], [h.lat, h.lon]], { ...style, color: "#1F6F54", dashArray: "6 8", opacity: 0.6 }).addTo(L_.line);
    }
  }, [snap, selectedId, onPick]);

  // Move to an incident when it is selected.
  useEffect(() => {
    const m = map.current;
    const inc = getState().snap?.incidents.find((i) => i.id === selectedId);
    if (!m || !inc) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    m.flyTo([inc.lat, inc.lon], Math.max(m.getZoom(), 14), { animate: !reduce, duration: 0.6 });
  }, [selectedId]);

  return (
    <div className="map-wrap">
      <div ref={host} className="map" role="application" aria-label="Map of incidents, ambulances and hospitals" />
      <ul className="legend" aria-label="Map key">
        <li><span className="k k-inc" />Incident, numbered by priority</li>
        <li><span className="k k-unit" />Ambulance</li>
        <li><span className="k k-hosp" />Hospital, free beds</li>
      </ul>
    </div>
  );
}
