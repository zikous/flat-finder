// Small geometry helpers for the map: good enough at city scale.

import polygonClipping, { type Geom } from "polygon-clipping";
import type { Point } from "../connection/types";

type Area = GeoJSON.Polygon | GeoJSON.MultiPolygon;
const isArea = (g: GeoJSON.Geometry): g is Area => g.type === "Polygon" || g.type === "MultiPolygon";

/** The part of `shape` inside `within`, or null when they don't overlap. Non-areas are returned as they are. */
export function clip(shape: GeoJSON.Geometry, within: GeoJSON.Geometry): GeoJSON.Geometry | null {
    if (!isArea(shape) || !isArea(within)) return shape;
    try {
        const inside = polygonClipping.intersection(shape.coordinates as Geom, within.coordinates as Geom);
        return inside.length ? { type: "MultiPolygon", coordinates: inside } : null;
    } catch {
        return shape; // a malformed outline: show it whole rather than not at all
    }
}

/** A circle of `km` around a point, as a GeoJSON polygon. */
export function circle(center: Point, km: number): GeoJSON.Polygon {
    const ring: [number, number][] = [];
    for (let i = 0; i <= 64; i++) {
        const angle = (i / 64) * 2 * Math.PI;
        const dLat = (km / 111.32) * Math.sin(angle);
        const dLon = (km / (111.32 * Math.cos((center.lat * Math.PI) / 180))) * Math.cos(angle);
        ring.push([center.lon + dLon, center.lat + dLat]);
    }
    return { type: "Polygon", coordinates: [ring] };
}

/** The middle of a shape (the average of its outline's corners). */
export function centroid(geometry: GeoJSON.Geometry): Point {
    const points: number[][] = [];
    const walk = (value: unknown) => {
        if (!Array.isArray(value)) return;
        if (typeof value[0] === "number") points.push(value as number[]);
        else value.forEach(walk);
    };
    walk((geometry as GeoJSON.Polygon).coordinates);
    const lon = points.reduce((sum, p) => sum + p[0], 0) / points.length;
    const lat = points.reduce((sum, p) => sum + p[1], 0) / points.length;
    return { lat, lon };
}
