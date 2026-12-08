import type { AtlasMode } from "./mapMode";

/** Credits follow the displayed base map and terrain state. */
export function MapCredits({ mode, relief = false, brief = false }: {
  mode: AtlasMode;
  roadsReady?: boolean;
  relief?: boolean;
  brief?: boolean;
}) {
  if (brief) return mode === "satellite" ? <p><a href="https://s2maps.eu/" target="_blank" rel="noreferrer">EOX Sentinel-2 cloudless</a></p>
    : mode === "topographic" ? <p><a href="https://opentopomap.org/about" target="_blank" rel="noreferrer">OpenTopoMap</a> · © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap</a></p>
    : <p>© <a href="https://openmaptiles.org/" target="_blank" rel="noreferrer">OpenMapTiles</a> © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap</a></p>;
  return <>
    {mode === "satellite" ? <p><a href="https://s2maps.eu/" target="_blank" rel="noreferrer">EOX Sentinel-2 cloudless</a> · Modified Copernicus Sentinel data 2016–17</p>
      : mode === "topographic" ? <p><a href="https://opentopomap.org/about" target="_blank" rel="noreferrer">OpenTopoMap</a> · © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a> / SRTM · <a href="https://creativecommons.org/licenses/by-sa/3.0/" target="_blank" rel="noreferrer">CC BY-SA</a></p>
      : <p>© <a href="https://openmaptiles.org/" target="_blank" rel="noreferrer">OpenMapTiles</a> · © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a></p>}
    {relief && <p>Elevation: <a href="https://registry.opendata.aws/terrain-tiles/" target="_blank" rel="noreferrer">Terrain Tiles on AWS</a> (Mapzen; SRTM, GMTED2010, ETOPO1 and others)</p>}
    <p>Low zoom: <a href="https://www.naturalearthdata.com/" target="_blank" rel="noreferrer">Natural Earth</a></p>
    <p>Map labels: <a href="https://notofonts.github.io/" target="_blank" rel="noreferrer">Noto Sans</a> (© The Noto Project Authors, <a href="/fonts/OFL.txt" target="_blank" rel="noreferrer license">SIL Open Font Licence 1.1</a>)</p>
  </>;
}
