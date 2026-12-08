"""The appraiser: decides what each listing is worth while doing as little expensive work as possible.

Listings arrive while the portals are still being scanned. Each is judged at once on what is free (rent, bedrooms,
kind of home). A listing ruled out stops there. The rest wait in a queue ordered by the best score they could still
reach. Workers take the most promising one, find out the cheapest fact it still needs (its place, then a travel
time or its own page, then the assistant's reading), judge again, and put it back.

A listing that can no longer beat the guaranteed score of the current top `shortlist` is given up on: it is
reported as "not fully checked" and costs nothing more. A listing is only reported once it is finished, so nobody
sees a half-judged home.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
from collections.abc import Awaitable, Callable

from homes.listings import Listing
from ranking.appraisal import Appraisal, Scorecard
from ranking.criteria import Criterion
from ranking.dossier import Dossier, Fact, Investigator

SHORTLIST = 30
WORKERS = 16

Finished = Callable[[Dossier, Appraisal], Awaitable[None]]
Working = Callable[[Listing, Fact], None]  # which listing a worker is on, and what it is finding out


class Case:
    """One listing being appraised: what is known about it, and what has been judged."""

    def __init__(self, listing: Listing, criteria: list[Criterion]):
        self.dossier = Dossier(listing)
        self.card = Scorecard(criteria)

    @property
    def reach(self) -> float:
        return self.card.high(self.dossier)


class Appraiser:
    def __init__(
        self,
        criteria: list[Criterion],
        investigator: Investigator,
        threshold: int,
        on_finished: Finished,
        on_working: Working | None = None,
        shortlist: int = SHORTLIST,
    ):
        self.criteria = criteria
        self.investigator = investigator
        self.threshold = threshold
        self.on_finished = on_finished
        self.on_working = on_working
        self.shortlist = shortlist

        self.counts = {"seen": 0, "rejected": 0, "finished": 0, "skipped": 0}
        self._cases: list[Case] = []
        self._queue: list[tuple[float, int, int, Case]] = []  # (-reach, -judged, arrival order, case)
        self._arrival = itertools.count()
        self._busy = 0
        self._arrivals_done = False
        self._wake = asyncio.Event()

    # --- what the hunt calls ---

    async def add(self, listing: Listing) -> None:
        case = Case(listing, self.criteria)
        self.counts["seen"] += 1
        self._cases.append(case)
        self._judge(case)
        if case.card.ruled_out:
            await self._finish(case)
        else:
            self._enqueue(case)

    def arrivals_done(self) -> None:
        self._arrivals_done = True
        self._wake.set()

    async def run(self) -> None:
        async with asyncio.TaskGroup() as workers:
            for _ in range(WORKERS):
                workers.create_task(self._work())

    # --- the workers ---

    async def _work(self) -> None:
        while True:
            if self._queue:
                *_, case = heapq.heappop(self._queue)
                self._busy += 1
                try:
                    await self._advance(case)
                finally:
                    self._busy -= 1
                    self._wake.set()
            elif self._arrivals_done and not self._busy:
                self._wake.set()  # let the other workers see that everything is done
                return
            else:
                self._wake.clear()
                await self._wake.wait()

    async def _advance(self, case: Case) -> None:
        if self._beaten(case):
            self.counts["skipped"] += 1
            await self._finish(case, given_up=True)
            return
        fact = self._cheapest_need(case)
        if fact is None:
            await self._finish(case)
            return
        if self.on_working:
            self.on_working(case.dossier.listing, fact)
        await self.investigator.find_out(case.dossier, fact)
        self._judge(case)
        if case.card.ruled_out or self._cheapest_need(case) is None:
            await self._finish(case)
        else:
            self._enqueue(case)

    # --- judging and ordering ---

    def _judge(self, case: Case) -> None:
        for criterion in case.card.undecided:
            judgement = criterion.judge(case.dossier)
            if judgement:
                case.card.add(criterion, judgement)

    def _cheapest_need(self, case: Case) -> Fact | None:
        needs = [criterion.next_need(case.dossier) for criterion in case.card.undecided]
        return min((need for need in needs if need), key=lambda need: need.cost, default=None)

    def _beaten(self, case: Case) -> bool:
        """True when `shortlist` other listings are already sure to score higher than this one ever could."""
        surest = (other.card.low for other in self._cases if other is not case and not other.card.ruled_out)
        best = heapq.nlargest(self.shortlist, surest)
        return len(best) == self.shortlist and case.reach < best[-1]

    def _enqueue(self, case: Case) -> None:
        # The best listing still possible first; among equals, the one furthest along, so the best get finished early.
        judged = len(case.card.judgements)
        heapq.heappush(self._queue, (-round(case.reach), -judged, next(self._arrival), case))
        self._wake.set()

    async def _finish(self, case: Case, given_up: bool = False) -> None:
        appraisal = case.card.appraise(self.threshold, case.dossier.reading, given_up)
        self.counts["rejected" if case.card.ruled_out else "finished"] += 1
        await self.on_finished(case.dossier, appraisal)
