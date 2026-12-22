# Heatmap Solutions for React + Leaflet + OSM (Next.js 16 / React 19 / leaflet 1.9.4 / react-leaflet 5)

_Research date: 2026-12-03. All versions/dates verified against npm/GitHub as of retrieval._

## Executive Summary
For a 20-200 point, review-count-weighted density heatmap over OSM/Esri raster tiles, **leaflet.heat v1.0.1** is the most robust, best-looking, SSR-safe, zero-API-key option. It is tiny (~1 dep, ~74 kB unpacked), actively maintained (rewritten by mourner, released Nov 2026), ships TypeScript types, and is a true ES module (`import { HeatLayer } from 'leaflet.heat'`). The "disappears when zoomed in" problem is inherent to pixel-radius heatmaps and is fixed by setting `maxZoom` to your actual viewing zoom, tuning `max`, and using `minOpacity` + a non-zero cold gradient stop. deck.gl is the GPU-grade alternative but is ~10x heavier and overkill for <=200 points; heatmap.js is effectively unmaintained; MapLibre is excellent but requires abandoning Leaflet.

---

## Key Findings

### 1. leaflet.heat - RECOMMENDED
- **npm:** `leaflet.heat` **v1.0.1** (published ~2026-11-13, "4 days ago"). BSD-2-Clause. ~310k weekly downloads. 1 runtime dep (`simpleheat`). ~74 kB unpacked. [Source #1][#2]
- **Correct modern usage (confirmed):** ES module, named export, `new` class - NOT `L.heatLayer`:
  ```js
  import { HeatLayer } from 'leaflet.heat';
  const heat = new HeatLayer([[lat, lng, intensity], ...], { radius: 25 }).addTo(map);
  ```
  `L.heatLayer(...)` only exists in the legacy plain-script build (`dist/leaflet-heat-global.js`) on Leaflet 1.x. TypeScript types are bundled (for Leaflet 2.0; for 1.9 you can also use `@types/leaflet.heat` v0.2.5). [Source #1][#2][#3]
- **react-leaflet 5 integration (useMap + new HeatLayer):**
  ```jsx
  'use client';
  import { useEffect, useRef } from 'react';
  import { useMap } from 'react-leaflet';
  import { HeatLayer } from 'leaflet.heat';

  function Heatmap({ points, options }) {
    const map = useMap();
    const layerRef = useRef(null);
    useEffect(() => {
      const layer = new HeatLayer(points, options).addTo(map);
      layerRef.current = layer;
      return () => { map.removeLayer(layer); };
    }, [map]);
    useEffect(() => {
      layerRef.current?.setLatLngs(points);
      layerRef.current?.setOptions(options);
    }, [points, options]);
    return null;
  }
  ```
- **Options:** `radius` (px, 25), `blur` (px, 15), `minOpacity` (0.05), `max` (1), `maxZoom` (map's maxZoom), `gradient` (e.g. `{0.4:'blue',0.65:'lime',1:'red'}`), `pane` ('overlayPane'). Methods: `setLatLngs`, `addLatLng`, `setOptions`, `redraw`, `getBounds`. [Source #1][#4]
- **Gotchas:** (a) `blur >= radius` or radius > ~80 triggers a rendering artifact (old bundled simpleheat bug) - workaround: import simpleheat >=0.3.0 after leaflet.heat, or keep `blur < radius` and radius <= ~75 [Source #5]. (b) The disappearing-when-zoomed behavior (see section 6). (c) SSR: leaflet touches `window` on import -> must be client-only via `next/dynamic { ssr:false }` [Source #6][#7].

### 2. heatmap.js (patrick Wied) + leaflet-heatmap plugin - NOT recommended
- **npm:** `heatmap.js` v2.0.5 (last release ~2021, "minor bug fixes"); `leaflet-heatmap` v1.0.0 (published 2016, last updated 2022). ~3.5k weekly. Maintainer self-describes as "one person with very little time"; 164 open issues. [Source #8][#9][#10]
- **Usage:** `new HeatmapOverlay(cfg)` then `heatmapLayer.setData({max, data:[{lat,lng,count}]})`; add to map `layers:[baseLayer, heatmapLayer]`.
- **Key options:** `scaleRadius` (bool - radius in map units vs pixels), `radius` (15), `useLocalExtrema` (bool - always keeps a red spot in current viewport), `maxOpacity` (0.8), `latField/lngField/valueField`.
- **Gotchas:** canvas-height errors (radius must be >=1 at zoom 0); `scaleRadius:true` causes the zoom-disappear behavior people complain about; abandoned plugin, not ESM-friendly, poor SSR story. Multiple users report switching to leaflet.heat instead. [Source #11]

### 3. deck.gl HeatmapLayer / ScreenGridLayer - GPU-grade, heavy
- **npm:** `deck.gl` **v9.2** (2025-10-07) or modular `@deck.gl/core @deck.gl/layers @deck.gl/aggregation-layers`. v9.1 (Jan 2025) restored GPU aggregation. [Source #12][#13]
- **Bundle:** Deck+Layer baseline **504.9 kB min / 146.8 kB gzip**; WebGL-only build 493.6/144.5 kB. Aggregation layers add incrementally on top of core. Tree-shakeable ESM; `visgl:webgl-only` export condition trims WebGPU code. [Source #12]
- **Standalone with Leaflet (overlaid):** use `@deck.gl/leaflet` `LeafletLayer` added via `map.addLayer(deckLayer)` - Leaflet stays root, deck canvas overlays, cameras sync. No React required. React users typically use `DeckGL` + `react-map-gl`/MapLibre instead. [Source #14][#15]
- **HeatmapLayer options:** `radiusPixels` (30), `colorRange` (Colorbrewer YlOrRd), `intensity` (1), `threshold` (0.05), `colorDomain` `[min,max]` (fix this for a stable legend), `aggregation` 'SUM'|'MEAN', `getPosition`, `getWeight`, `weightsTextureSize` (2048; 512 is ~10x faster but pixelated), `debounceTimeout` (500ms). [Source #16]
- **Gotchas:** GPU float-texture limitation on iOS Safari -> 8-bit fallback, weights must be integers <=255 per pixel. Heavy for <=200 points. SSR still needs `ssr:false` dynamic import. WebGL2 required for interleaved. [Source #16][#15]

### 4. Custom canvas (density field + 256-step palette) - viable, DIY
- No dependency; full control. Draw radial-gradient blobs per point into an offscreen canvas at low res, read pixels, map accumulated alpha -> 256-entry palette.
- **Settings that keep density visible at all zooms:** radius/blur in **pixels** (constant screen size) is simplest and matches leaflet.heat; to make blobs cover a constant *ground* area instead, convert meters->pixels per zoom: `metersPerPixel = 40075016.686 * |cos(lat*pi/180)| / 2^(zoom+8)`, `radiusPx = radiusMeters / metersPerPixel`, and **double the radius each zoom level** (Azure Maps "consistent zoomable heatmap" pattern). Cap accumulated intensity with a fixed `max`; apply `minOpacity` floor; use a gradient whose 0-stop is a low-alpha cold color so sparse areas fade rather than vanish. [Source #17][#18]
- **Gotcha:** you re-implement clustering/perf yourself; more code to maintain and test.

### 5. Newer 2024-2026 alternatives
- **MapLibre GL JS v6.16.0** native `heatmap` layer - GPU, first-class, but means **replacing Leaflet** with MapLibre (OSM raster tiles work via a `raster` source, so you can keep Esri/OSM imagery). Paint props: `heatmap-radius` (px, 30, supports zoom `interpolate`), `heatmap-weight` (per-feature, data-driven), `heatmap-intensity` (global, zoom-driven), `heatmap-color` (`interpolate` on `heatmap-density` 0-1), `heatmap-opacity`. Standard recipe: radius `['interpolate',['linear'],['zoom'],0,2, 9,20]`, intensity `0->1 ... 9->3`, color ramp starting `rgba(...,0)`. React via `react-map-gl`/`react-maplibre`. [Source #19][#20][#21]
- **leaflet.heat v1.0.0/1.0.1** (Nov 2026) - the mourner rewrite IS the current "new" option; same package, now ESM + TS.
- **react-leaflet heat wrappers** - `react-leaflet-heatmap-layer` v1.0.4 is **6 years old** (2019) and wraps heatmap.js; not recommended. No well-maintained modern react-leaflet heat wrapper exists; the useMap + `new HeatLayer` pattern above is current best practice. [Source #22]

---

## Comparison Table

| Option | Package / Version | Size | Maintained | SSR / Turbopack | Zoom-in disappear fix | Best for |
|---|---|---|---|---|---|---|
| **leaflet.heat** (star) | `leaflet.heat@1.0.1` | ~74 kB unpacked, 1 dep | Active (Nov 2026) | yes with `dynamic ssr:false` | `maxZoom`=view zoom, tune `max`, `minOpacity`, gradient | **20-200 pts, recommended** |
| heatmap.js + plugin | `heatmap.js@2.0.5` + `leaflet-heatmap@1.0.0` | ~200 kB+ | Stale (2016/2021) | poor, `ssr:false` | `scaleRadius:false`, `useLocalExtrema` | Legacy only |
| deck.gl HeatmapLayer | `deck.gl@9.2` / `@deck.gl/aggregation-layers` | 505 kB / 147 kB gz (core) | Active | `ssr:false`, WebGL2 | `colorDomain` fixed, `radiusPixels`, `threshold` | 10k+ pts, GPU |
| Custom canvas | none | ~3-5 kB own code | you own it | `ssr:false` | meters->px radius, double/zoom, fixed max | Full control / no deps |
| MapLibre heatmap | `maplibre-gl@6.16.0` | ~800 kB | Active | `ssr:false` (not Leaflet) | zoom `interpolate` radius+intensity, color ramp | Replacing Leaflet |

---

## 6. WHY heatmaps disappear when you zoom in (root cause + fixes)

**Root cause (leaflet.heat specifically):** radius/blur are in **screen pixels** and stay constant as you zoom. The layer merges points into grid cells of `(radius+blur)/2` px and **sums** their intensities; `max` is compared against that sum. When zoomed out, many points fall in one cell -> large sum -> hot color. When you zoom **in**, those points spread apart beyond the fixed pixel radius -> each cell holds fewer points -> the sum drops -> color slides to the cold (blue) end and fades. Additionally, leaflet.heat scales each point by `v = 1 / 2^(maxZoom - zoom)` (clamped): below `maxZoom` intensity halves per level; at/above `maxZoom`, `v=1`. If `maxZoom` defaults to the map max (e.g. 18) but you view at 12, points are dimmed to ~1/64 and look faint. [Source #1][#4][#23]

**Standard fixes:**
1. **Set `maxZoom` to the zoom you actually present at** (e.g. 11-13). Points then reach full intensity there and the layer stops over-fading. [Source #4][#23]
2. **Lower `max`** so a realistic cell-sum reaches red (with 20-200 pts, `max` is small, not 1). [Source #23]
3. **Zoom-dependent radius:** increase `radius` as zoom increases (or use a meters-based radius that converts to more pixels at higher zoom / doubles per level) so blobs keep overlapping. [Source #17][#18]
4. **`minOpacity` (0.3-0.6)** keeps a faint floor so sparse zoomed-in areas do not go fully transparent. [Source #1]
5. **Gradient with a non-zero cold stop** (start at a low-alpha blue, not transparent) so low density reads as "cool" not "gone." [Source #19]
6. **heatmap.js:** `useLocalExtrema:true` guarantees a red spot in current viewport; `scaleRadius:false` for constant px. [Source #9]
7. **deck.gl:** pass an explicit `colorDomain` so colors are viewport-independent (otherwise max auto-scales to viewport and colors shift). [Source #16]

---

## 7. RECOMMENDATION + exact config

**Use leaflet.heat v1.0.1** via `useMap` + `new HeatLayer`, loaded client-only. For 20-200 points weighted by review count:

```jsx
// Heatmap.jsx  (client-only, loaded via next/dynamic { ssr:false })
import { useEffect, useRef } from 'react';
import { useMap } from 'react-leaflet';
import { HeatLayer } from 'leaflet.heat';

const OPTIONS = {
  radius: 35,          // px - blob size on screen
  blur: 20,            // px - keep blur < radius (avoids simpleheat artifact)
  maxZoom: 12,         // full intensity at city zoom -> no fade-out when zoomed in
  max: 0.6,            // cell-sum that maps to red (tune to your data)
  minOpacity: 0.35,    // faint floor so sparse areas stay visible
  gradient: { 0.2: '#2b6cff', 0.4: '#00d4ff', 0.6: '#7CFC00', 0.8: '#ffd000', 1: '#ff2d2d' },
};

export default function Heatmap({ businesses }) {
  const map = useMap();
  const ref = useRef(null);
  useEffect(() => {
    const maxRev = Math.max(...businesses.map(b => b.reviewCount), 1);
    const points = businesses.map(b => [b.lat, b.lng, b.reviewCount / maxRev]);
    const layer = new HeatLayer(points, OPTIONS).addTo(map);
    ref.current = layer;
    return () => { map.removeLayer(layer); ref.current = null; };
  }, [map, businesses]);
  return null;
}
```

Loader (Next.js 16 App Router):
```jsx
'use client';
import dynamic from 'next/dynamic';
const MapView = dynamic(() => import('./MapView'), {
  ssr: false,
  loading: () => <div style={{ height: 480 }} className="animate-pulse bg-slate-100" />,
});
```

Optional zoom-adaptive radius (keeps density visible at every zoom):
```js
map.on('zoomend', () => {
  const r = Math.min(60, 35 * Math.pow(1.3, map.getZoom() - 12)); // grows as you zoom in
  ref.current?.setOptions({ radius: r, blur: Math.round(r * 0.57) });
});
```

**Why this wins:** smallest footprint, zero API key, ESM + TS, actively maintained, SSR-safe with one `dynamic` wrapper, and the config directly neutralizes the zoom-disappear problem. Switch to **MapLibre** only if you are willing to drop Leaflet; use **deck.gl** only for 10k+ points or 3D.

---

## Sources
| # | Title | URL | Relevance |
|---|-------|-----|-----------|
| 1 | leaflet.heat - npm (v1.0.1) | https://www.npmjs.com/package/leaflet.heat | Primary: version, ESM usage, options |
| 2 | Leaflet/Leaflet.heat - GitHub README | https://github.com/Leaflet/Leaflet.heat | Primary: HeatLayer class, upgrade notes |
| 3 | @types/leaflet.heat | https://www.npmjs.com/package/@types/leaflet.heat | TS types for 1.9 |
| 4 | Leaflet.heat Configuration Options - DeepWiki | https://deepwiki.com/Leaflet/Leaflet.heat/3.2-configuration-options | Options table, maxZoom semantics |
| 5 | Issue #108 radius/blur artifact | https://github.com/Leaflet/Leaflet.heat/issues/108 | blur>=radius bug + simpleheat workaround |
| 6 | react-leaflet Next.js SSR window undefined #1152 | https://github.com/PaulLeCam/react-leaflet/issues/1152 | SSR fix (dynamic ssr:false) |
| 7 | Next.js lazy loading / ssr:false docs | https://nextjs.org/docs/app/guides/lazy-loading | Official SSR-skip pattern |
| 8 | pa7/heatmap.js releases | https://github.com/pa7/heatmap.js/releases | v2.0.5, maintenance status |
| 9 | heatmap.js Leaflet plugin docs | https://www.patrick-wied.at/static/heatmapjs/plugin-leaflet-layer.html | scaleRadius, useLocalExtrema |
| 10 | leaflet-heatmap - npm | https://www.npmjs.com/package/leaflet-heatmap | v1.0.0, 2016/2022 |
| 11 | Leafletjs heatmap SO thread | https://stackoverflow.com/questions/65023699/leafletjs-heatmap | Users switch to leaflet.heat |
| 12 | deck.gl Building Apps / bundle size | https://deck.gl/docs/developer-guide/building-apps | v9.4 sizes, tree-shaking |
| 13 | deck.gl What's New (v9.1/9.2) | https://deck.gl/docs/whats-new | GPU aggregation, dates |
| 14 | deck.gl Standalone | https://deck.gl/docs/get-started/using-standalone | @deck.gl/core, Leaflet overlay |
| 15 | deck.gl Base Maps (Leaflet overlaid) | https://deck.gl/docs/get-started/using-with-map | Leaflet integration mode |
| 16 | deck.gl HeatmapLayer API | https://deck.gl/docs/api-reference/aggregation-layers/heatmap-layer | Options + iOS limitation |
| 17 | Azure Maps consistent zoomable heatmap | https://learn.microsoft.com/en-us/azure/azure-maps/map-add-heat-map-layer | meters->px radius, double/zoom |
| 18 | kuzvac leaflet.heat fixed radius gist | https://gist.github.com/kuzvac/84145d079b7c67a7094c973007d2e6a4 | metersToPixels conversion |
| 19 | MapLibre create heatmap layer example | https://maplibre.org/maplibre-gl-js/docs/examples/create-a-heatmap-layer | v6.16.0, paint expressions |
| 20 | MapLibre Style Spec - layers | https://www.maplibre.org/maplibre-style-spec/layers | heatmap-* property reference |
| 21 | Geoapify MapLibre heatmap tutorial | https://www.geoapify.com/tutorial/js-heatmap-example-with-maplibre-gl | Full recipe |
| 22 | react-leaflet-heatmap-layer (npm) | https://www.npmjs.com/package/react-leaflet-heatmap-layer/v/1.0.4 | 6-yr-old wrapper, not recommended |
| 23 | Leaflet.heat #136 gradient disappears zoom | https://github.com/Leaflet/Leaflet.heat/issues/136 | Real-world zoom-disappear report |
| 24 | react-leaflet 5 review (React 19) | https://mrkeyoor.com/libs/react-leaflet/ | v5 browser-only, 49.8 kB gz |

## Conflicting Information
- leaflet.heat "latest": npm shows **1.0.1** (Nov 13 2026); some mirrors (npm.io) still cache 1.0.0. 1.0.1 is current.
- heatmap.js maintenance: repo README claims "actively developed," but release cadence (last 2021/2022) and maintainer's own disclaimer ("one person with very little time") indicate it is effectively stale.

## Confidence Notes
- leaflet.heat ESM `HeatLayer` usage and options: **high** (npm + GitHub primary, confirmed).
- "Disappears when zoomed" root cause (pixel radius + sum-vs-max + maxZoom `v` factor): **high** - derived from the actual `_redraw` source and issue #136.
- deck.gl bundle numbers: **high** (official deck.gl docs, v9.4.0-alpha.2 measurement).
- Exact `max: 0.6` / `radius: 35` values: **medium** - sensible starting points for 20-200 pts but must be tuned to the actual review-count distribution and zoom range.

## Open Questions
- The precise `max` depends on your real review-count spread and how tightly businesses cluster; start at 0.6 and adjust via a quick visual pass.
- If you need a fixed on-screen legend, prefer deck.gl `colorDomain` or MapLibre's fixed color ramp; leaflet.heat colors are always relative to the current `max`/viewport.
