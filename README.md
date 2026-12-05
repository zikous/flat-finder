# flat finder

A little vibecoded app I made because hunting for a rental means checking the same few sites over and over.

You tell it what you want in plain English, like *"up to £2,000, 1 bed, 30 min by public transport to King's
Cross, balcony would be nice"*. It searches Rightmove, OnTheMarket and SpareRoom in one go, then checks every
home for you: is it in budget, how long is the commute really, and do the photos actually show a balcony.
You get one list of matches on a map, wherever they were listed.

It runs on your own computer, needs no API keys, and uses your existing Claude Code or Codex login for the AI parts.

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
              │  Check homes as the   │  1. rent, bedrooms, location
              │  listings come in     │  2. journey time
              │                       │  3. AI reads the ad and photos
              └───────────────────────┘
                          │
                          ▼
              Matches  ·  Maybe  ·  Refused
```

Homes go through the checks cheapest first and drop out as soon as one rules them out. A flat that's £400 over
budget is gone instantly, so the slow AI step is only spent on homes worth a proper look. Every refused home
still tells you why. If two sites list the same home, you can see both ads together.

## What it talks to

The listing sites and map services work without API keys.

| What for | Service |
| --- | --- |
| Listings | [Rightmove](https://www.rightmove.co.uk), [OnTheMarket](https://www.onthemarket.com), [SpareRoom](https://www.spareroom.co.uk) (their public pages) |
| Travel times, and "where can I get to in 30 min" areas | [Transitous](https://transitous.org) (public transport and cycling routes; walking times are estimated) |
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
npm ci --prefix ui
npm run build --prefix ui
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

Python (FastAPI, SQLite) for the backend, Svelte for the web app. The job queue lives in SQLite, so if you close the app
mid-hunt, it queues that hunt again the next time you open it.

## Heads up

- It reads public listing pages, so if a site changes its layout, that site might stop working until I fix it.
- SpareRoom sometimes puts a captcha in front of searches, so rooms are hit and miss. The app tells you when
  a site blocks it.
- Personal project, so expect rough edges.
