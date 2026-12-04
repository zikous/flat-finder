export type CountryInfo = {
    code: string;
    name: string;
    currency: string;
    symbol: string;
    locale: string;
    coverage: string;
    map_center: [number, number];
    map_attributions: string[];
    map_zoom: number;
    place_hint: string;
    example_brief: string;
    portals: { name: string; label: string }[];
};

export const country = $state({} as CountryInfo);
export const availableCountries: CountryInfo[] = $state([]);

export function selectCountry(code: string) {
    const next = availableCountries.find((entry) => entry.code === code);
    if (!next) throw new Error("Unknown country: " + code);
    Object.assign(country, next);
}
