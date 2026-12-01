<script lang="ts">
    // The map: homes (clustered, coloured by verdict), the places that matter, the areas to search or avoid,
    // and drawing new areas. Tiles are OpenFreeMap's (free, no key), drawing is Terra Draw.
    import * as maplibregl from "maplibre-gl";
    import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
    import { TerraDraw, TerraDrawCircleMode, TerraDrawPolygonMode } from "terra-draw";
    import { TerraDrawMapLibreGLAdapter } from "terra-draw-maplibre-gl-adapter";
    import { onDestroy, onMount } from "svelte";
    import type { Card, Destination, Zone } from "./api";

    let {
        homes,
        destinations,
        zones,
        selected = null,
        drawing = null,
        fitKey = "",
        onSelect,
        onDrawn,
    }: {
        homes: Card[]; // the cards of the list being shown; those with a known position become markers
        destinations: Destination[];
        zones: Zone[];
        selected?: string | null;
        drawing?: { avoid: boolean; shape: "polygon" | "circle" } | null;
        fitKey?: string; // when it changes (another tab), the map frames the new homes again
        onSelect: (key: string) => void;
        onDrawn?: (geometry: GeoJSON.Geometry, avoid: boolean) => void;
    } = $props();

    let placed = $derived(homes.filter((home) => home.point));

    const STYLE = "https://tiles.openfreemap.org/styles/positron";
    const COLOURS = { match: "#1f5d46", maybe: "#b07a1e", reject: "#9b2f2a" };

    let container: HTMLDivElement;
    let map: maplibregl.Map | null = null;
    let draw: TerraDraw | null = null;
    let ready = $state(false);
    let framed = false;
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
                paint: { "fill-color": ["case", ["get", "avoid"], "#9b2f2a", "#1f5d46"], "fill-opacity": 0.1 },
            });
            map!.addLayer({
                id: "zones-line",
                type: "line",
                source: "zones",
                paint: {
                    "line-color": ["case", ["get", "avoid"], "#9b2f2a", "#1f5d46"],
                    "line-width": 2,
                    "line-dasharray": [2, 1],
                },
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
                    "circle-color": "#26282b",
                    "circle-opacity": 0.75,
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
                    "circle-radius": ["case", ["get", "selected"], 10, 7],
                    "circle-stroke-color": "#ffffff",
                    "circle-stroke-width": ["case", ["get", "selected"], 3, 1.5],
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

    function zonesData(): GeoJSON.FeatureCollection {
        return {
            type: "FeatureCollection",
            features: zones
                .filter((zone) => zone.geometry)
                .map((zone) => ({
                    type: "Feature",
                    geometry: zone.geometry!,
                    properties: { avoid: zone.avoid, label: zone.label },
                })),
        };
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

        if (!framed) frame();
    });

    $effect(() => {
        fitKey;
        framed = false;
    });

    // Start or stop drawing when the page asks.
    $effect(() => {
        if (!ready || !draw) return;
        draw.setMode(drawing ? drawing.shape : "static");
    });

    // Bring the selected home into view.
    $effect(() => {
        if (!ready || !map || !selected) return;
        const home = placed.find((p) => p.key === selected);
        if (home) map.easeTo({ center: [home.point!.lon, home.point!.lat], zoom: Math.max(map.getZoom(), 13) });
    });

    function frame() {
        const bounds = new maplibregl.LngLatBounds();
        destinations.forEach((place) => place.point && bounds.extend([place.point.lon, place.point.lat]));
        placed.forEach((home) => bounds.extend([home.point!.lon, home.point!.lat]));
        if (bounds.isEmpty()) return;
        map!.fitBounds(bounds, { padding: 60, maxZoom: 13, duration: 0 });
        framed = placed.length > 0;
    }
</script>

<div class="map-wrap">
    <div class="map" bind:this={container}></div>
    {#if drawing}
        <div class="map-hint">
            Click to draw the {drawing.avoid ? "area to avoid" : "area to search"}; click the first point again to
            finish.
        </div>
    {/if}
    <div class="map-legend small">
        <span><i style="background: {COLOURS.match}"></i>Match</span>
        <span><i style="background: {COLOURS.maybe}"></i>Maybe</span>
        <span><i style="background: {COLOURS.reject}"></i>Refused</span>
    </div>
</div>
