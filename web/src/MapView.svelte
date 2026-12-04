<script lang="ts">
    // The map: homes (clustered, coloured by verdict), the places that matter, the areas to search or avoid,
    // and drawing new areas. Tiles are OpenFreeMap's (free, no key), drawing is Terra Draw.
    import * as maplibregl from "maplibre-gl";
    import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
    import { TerraDraw, TerraDrawCircleMode, TerraDrawPolygonMode } from "terra-draw";
    import { TerraDrawMapLibreGLAdapter } from "terra-draw-maplibre-gl-adapter";
    import { onDestroy, onMount } from "svelte";
    import type { Card, Destination, Zone } from "./api";
    import { circle, clip } from "./shapes";

    let {
        homes,
        destinations,
        zones,
        reach = {},
        selected = null,
        drawing = null,
        fitKey = "",
        onSelect,
        onDrawn,
        onCancelDraw,
    }: {
        homes: Card[]; // the cards of the list being shown; those with a known position become markers
        destinations: Destination[];
        zones: Zone[];
        reach?: Record<string, number | GeoJSON.Geometry>; // per place: its reach area, or km for a rough circle
        selected?: string | null;
        drawing?: { avoid: boolean; shape: "polygon" | "circle"; label?: string } | null; // label: the area cut into
        fitKey?: string; // when it changes (another tab), the map frames the new homes again
        onSelect: (key: string) => void;
        onDrawn?: (geometry: GeoJSON.Geometry, avoid: boolean) => void;
        onCancelDraw?: () => void;
    } = $props();

    // Red diagonal stripes: the usual way a map says "not here".
    function stripes(): ImageData {
        const size = 16;
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = size;
        const pen = canvas.getContext("2d")!;
        pen.strokeStyle = "rgba(214, 69, 53, 0.55)";
        pen.lineWidth = 2;
        for (const shift of [-size, 0, size]) {
            pen.beginPath();
            pen.moveTo(shift, size);
            pen.lineTo(shift + size, 0);
            pen.stroke();
        }
        return pen.getImageData(0, 0, size, size);
    }

    let placed = $derived(homes.filter((home) => home.point));
    // The legend only names what is on the map right now.
    let shownVerdicts = $derived(
        (["match", "maybe", "reject"] as const).filter((v) => placed.some((h) => h.verdict === v)),
    );
    const LABELS = { match: "Match", maybe: "Maybe", reject: "Refused" };

    const STYLE = "https://tiles.openfreemap.org/styles/positron";
    const COLOURS = { match: "#0e7a53", maybe: "#d08a12", reject: "#d64535" };
    const WANT = "#0e7a53";
    const AVOID = "#d64535";

    let container: HTMLDivElement;
    let map: maplibregl.Map | null = null;
    let draw: TerraDraw | null = null;
    let ready = $state(false);
    let framed = false;
    let lastFitKey: string | null = null;
    let firstFrame = true; // the very first framing is instant; every later move glides
    const GLIDE = 700;
    let placeMarkers: maplibregl.Marker[] = [];

    maplibregl.setWorkerUrl(workerUrl); // served by Vite like any other asset

    onMount(() => {
        map = new maplibregl.Map({
            container,
            style: STYLE,
            center: [-1.9, 52.5],
            zoom: 5.5,
            attributionControl: { compact: true },
        });
        map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");

        map.on("load", () => {
            map!.addSource("zones", { type: "geojson", data: zonesData() });
            map!.addLayer({
                id: "zones-fill",
                type: "fill",
                source: "zones",
                filter: ["all", ["!", ["get", "avoid"]], ["!", ["get", "also"]]],
                paint: { "fill-color": WANT, "fill-opacity": 0.12 },
            });
            map!.addLayer({
                id: "zones-line",
                type: "line",
                source: "zones",
                filter: ["all", ["!", ["get", "avoid"]], ["!", ["get", "also"]]],
                paint: { "line-color": WANT, "line-opacity": 0.8, "line-width": 1.5 },
            });
            // What a place's travel time or distance reaches, when a whole area is drawn as well: both have to
            // hold, so it is kept on the map as a dashed outline instead of being hidden by the area.
            map!.addLayer({
                id: "reach-also",
                type: "line",
                source: "zones",
                filter: ["get", "also"],
                paint: { "line-color": WANT, "line-opacity": 0.9, "line-width": 2, "line-dasharray": [2, 2] },
            });
            // A part left out of a green area: the green is wiped out and struck through with red stripes,
            // edged in red and labelled, so it reads as "not here" at a glance.
            map!.addImage("left-out", stripes(), { pixelRatio: 2 });
            map!.addLayer({
                id: "parts-base",
                type: "fill",
                source: "zones",
                filter: ["get", "avoid"],
                paint: { "fill-color": "#ffffff", "fill-opacity": 0.55 },
            });
            map!.addLayer({
                id: "parts-fill",
                type: "fill",
                source: "zones",
                filter: ["get", "avoid"],
                paint: { "fill-pattern": "left-out" },
            });
            map!.addLayer({
                id: "parts-line",
                type: "line",
                source: "zones",
                filter: ["get", "avoid"],
                paint: { "line-color": AVOID, "line-width": 2 },
            });
            map!.addLayer({
                id: "parts-label",
                type: "symbol",
                source: "zones",
                filter: ["get", "avoid"],
                layout: {
                    "text-field": ["concat", "Not here · ", ["get", "label"]],
                    "text-font": ["Noto Sans Bold"],
                    "text-size": 11,
                    "text-max-width": 10,
                },
                paint: { "text-color": "#b42318", "text-halo-color": "#ffffff", "text-halo-width": 2 },
            });

            map!.addSource("homes", {
                type: "geojson",
                data: homesData(),
                cluster: true,
                clusterRadius: 40,
                clusterMaxZoom: 14,
            });
            map!.addLayer({
                id: "clusters",
                type: "circle",
                source: "homes",
                filter: ["has", "point_count"],
                paint: {
                    "circle-color": "#475467", // neutral: a cluster can mix verdicts
                    "circle-opacity": 0.9,
                    "circle-stroke-color": "#ffffff",
                    "circle-stroke-width": 2,
                    "circle-radius": ["step", ["get", "point_count"], 14, 20, 18, 60, 24],
                },
            });
            map!.addLayer({
                id: "cluster-count",
                type: "symbol",
                source: "homes",
                filter: ["has", "point_count"],
                layout: {
                    "text-field": ["get", "point_count_abbreviated"],
                    "text-size": 12,
                    "text-font": ["Noto Sans Bold"],
                },
                paint: { "text-color": "#ffffff" },
            });
            map!.addLayer({
                id: "homes",
                type: "circle",
                source: "homes",
                filter: ["!", ["has", "point_count"]],
                paint: {
                    "circle-color": [
                        "match",
                        ["get", "verdict"],
                        "match",
                        COLOURS.match,
                        "maybe",
                        COLOURS.maybe,
                        COLOURS.reject,
                    ],
                    "circle-radius": ["case", ["get", "selected"], 9, 6],
                    "circle-stroke-color": "#ffffff",
                    "circle-stroke-width": ["case", ["get", "selected"], 3, 2],
                },
            });

            map!.on("click", "homes", (event) => {
                const key = event.features?.[0]?.properties?.key;
                if (key) onSelect(key);
            });
            map!.on("click", "clusters", async (event) => {
                const feature = event.features?.[0];
                if (!feature) return;
                const source = map!.getSource("homes") as maplibregl.GeoJSONSource;
                const zoom = await source.getClusterExpansionZoom(feature.properties.cluster_id);
                map!.easeTo({ center: (feature.geometry as GeoJSON.Point).coordinates as [number, number], zoom });
            });
            for (const layer of ["homes", "clusters"]) {
                map!.on("mouseenter", layer, () => (map!.getCanvas().style.cursor = "pointer"));
                map!.on("mouseleave", layer, () => (map!.getCanvas().style.cursor = ""));
            }

            draw = new TerraDraw({
                adapter: new TerraDrawMapLibreGLAdapter({ map: map! }),
                modes: [new TerraDrawPolygonMode(), new TerraDrawCircleMode()],
            });
            draw.start();
            draw.on("finish", (id) => {
                const feature = draw!.getSnapshotFeature(id);
                if (feature && drawing) onDrawn?.(feature.geometry as GeoJSON.Geometry, drawing.avoid);
                draw!.clear();
                draw!.setMode("static");
            });
            ready = true;
        });
    });

    onDestroy(() => map?.remove());

    function homesData(): GeoJSON.FeatureCollection {
        return {
            type: "FeatureCollection",
            features: placed.map((home) => ({
                type: "Feature",
                geometry: { type: "Point", coordinates: [home.point!.lon, home.point!.lat] },
                properties: { key: home.key, verdict: home.verdict, selected: home.key === selected },
            })),
        };
    }

    // The shape of a wanted place or area, for clipping the parts left out of it.
    function shapeOf(id: string): GeoJSON.Geometry | null {
        const zone = zones.find((z) => z.id === id);
        if (zone?.geometry) return zone.geometry;
        const place = destinations.find((d) => d.id === id);
        const limit = reach[id];
        if (!place?.point || limit == null) return null;
        return typeof limit === "number" ? circle(place.point, limit) : limit;
    }

    function zonesData(): GeoJSON.FeatureCollection {
        const drawn: GeoJSON.Feature[] = zones.flatMap((zone): GeoJSON.Feature[] => {
            if (!zone.geometry) return [];
            // A left-out part is only drawn where it cuts into its green area.
            const around = zone.within ? shapeOf(zone.within) : null;
            const geometry = around ? clip(zone.geometry, around) : zone.geometry;
            if (!geometry) return [];
            return [
                {
                    type: "Feature",
                    geometry,
                    properties: { avoid: zone.avoid, reach: false, also: false, label: zone.label },
                },
            ];
        });
        // A place's reach is the search area when no area is drawn (as the hunt does); next to a drawn area it is
        // one more thing a home has to satisfy, drawn as a dashed outline.
        const areaDrawn = zones.some((zone) => zone.geometry && !zone.avoid);
        const circles: GeoJSON.Feature[] = destinations
            .filter((place) => place.point && reach[place.id])
            .map((place) => ({
                type: "Feature",
                geometry:
                    typeof reach[place.id] === "number"
                        ? circle(place.point!, reach[place.id] as number)
                        : (reach[place.id] as GeoJSON.Geometry),
                properties: { avoid: false, reach: true, also: areaDrawn, label: place.label },
            }));
        return { type: "FeatureCollection", features: [...circles, ...drawn] };
    }

    // Keep the map's data in step with the page.
    $effect(() => {
        if (!ready || !map) return;
        (map.getSource("homes") as maplibregl.GeoJSONSource).setData(homesData());
        (map.getSource("zones") as maplibregl.GeoJSONSource).setData(zonesData());

        placeMarkers.forEach((marker) => marker.remove());
        placeMarkers = destinations
            .filter((place) => place.point)
            .map((place) => {
                const element = document.createElement("div");
                element.className = "place-marker";
                element.textContent = place.label || "Place";
                return new maplibregl.Marker({ element }).setLngLat([place.point!.lon, place.point!.lat]).addTo(map!);
            });

        // Another view (or filter) frames its own content again.
        if (fitKey !== lastFitKey) {
            lastFitKey = fitKey;
            framed = false;
        }
        if (!framed) frame();
    });

    // Start or stop drawing when the page asks.
    $effect(() => {
        if (!ready || !draw) return;
        if (drawing) {
            // Draw in the colour of what is being drawn: green for an area you want, red for a part to leave out.
            const colour = drawing.avoid ? AVOID : WANT;
            draw.setModeStyles(drawing.shape, {
                fillColor: colour,
                fillOpacity: drawing.avoid ? 0.25 : 0.12,
                outlineColor: colour,
                outlineWidth: 2,
                closingPointColor: colour,
                closingPointOutlineColor: "#ffffff",
                closingPointWidth: 6,
                closingPointOutlineWidth: 2,
            });
        }
        draw.setMode(drawing ? drawing.shape : "static");
    });

    // Bring the selected home into view.
    $effect(() => {
        if (!ready || !map || !selected) return;
        const home = placed.find((p) => p.key === selected);
        if (home) {
            const center: [number, number] = [home.point!.lon, home.point!.lat];
            map.easeTo({ center, zoom: Math.max(map.getZoom(), 14), duration: GLIDE });
        }
    });

    /** Add every [lon, lat] found in nested GeoJSON coordinates (polygons, multipolygons) to `bounds`. */
    function extendWith(bounds: maplibregl.LngLatBounds, coordinates: unknown) {
        if (!Array.isArray(coordinates)) return;
        if (typeof coordinates[0] === "number") bounds.extend(coordinates as [number, number]);
        else coordinates.forEach((inner) => extendWith(bounds, inner));
    }

    function frame() {
        // Frame the homes being shown; with none yet, frame the search area (places, circles, drawn areas).
        const bounds = new maplibregl.LngLatBounds();
        if (placed.length) {
            placed.forEach((home) => bounds.extend([home.point!.lon, home.point!.lat]));
        } else {
            for (const feature of zonesData().features)
                extendWith(bounds, (feature.geometry as GeoJSON.Polygon).coordinates);
            destinations.forEach((place) => place.point && bounds.extend([place.point.lon, place.point.lat]));
        }
        if (bounds.isEmpty()) return;
        map!.fitBounds(bounds, { padding: 60, maxZoom: 14, duration: firstFrame ? 0 : GLIDE });
        firstFrame = false;
        framed = placed.length > 0;
    }
</script>

<div class="map-wrap">
    <div class="map" bind:this={container}></div>
    {#if drawing}
        <div class="map-hint" class:avoid={drawing.avoid}>
            <span class="dot {drawing.avoid ? 'bad' : 'good'}"></span>
            <span>
                <strong>
                    {drawing.avoid
                        ? `Leaving out a part of ${drawing.label ?? "your area"}`
                        : "Drawing an area to live in"}
                </strong>
                Click to add corners, then click the first one to finish.
            </span>
            <button class="btn compact ghost" onclick={() => onCancelDraw?.()}>Cancel</button>
        </div>
    {/if}
    {#if shownVerdicts.length}
        <div class="map-legend small">
            {#each shownVerdicts as verdict}
                <span><i style="background: {COLOURS[verdict]}"></i>{LABELS[verdict]}</span>
            {/each}
        </div>
    {/if}
</div>
