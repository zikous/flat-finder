# Flat Finder

Flat Finder searches UK rentals across Rightmove, OnTheMarket, and SpareRoom. Describe a home in plain English or set up a search on the map. Each result shows how it fits your budget, commute, and preferences. When multiple portals advertise the same home, the result links to the other listings.

## Run locally

Install [uv](https://docs.astral.sh/uv/) and Node.js (20.19+ on the 20.x line, or 22.12+). From the repository root, build the Svelte UI and start the Python server.

```sh
npm ci --prefix ui
npm run build --prefix ui
uv run python main.py
```

Open [Flat Finder](http://localhost:8765). Listing searches and map lookups use keyless services. For natural-language briefs and AI checks of descriptions and photos, install and sign in to Claude Code or Codex, then select it in the top bar. You can also choose **Set it up myself** and enter your criteria directly.

1. Set a monthly budget and add destinations or draw areas on the map. You can exclude parts of an area.
2. Select **Find homes**. Open a result to see its verdict, supporting evidence, source links, and recorded price changes.
3. Enable **Watch** to repeat the search. The first run establishes a baseline for alerts about new matches and price drops.

For UI development, run the Python server and `npm run dev --prefix ui` in separate terminals. Vite proxies API and MCP requests to the local server on port 8765. The same application exposes [HTTP API documentation](http://localhost:8765/docs) and an [MCP endpoint](http://localhost:8765/mcp).

## How a hunt runs

| Code                       | Responsibility                                                                                                                                              |
| -------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [searches/](searches/)     | Turn a brief or form answers into a saved wishlist.                                                                                                         |
| [places/](places/)         | Locate addresses and stations, resolve area boundaries, and calculate reachable areas and journeys.                                                         |
| [jobs/](jobs/)             | Store queued work in SQLite, dispatch hunts and single-listing checks, and schedule watches. Interrupted jobs are queued again on startup.                  |
| [hunt/](hunt/)             | Choose postcode districts and stream pages from the [portal adapters](hunt/sources/) while appraisal runs.                                                  |
| [homes/](homes/)           | Store portal sightings and rent history, prepare listing photos, and identify duplicates.                                                                   |
| [ranking/](ranking/)       | Apply criteria and prioritize candidates by the best score they can still reach. Cheap checks can rule out a home before a journey lookup or photo reading. |
| [assistants/](assistants/) | Send structured requests to Claude Code or Codex and validate their responses.                                                                              |

[application.py](application.py) connects these components. [main.py](main.py) starts them and serves the built [UI](ui/). [server.py](server.py) defines the HTTP routes and exposes selected routes as MCP tools.

## Sources and coverage

- Listings come from the public pages of [Rightmove](https://www.rightmove.co.uk), [OnTheMarket](https://www.onthemarket.com), and [SpareRoom](https://www.spareroom.co.uk). Coverage depends on what each portal returns. The hunt reports blocked requests and source errors.
- Place suggestions use [Photon](https://photon.komoot.io). Postcode lookups use [postcodes.io](https://postcodes.io). Named boundaries use [Nominatim](https://nominatim.openstreetmap.org), with [ONS ward boundaries](https://geoportal.statistics.gov.uk) as a fallback.
- Transit and cycling routes use [Transitous](https://transitous.org). Walking times are estimated, as are journeys for which the planner has no route. The map uses [OpenFreeMap](https://openfreemap.org) tiles.

## Local data

The default data directory is `~/.flat-finder/`. Set `FLAT_FINDER_DATA` to use another directory.

| Path inside the data directory | Contents                                                                                            |
| ------------------------------ | --------------------------------------------------------------------------------------------------- |
| `finder.db`                    | Saved searches, listings, price history, appraisals, feedback, jobs, watches, alerts, and settings. |
| `http-cache/`                  | Cached HTTP responses. The app fetches them again as needed.                                        |
| `photos/`                      | Resized listing images for assistant requests. The browser uses the portal image URLs.              |

To clear downloaded content, stop the server and clear `http-cache/` and `photos/`. Keep `finder.db` and its SQLite sidecar files together to preserve your saved work.
