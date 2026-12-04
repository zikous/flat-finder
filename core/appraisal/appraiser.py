"""The appraiser: decides what each listing is worth while doing as little expensive work as possible.

Listings arrive while the portals are still being scanned. Each one is judged at once on what is free
(rent, bedrooms, type...). Hard failures stop there. The rest wait in a priority queue ordered by the best
score they could still reach. Workers take the most promising listing, learn its next cheapest missing fact
(position, then travel time, then its own page, then the assistant's reading), judge again, and put it back.

A listing whose best possible score is below the guaranteed score of the current top N is "not fully
checked": it can no longer reach the shortlist, so no more work is spent on it. Slow work never blocks fast
work: every outside call waits on the limit of its own resource, not on a shared queue.

A listing is only reported once it is finished, so nobody ever sees a half-judged home. While it works, the
appraiser says which listing it is on and what it is finding out.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
from collections.abc import Awaitable, Callable

from core.appraisal.facts import FactSheet, Learner, cost_of
from core.appraisal.verdict import Appraisal, appraise
from core.market.listing import Listing
from core.wishlist.criteria import Criterion, Judgement, weight_of

SHORTLIST = 30
WORKERS = 16

Update = Callable[[Listing, Appraisal, FactSheet], Awaitable[None]]
Working = Callable[[Listing, str], None]  # the listing being worked on and the fact being learnt


class Case:
    """One listing being appraised."""

    def __init__(self, listing: Listing, learner: Learner):
        self.sheet = FactSheet(listing, learner)
        self.judgements: dict[str, Judgement] = {}
        self.high = 100.0  # the best score it could still reach
        self.low = 0.0  # the score it has for sure
        self.rejected = False
        self.finished = False


class Appraiser:
    def __init__(
        self,
        criteria: list[Criterion],
        learner: Learner,
        threshold: int,
        on_update: Update,
        shortlist: int = SHORTLIST,
        on_work: Working | None = None,
    ):
        self.criteria = criteria
        self.learner = learner
        self.threshold = threshold
        self.on_update = on_update
        self.on_work = on_work
        self.shortlist = shortlist
        self.weights = {c.id: weight_of(c) for c in criteria}
        self.total_weight = sum(self.weights.values()) or 1

        self._queue: list[tuple[float, int, int, Case]] = []
        self._order = itertools.count()
        self._cases: list[Case] = []
        self._wake = asyncio.Event()
        self._arrivals_done = False
        self._busy = 0
        self.counts = {"seen": 0, "rejected": 0, "finished": 0, "skipped": 0}

    # --- intake --------------------------------------------------------------------------------------------------

    async def add(self, listing: Listing) -> None:
        case = Case(listing, self.learner)
        self.counts["seen"] += 1
        self._cases.append(case)
        self._judge(case)
        if case.rejected:
            await self._finish(case)
            return
        self._push(case)

    def arrivals_done(self) -> None:
        self._arrivals_done = True
        self._wake.set()

    # --- the work loop -------------------------------------------------------------------------------------------

    async def run(self) -> None:
        async with asyncio.TaskGroup() as workers:
            for _ in range(WORKERS):
                workers.create_task(self._worker())

    async def _worker(self) -> None:
        while True:
            if not self._queue:
                if self._arrivals_done and self._busy == 0:
                    self._wake.set()  # let the other workers see that everything is done
                    return
                self._wake.clear()
                await self._wake.wait()
                continue

            *_, case = heapq.heappop(self._queue)
            self._busy += 1
            try:
                await self._advance(case)
            finally:
                self._busy -= 1
                self._wake.set()

    async def _advance(self, case: Case) -> None:
        if self._out_of_reach(case):
            self.counts["skipped"] += 1
            await self._finish(case, complete=False)
            return

        fact = self._next_fact(case)
        if fact is None:
            await self._finish(case)
            return
        if self.on_work:
            self.on_work(case.sheet.listing, fact)
        await case.sheet.learn(fact)
        self._judge(case)
        if case.rejected or self._next_fact(case) is None:
            await self._finish(case)
        else:
            self._push(case)

    # --- judging -------------------------------------------------------------------------------------------------

    def _judge(self, case: Case) -> None:
        known = case.sheet.known
        for criterion in self.criteria:
            if criterion.id in case.judgements:
                continue
            if any(fact not in known for fact in criterion.needs[:-1]):
                continue  # can't even start: an earlier fact is missing
            judgement = criterion.judge(known)
            if judgement is not None:
                case.judgements[criterion.id] = judgement
                if judgement.outcome == "fail" and judgement.hard:
                    case.rejected = True
        self._bound(case)

    def _bound(self, case: Case) -> None:
        known = case.sheet.known
        high = low = 0.0
        for criterion in self.criteria:
            weight = self.weights[criterion.id]
            judged = case.judgements.get(criterion.id)
            if judged:
                high += weight * judged.value
                low += weight * judged.value
            else:
                high += weight * criterion.best_case(known)
        case.high, case.low = high / self.total_weight, low / self.total_weight

    def _next_fact(self, case: Case) -> str | None:
        """The cheapest fact still needed by a criterion that hasn't decided."""
        wanted = []
        for criterion in self.criteria:
            if criterion.id not in case.judgements:
                fact = criterion.missing(case.sheet.known)
                if fact:
                    wanted.append(fact)
        return min(wanted, key=cost_of) if wanted else None

    def _out_of_reach(self, case: Case) -> bool:
        """True when `shortlist` other listings are already sure to score higher than this one ever could."""
        lows = sorted((c.low for c in self._cases if c is not case and not c.rejected), reverse=True)
        if len(lows) < self.shortlist:
            return False
        return case.high < lows[self.shortlist - 1]

    # --- results -------------------------------------------------------------------------------------------------

    def _push(self, case: Case) -> None:
        # Best possible score first; among equals, the one furthest along, so the best get finished early.
        heapq.heappush(self._queue, (-round(case.high), -len(case.judgements), next(self._order), case))
        self._wake.set()

    def _appraisal(self, case: Case, complete: bool) -> Appraisal:
        judgements = dict(case.judgements)
        if not case.rejected:
            for criterion in self.criteria:
                if criterion.id not in judgements:
                    judgements[criterion.id] = Judgement(
                        criterion=criterion.id,
                        label=criterion.label,
                        group=criterion.group,
                        outcome="unknown",
                        value=50,
                        confidence=0,
                        reason="Not checked",
                        hard=criterion.hard,
                    )
        return appraise(self.criteria, judgements, case.sheet.reading, self.threshold, complete or case.rejected)

    async def _finish(self, case: Case, complete: bool = True) -> None:
        case.finished = True
        self.counts["rejected" if case.rejected else "finished"] += 1
        complete = complete and all(c.id in case.judgements for c in self.criteria) or case.rejected
        await self.on_update(case.sheet.listing, self._appraisal(case, complete=complete), case.sheet)
