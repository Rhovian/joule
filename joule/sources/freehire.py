from urllib.parse import quote

import httpx

from joule.filters import normalize_location
from joule.sources import Candidate

API_URL = "https://freehire.me/api/v1"
JOBS_URL = f"{API_URL}/agent/jobs/search"


def _link(node: dict) -> str:
    return node.get("apply_url") or node.get("url") or ""


async def application_link(client: httpx.AsyncClient, slug: str) -> str:
    response = await client.get(f"{API_URL}/jobs/{quote(slug, safe='')}")
    if response.status_code == 404:
        return ""
    response.raise_for_status()
    return _link(response.json()["data"])


async def search(client: httpx.AsyncClient, roles: list[str]) -> list[Candidate]:
    candidates = {}
    for role in roles:
        response = await client.get(
            JOBS_URL,
            params={
                "q": role,
                "countries": "us",
                "description_format": "markdown",
                "sort": "posted_at",
                "order": "desc",
                "limit": 100,
            },
        )
        response.raise_for_status()
        for node in response.json()["data"]:
            id = node["public_slug"]
            if id not in candidates:
                cities, countries = (
                    node.get("cities") or [],
                    node.get("countries") or [],
                )
                mode = node.get("work_mode")
                candidates[id] = Candidate(
                    source="freehire",
                    source_id=id,
                    link=_link(node),
                    title=node["title"],
                    company=node.get("company"),
                    description=node.get("description"),
                    location_raw=node.get("location"),
                    remote={"remote": True, "hybrid": False, "onsite": False}.get(mode),
                    arrangement=mode if mode in {"hybrid", "onsite"} else None,
                    city="; ".join(cities) or None,
                    country=countries[0] if len(countries) == 1 else None,
                    posted_at=node.get("posted_at"),
                )
    return [normalize_location(candidate) for candidate in candidates.values()]
