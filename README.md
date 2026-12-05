# flat finder

A little vibecoded app I made because hunting for a rental means checking the same few sites over and over.

You tell it what you want in plain English, like *"up to £2,000, 1 bed, 30 min by public transport to King's
Cross, balcony would be nice"*. It searches Rightmove, OnTheMarket and SpareRoom in one go, then checks every
home for you: is it in budget, how long is the commute really, and do the photos actually show a balcony.
You get one list of matches on a map, wherever they were listed.

It runs on your own computer, needs no API keys, and uses your existing Claude Code or Codex login for the AI parts.

## How it works

A hunt runs as stages that start as soon as the one before has something to hand over, so the first homes are
being judged while later pages are still loading.

```mermaid
flowchart TD
    words([What you want, in your words]) --> wishlist[Wishlist<br/><i>budget, beds, places, wishes</i>]
    map([Edits on the map]) -.-> wishlist
    wishlist --> areas[Areas<br/><i>postcode districts, commute reach</i>]

    areas --> rightmove[Rightmove]
    areas --> otm[OnTheMarket]
    areas --> spareroom[SpareRoom]

    rightmove & otm & spareroom --> settle{Seen this home<br/>before?}
    settle -- "yes: on another site<br/>or relisted" --> also([Shown once,<br/>with an Also on link])
    settle -- "can't tell" --> open[Open its page<br/>to compare text]
    open -- "same home" --> also
    open -- "different" --> check
    settle -- "no" --> check

    subgraph check [Check, cheapest facts first]
        cheap[Rent, beds, position] --> trip[Journey time]
        trip --> reading[Page and photos<br/>read by the AI]
    end

    check -- "a must-have fails" --> refused([Refused, with the reason])
    check -- "all checked" --> score[Score]
    score --> match([Match])
    score --> maybe([Maybe])
```

- **Understands you.** Plain English becomes a wishlist you can edit on the map. Missing details become questions,
  and limits have a tolerance, so a home slightly over budget is a "maybe", not gone.
- **Searches where you mean.** Places and drawn areas become postcode districts. A commute limit becomes the real
  area you can reach in that time, not a circle.
- **Reads three sites at once.** Rightmove, OnTheMarket and SpareRoom, politely: rate limited, cached, retried.
  A site that blocks the app is reported, never worked around. Homes that disappear are marked "no longer listed".
- **Spots repeats.** A local check with no AI compares position, address, rent, size and how alike the
  descriptions are. The same home on two sites, or relisted, is appraised once and shown with an "Also on" link.
  If two look alike but one lacks the text to be sure, its page is opened to settle it.
- **Checks cheapest first.** Each criterion asks only for the facts it needs: position, then journey time, then
  the full page, and the AI reading of text and photos last. A fact is learned once and kept. A home that fails a
  must-have is dropped before anything expensive is spent on it, and the AI only reads homes worth it.
- **Tells you why.** Every home is a match, a maybe or refused, with plain reasons.
- **Keeps learning and watching.** Saved and hidden homes steer the AI. A watch repeats the hunt and alerts you to
  new matches and price drops.

## What it talks to

The listing sites and map services work without API keys.

| What for | Service |
| --- | --- |
| Listings | [Rightmove](https://www.rightmove.co.uk), [OnTheMarket](https://www.onthemarket.com), [SpareRoom](https://www.spareroom.co.uk) (their public pages) |
| New York listings | [StreetEasy](https://streeteasy.com) (whole homes, its public pages) |
| New York listings | [Roomrs](https://www.roomrs.com) (furnished rooms; its public pages) |
| New York listings | [Aya](https://www.helloaya.com) (rooms; the first page of its public citywide search, so a dozen rooms at most) |
| New York listings | [Ohana](https://liveohana.ai) (furnished sublets and rooms, its public pages; read slowly, about 30 homes per hunt) |
| New York listings | [Roomi](https://roomiapp.com) (rooms; its public pages: the newest listings of each search only) |
| Travel times, and "where can I get to in 30 min" areas | [Transitous](https://transitous.org) (public transport and cycling routes; walking times are estimated) |
| Postcodes, and which postcode areas to search | [postcodes.io](https://postcodes.io) |
| Finding a place as you type | [Photon](https://photon.komoot.io) (OpenStreetMap) |
| Outlines of neighbourhoods ("all of Shoreditch") | [Nominatim](https://nominatim.openstreetmap.org), with [ONS ward boundaries](https://geoportal.statistics.gov.uk) as a fallback |
| The map | [OpenFreeMap](https://openfreemap.org) tiles, drawn with MapLibre |
| The AI part | the [Claude Code](https://claude.com/claude-code) or Codex CLI you already have on your machine |

## Running it

You need [uv](https://docs.astral.sh/uv/), Node, and Claude Code or Codex installed and logged in.

```sh
npm ci --prefix ui
npm run build --prefix ui
uv run python main.py
```

Then open http://localhost:8765.

Each search is in one city: **London** (the default) or **New York**. Pick it in the search's criteria, or just
say where you want to live and it is picked for you. Places, areas and money (£ or $) follow the city. The New York
listing sites are being added one by one; StreetEasy is the first. New York has no postcode districts, so a New York
search goes neighbourhood by neighbourhood (East Village, Williamsburg, Astoria...), picked from your places and areas.

- Type what you're after and hit **Search**, or **Set it up myself**.
- Check the search on the map: add places you need to be near, draw areas, mark areas to avoid.
- Hit **Find homes**. You can stop it any time.
- Hit **Watch** to have it check again every so often and tell you about new homes and price drops.
- Pick Claude or Codex in the top right.

Everything is saved in `~/.flat-finder`.

## Under the hood

Python (FastAPI, SQLite) and Svelte. Folders: `searches`, `hunt`, `homes`, `places`, `ranking`, `assistants`,
`api` (HTTP routes and wiring), `storage` (SQLite and migrations), `fetching` (the HTTP client), `live` (live events). Hunts run on a queue stored in SQLite, so an interrupted one
resumes when you reopen the app.

## Heads up

- It reads public listing pages, so if a site changes its layout, that site might stop working until I fix it.
- SpareRoom sometimes puts a captcha in front of searches, so rooms are hit and miss. The app tells you when
  a site blocks it.
- StreetEasy guards its pages against bots and may show a "Press & Hold" check instead; the app then reports
  StreetEasy as blocked rather than getting round it.
- Personal project, so expect rough edges.
