import type { HuntProgress, Verdict } from "./connection/types";

export const money = (amount: number | null | undefined) =>
    amount == null ? "—" : `£${Math.round(amount).toLocaleString("en-GB")}`;

export const VERDICTS: Record<Verdict, string> = { match: "Match", maybe: "Maybe", reject: "Refused" };

export const STAGES: Record<NonNullable<HuntProgress["stage"]>, string> = {
    areas: "Finding the areas to search",
    scanning: "Searching the portals",
    checking: "Checking the homes",
    done: "Finishing",
};

// What the hunt is finding out about the home it is on.
export const FACTS: Record<string, string> = {
    listing: "Looking at",
    position: "Placing on the map",
    trip: "Timing the journey from",
    details: "Opening the listing for",
    wish: "Reading the ad and photos of",
};

export const portalName = (portal: string) => PORTALS[portal] ?? portal;

export const PORTALS: Record<string, string> = {
    rightmove: "Rightmove",
    onthemarket: "OnTheMarket",
    spareroom: "SpareRoom",
};
