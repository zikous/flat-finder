// Small geometry helpers for the map: good enough at city scale, no library needed.

import type { Point } from "./api";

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
