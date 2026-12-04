# flat finder

A little vibecoded app I made because hunting for a rental means checking the same few sites over and over.

You tell it what you want in plain English, like *"up to £2,000, 1 bed, 30 min by public transport to King's
Cross, balcony would be nice"*. It searches Rightmove, OnTheMarket and SpareRoom in one go, then checks every
home for you: is it in budget, how long is the commute really, and do the photos actually show a balcony.
You get one list of matches on a map, wherever they were listed.

It runs on your own computer, needs no API keys, and only uses free, open services.

## How it works

```
   "1 bed, under £2k, 30 min to King's Cross, balcony"
                          │
                          ▼
              ┌───────────────────────┐
              │  Understand the ask   │  AI turns it into a search you can tweak on the map
              └───────────────────────┘
                          │
                          ▼
              ┌───────────────────────┐
              │  Work out where       │  find the places, draw the areas you can reach
              └───────────────────────┘  in 30 min, turn them into postcodes
                          │
                          ▼
              ┌───────────────────────┐
              │  Search the sites     │  Rightmove · OnTheMarket · SpareRoom
              └───────────────────────┘
                          │
                          ▼
              ┌───────────────────────┐
              │  Check every home     │  1. rent, bedrooms, location   (instant)
              │                       │  2. real journey time          (a few seconds)
              │                       │  3. AI reads the ad and photos (slow)
              └───────────────────────┘
                          │
                          ▼
              Matches  ·  Maybe  ·  Refused
```

Homes go through the checks cheapest first and drop out as soon as one rules them out. A flat that's £400 over
budget is gone instantly, so the slow AI step is only spent on homes worth a proper look. Every refused home
still tells you why.

## What it talks to

All free, no sign-up, no keys.

| What for | Service |
| --- | --- |
| Listings | [Rightmove](https://www.rightmove.co.uk), [OnTheMarket](https://www.onthemarket.com), [SpareRoom](https://www.spareroom.co.uk) (their public pages) |
| Travel times, and "where can I get to in 30 min" areas | [Transitous](https://transitous.org) (open public transport routing, also does walking and cycling) |
| Postcodes, and which postcode areas to search | [postcodes.io](https://postcodes.io) |
| Finding a place as you type | [Photon](https://photon.komoot.io) (OpenStreetMap) |
| Outlines of neighbourhoods ("all of Shoreditch") | [Nominatim](https://nominatim.openstreetmap.org), with [ONS ward boundaries](https://geoportal.statistics.gov.uk) as a fallback |
| The map | [OpenFreeMap](https://openfreemap.org) tiles, drawn with MapLibre |
| The AI part | the [Claude Code](https://claude.com/claude-code) or Codex CLI you already have on your machine |

The AI is used twice: once to turn your request into a search, and once per promising home to read the
description and look at the photos (things like "balcony", "lots of light", "not ground floor").

## Running it

You need [uv](https://docs.astral.sh/uv/), Node, and Claude Code or Codex installed and logged in.

```sh
cd web && npm install && npm run build && cd ..
uv run python main.py
```

Then open http://localhost:8765.

- Type what you're after and hit **Search**, or **Set it up myself**.
- Check the search on the map: add places you need to be near, draw areas, mark areas to avoid.
- Hit **Find homes**. You can stop it any time.
- Hit **Watch** to have it check again every so often and tell you about new homes and price drops.
- Pick Claude or Codex in the top right.

Everything is saved in `~/.flat-finder`.

It also exposes an MCP server at `http://localhost:8765/mcp`, so Claude Code or Codex can run searches for you.

## Under the hood

Python (FastAPI, SQLite) for the backend, Svelte for the web app. Jobs survive restarts, so a hunt that was
running when you closed it picks up where it left off.

Everything specific to one country sits behind a `Country` in `core/countries`, the same way Claude and Codex
sit behind one assistant interface: the map data, the journey planner, the property portals, the currency and the
wording the web app shows (the web app asks the server, so it has no country hard-coded). The UK is the default. The US has limited listing coverage, described below. To add a country, write a package next to `core/countries/uk`, add it to `countries()`, and start with
`FLAT_FINDER_COUNTRY=<code>`. Each search remembers the country it was made for; searches made for another
country than the one running are listed apart on the home page and can't be opened or hunted until you switch.

## United States

Run `FLAT_FINDER_COUNTRY=us uv run python main.py` and open http://localhost:8765.
Manual search works without an assistant login. Reading a natural-language brief or appraising photos uses
the existing signed-in Claude or Codex integration.

US place and ZIP lookups work across the country. The first listing source is
[San Francisco DAHLIA](https://housing.sfgov.org/), the city's affordable-housing portal.
Live inventory covers San Francisco income-restricted apartments. Searches elsewhere have no listing source yet.
Market-rate apartments and shared rooms are still missing. Results represent advertised floor plans, with
starting rents where prices vary. Applicants must check eligibility and deadlines on the city listing.
The adapter filters out sales, closed applications, and waitlist-only offers. Listing positions are approximate ZIP centers.

| UK service | US service |
| --- | --- |
| Rightmove, OnTheMarket, SpareRoom | [DAHLIA public listings API](https://housing.sfgov.org/api/v1/listings) ([portal source](https://github.com/SFDigitalServices/sf-dahlia-web)), limited to the inventory above |
| postcodes.io | [GeoNames US postal download](https://download.geonames.org/export/zip/) (CC BY 4.0), searched locally by approximate ZIP center |
| Photon, Nominatim and ONS | US-filtered [Photon](https://github.com/komoot/photon) for suggestions and [Nominatim](https://nominatim.org/) for boundaries |
| Transitous, OpenFreeMap | Same providers. Transit journeys use San Francisco local time for the current inventory, with a labeled estimate when routing is unavailable. |

## Heads up

- It reads public listing pages, so if a site changes its layout, that site might stop working until I fix it.
- SpareRoom currently puts a captcha in front of searches, so rooms are hit and miss. The app tells you when
  a site blocks it.
- Personal project, so expect rough edges.
