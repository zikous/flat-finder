"""Apply structured answers, preserve resolved places, and summarize edits to a wishlist."""

import re

from searches.wishlist import Destination, Question, Wish, Wishlist, Zone


def keep_known_places(new: Wishlist, old: Wishlist | None) -> Wishlist:
    """Places already looked up (or drawn) keep their point / outline when the assistant rewrites the list."""
    if old is not None and old.city != new.city:
        old = None  # another city: the same names are other places
    old_destinations = {d.query.lower(): d for d in (old.destinations if old else [])}
    for destination in new.destinations:
        known = old_destinations.get(destination.query.lower())
        destination.point = known.point if known else None
        if known:
            destination.id = known.id
    old_zones = {z.label.lower(): z for z in (old.zones if old else [])}
    for zone in new.zones:
        known = old_zones.get(zone.label.lower())
        zone.geometry = known.geometry if known else None
        if known:
            zone.id = known.id
    # Drawn zones are never in the brief; keep them.
    labels = {z.label.lower() for z in new.zones}
    new.zones += [z for z in (old.zones if old else []) if z.label.lower() not in labels and z.geometry]
    return new


def open_questions(wishlist: Wishlist, suggested: list[Question]) -> list[Question]:
    """Blocking problems found in code first, then the assistant's questions that are still open."""
    problems = wishlist.problems()
    taken = {question.field for question in problems}
    still_open = [q for q in suggested if q.field not in taken and not _answered(wishlist, q.field)]
    return problems + still_open


def _answered(wishlist: Wishlist, field: str) -> bool:
    value = _current(wishlist, field)
    return value not in (None, "", [], "any")


def _current(wishlist: Wishlist, field: str):
    parts = field.split(".")
    if parts[0] in ("destinations", "zones", "wishes") and len(parts) == 3:
        items = {item.id: item for item in getattr(wishlist, parts[0])}
        item = items.get(parts[1])
        return getattr(item, parts[2], None) if item else None
    if parts[-1] == "new":
        return None
    value = wishlist
    for part in parts:
        value = getattr(value, part, None)
    return value


def apply_answer(wishlist: Wishlist, field: str, answer: str) -> bool:
    """Write one answer into the wishlist. False if it can't be applied in code (then it goes to the assistant)."""
    answer = answer.strip()
    if not answer:
        return False
    parts = field.split(".")
    try:
        if field in ("budget.max", "budget.min"):
            setattr(wishlist.budget, parts[1], int(float(re.sub(r"[£$,\s]", "", answer))))
        elif field in ("bedrooms.min", "bedrooms.max"):
            setattr(wishlist.bedrooms, parts[1], 0 if answer.lower() == "studio" else int(answer))
        elif field == "kinds":
            wishlist.kinds = [kind for kind in ("flat", "house", "studio") if kind in answer.lower()]
        elif field == "furnishing":
            lowered = answer.lower()
            wishlist.furnishing = (
                "unfurnished" if "unfurnished" in lowered else "furnished" if "furnished" in lowered else "any"
            )
        elif field == "move_in_by":
            wishlist.move_in_by = answer[:10]
        elif field == "rooms":
            wishlist.rooms = answer.lower() in ("yes", "true", "room", "a room")
        elif field == "destinations.new":
            wishlist.destinations.append(Destination(label=answer, query=answer))
        elif field == "zones.new":
            wishlist.zones.append(Zone(label=answer))
        elif field == "wishes.new":
            wishlist.wishes.append(Wish(text=answer))
            wishlist.tidy()
        elif parts[0] in ("destinations", "zones", "wishes") and len(parts) == 3:
            item = next(i for i in getattr(wishlist, parts[0]) if i.id == parts[1])
            current = getattr(item, parts[2])
            if isinstance(current, int) or parts[2] in ("max_minutes", "weight"):
                value = int(float(answer.split()[0]))
            elif isinstance(current, float) or parts[2] == "max_km":
                value = float(answer.split()[0])
            else:
                value = answer
            setattr(item, parts[2], value)
            if parts[2] == "query":
                item.point = None  # look the new place up again
            if parts[2] == "label" and parts[0] == "zones":
                item.geometry = None
        else:
            return False
    except (ValueError, StopIteration, IndexError):
        return False
    return True


def describe_changes(before: Wishlist, after: Wishlist) -> list[str]:
    """Plain-English list of what changed, for the 'changed:' badge after the assistant edits the wishlist."""
    changes = []
    old, new = before.model_dump(), after.model_dump()
    labels = {
        "budget": "budget",
        "bedrooms": "bedrooms",
        "kinds": "type of home",
        "furnishing": "furnishing",
        "move_in_by": "move-in date",
        "rooms": "room or whole home",
    }
    for key, label in labels.items():
        if old.get(key) != new.get(key):
            changes.append(label)
    for key, label in (("destinations", "query"), ("zones", "label"), ("wishes", "text")):
        before_items = {item[label] for item in old.get(key, [])}
        after_items = {item[label] for item in new.get(key, [])}
        changes += [f"added {name}" for name in after_items - before_items]
        changes += [f"removed {name}" for name in before_items - after_items]
    return changes
