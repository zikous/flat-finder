"""Submit hunts and single-listing checks, and handle them on the job queue."""

from __future__ import annotations

from dataclasses import dataclass

from engine.queue import Job, Jobs, Report
from homes.listings import Listings
from hunt.run import Hunter
from searches.saved import NotFound, Searches


@dataclass
class HuntJobs:
    jobs: Jobs
    hunter: Hunter
    searches: Searches
    listings: Listings

    def __post_init__(self) -> None:
        self.jobs.handle("hunt", self._run_hunt)
        self.jobs.handle("check_listing", self._run_check)

    def start_hunt(self, search_id: int) -> dict:
        """Search the portals and appraise what they offer. Returns the job; follow it with wait_for_job."""
        search = self.searches.get(search_id)
        if not search.ready:
            raise ValueError("Answer the open questions first: this search can't be hunted yet")
        return self.jobs.enqueue("hunt", {"search_id": search_id}, dedupe_key=f"hunt:{search_id}").model_dump()

    def cancel_hunt(self, search_id: int) -> bool:
        job = self.jobs.latest(f"hunt:{search_id}")
        return bool(job) and self.jobs.cancel(job.id)

    async def wait_for_job(self, job_id: int, wait: float = 0) -> dict:
        """A job's status and progress; with `wait`, waits up to that many seconds for it to finish."""
        job = await self.jobs.wait(job_id, min(wait, 60)) if wait else self.jobs.get(job_id)
        if job is None:
            raise NotFound(f"Job {job_id} does not exist")
        return job.model_dump()

    def check_now(self, search_id: int, key: str) -> dict:
        """Fully check one listing (its page, travel times and the assistant's reading), whatever its rank."""
        return self.jobs.enqueue(
            "check_listing", {"search_id": search_id, "key": key}, dedupe_key=f"check:{search_id}:{key}"
        ).model_dump()

    async def _run_hunt(self, job: Job, report: Report) -> dict:
        search = self.searches.get(job.payload["search_id"])
        outcome = await self.hunter.hunt(search, report)
        return outcome.model_dump()

    async def _run_check(self, job: Job, report: Report) -> dict:
        search = self.searches.get(job.payload["search_id"])
        listing = self.listings.get(job.payload["key"])
        if listing is None:
            raise NotFound("That listing is not stored any more")
        appraisal = await self.hunter.check(search, listing, report)
        return {"verdict": appraisal.verdict, "score": appraisal.score}
