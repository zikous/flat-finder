import type { City, HuntProgress, Verdict } from "./connection/types";

// What differs between the cities a search can be in. `centre` is [lon, lat]; the map opens there.
export const CITIES: Record<City, { label: string; currency: string; centre: [number, number]; zoom: number }> = {
    london: { label: "London", currency: "£", centre: [-0.128, 51.507], zoom: 10 },
    nyc: { label: "New York", currency: "$", centre: [-73.99, 40.735], zoom: 11 },
};

export const money = (amount: number | null | undefined, city: City = "london") =>
    amount == null ? "—" : `${CITIES[city].currency}${Math.round(amount).toLocaleString("en-GB")}`;

// Which city each portal lists homes in, so a price is shown in its own currency.
const PORTAL_CITY: Record<string, City> = {
    streeteasy: "nyc",
    roomrs: "nyc",
    aya: "nyc",
    ohana: "nyc",
    roomi: "nyc",
};
export const portalCity = (portal: string): City => PORTAL_CITY[portal] ?? "london";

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
    streeteasy: "StreetEasy",
    roomrs: "Roomrs",
    aya: "Aya",
    ohana: "Ohana",
    roomi: "Roomi",
};
