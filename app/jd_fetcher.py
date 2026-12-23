import json
import re
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,zh-HK;q=0.8",
}

TRACKING_QUERY_KEYS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "refid",
    "trk",
    "trkemail",
    "trackingid",
    "lipi",
    "midtoken",
    "midsig",
    "ebp",
    "sol",
    "origin",
    "cid",
    "fbclid",
    "gclid",
}

GENERIC_COMPANIES = {"", "unknown", "unknown company", "n/a", "confidential"}
GENERIC_TITLES = {"", "unknown", "job alert", "new job", "n/a"}

LOGIN_WALL_MARKERS = (
    "sign in to view",
    "join linkedin",
    "authwall",
    "enable javascript and cookies to continue",
    "just a moment...",
)


def canonicalize_job_url(url: str) -> str:
    """Normalize JobsDB and LinkedIn job URLs into clean canonical URLs."""
    raw = (url or "").strip()
    if not raw:
        return raw

    parsed = urlparse(raw)
    host = parsed.netloc.lower()
    path = parsed.path or ""
    qs = parse_qs(parsed.query)

    # JobsDB (supports /job/12345678, /hk/en/job/slug-12345678, and ?jobId=...)
    if "jobsdb.com" in host:
        match = re.search(r"/job/(?:[^/?#]*-)?(\d+)", path)
        if match:
            return f"https://hk.jobsdb.com/job/{match.group(1)}"
        for key in ("jobId", "job_id", "id"):
            if key in qs and qs[key] and qs[key][0].isdigit():
                return f"https://hk.jobsdb.com/job/{qs[key][0]}"

    # LinkedIn (supports /comm/jobs/view/ID, /jobs/view/slug-ID, and ?currentJobId=...)
    if "linkedin.com" in host:
        match = re.search(r"/(?:comm/)?jobs/view/(?:[^/?#]*-)?(\d+)", path)
        if match:
            return f"https://www.linkedin.com/jobs/view/{match.group(1)}"
        for key in ("currentJobId", "jobId"):
            if key in qs and qs[key] and qs[key][0].isdigit():
                return f"https://www.linkedin.com/jobs/view/{qs[key][0]}"

    clean_query_items = [
        (k, v)
        for k, vals in qs.items()
        if k.lower() not in TRACKING_QUERY_KEYS
        for v in vals
    ]
    clean_query = urlencode(clean_query_items)
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", clean_query, ""))


def _clean_text(text: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _html_fragment_to_text(fragment: str) -> str:
    if not fragment:
        return ""
    soup = BeautifulSoup(fragment, "html.parser")
    return _clean_text(soup.get_text(separator="\n"))


def _extract_from_json_ld(
    soup: BeautifulSoup,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue

        candidates = data if isinstance(data, list) else [data]
        expanded = []
        for item in candidates:
            if isinstance(item, dict) and isinstance(item.get("@graph"), list):
                expanded.extend(item["@graph"])
            else:
                expanded.append(item)

        for obj in expanded:
            if not isinstance(obj, dict):
                continue
            obj_type = obj.get("@type")
            is_job = obj_type == "JobPosting" or (
                isinstance(obj_type, list) and "JobPosting" in obj_type
            )
            if not is_job:
                continue

            title = str(obj.get("title") or "").strip() or None
            org = obj.get("hiringOrganization")
            company = None
            if isinstance(org, dict):
                company = str(org.get("name") or "").strip() or None
            elif isinstance(org, str):
                company = org.strip() or None

            desc_raw = obj.get("description")
            desc = _html_fragment_to_text(str(desc_raw)) if desc_raw else None
            if title or company or desc:
                return title, company, desc
    return None, None, None


def _first_text(soup: BeautifulSoup, selectors: Tuple[str, ...]) -> Optional[str]:
    for sel in selectors:
        node = soup.select_one(sel)
        if node:
            text = _clean_text(node.get_text(separator="\n"))
            if text:
                return text
    return None


def _extract_from_dom(
    soup: BeautifulSoup, final_url: str
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    host = urlparse(final_url).netloc.lower()

    if "jobsdb.com" in host:
        title = _first_text(soup, ('[data-automation="job-detail-title"]', "h1"))
        company = _first_text(soup, ('[data-automation="advertiser-name"]',))
        jd = _first_text(soup, ('[data-automation="jobAdDetails"]', "main"))
        return title, company, jd

    if "linkedin.com" in host:
        title = _first_text(
            soup, ("h1.top-card-layout__title", "h1.topcard__title", "h1")
        )
        company = _first_text(
            soup,
            (
                "a.topcard__org-name-link",
                "span.topcard__flavor",
                ".job-details-jobs-unified-top-card__company-name",
            ),
        )
        jd = _first_text(
            soup,
            (
                "div.show-more-less-html__markup",
                "div.description__text",
                "section.description",
            ),
        )
        return title, company, jd

    title = _first_text(soup, ("h1",))
    jd = _first_text(soup, ("main", "article"))
    return title, None, jd


def _is_blocked_or_login_wall(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in LOGIN_WALL_MARKERS)


async def hydrate_job_from_url(
    job_url: str,
    job_title: str = "",
    company: str = "",
    jd_text: str = "",
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """
    Follow redirects, canonicalize JobsDB/LinkedIn URLs, and fetch full JD,
    real job_title, and company. Never raises on fetch/parse failures.
    """
    clean_url = canonicalize_job_url(job_url)
    final_title = job_title
    final_company = company
    final_jd = jd_text
    jd_hydrated = False

    if not job_url or not job_url.strip().lower().startswith(("http://", "https://")):
        return {
            "job_url": clean_url,
            "job_title": final_title,
            "company": final_company,
            "jd_text": final_jd,
            "jd_hydrated": False,
        }

    fetch_target = (
        clean_url
        if ("hk.jobsdb.com/job/" in clean_url or "linkedin.com/jobs/view/" in clean_url)
        else job_url.strip()
    )

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            headers=DEFAULT_HEADERS,
            timeout=timeout,
        ) as client:
            resp = await client.get(fetch_target)
            resolved_url = str(resp.url)
            clean_url = canonicalize_job_url(resolved_url)

            if (
                clean_url != resolved_url
                and (
                    "hk.jobsdb.com/job/" in clean_url
                    or "linkedin.com/jobs/view/" in clean_url
                )
                and (
                    resp.status_code >= 400
                    or _is_blocked_or_login_wall(resp.text[:2000])
                )
            ):
                resp = await client.get(clean_url)

            if resp.status_code == 200 and resp.text:
                soup = BeautifulSoup(resp.text, "html.parser")
                ld_title, ld_company, ld_jd = _extract_from_json_ld(soup)
                dom_title, dom_company, dom_jd = _extract_from_dom(soup, clean_url)

                extracted_title = ld_title or dom_title
                extracted_company = ld_company or dom_company
                extracted_jd = (
                    ld_jd if (ld_jd and len(ld_jd) >= len(dom_jd or "")) else dom_jd
                )

                if extracted_title and (
                    final_title.strip().lower() in GENERIC_TITLES
                    or len(extracted_title) >= 3
                ):
                    final_title = extracted_title

                if extracted_company and (
                    final_company.strip().lower() in GENERIC_COMPANIES
                    or len(extracted_company) >= 2
                ):
                    final_company = extracted_company

                if (
                    extracted_jd
                    and len(extracted_jd) >= 400
                    and len(extracted_jd) > len(final_jd.strip())
                    and not _is_blocked_or_login_wall(extracted_jd[:500])
                ):
                    final_jd = extracted_jd
                    jd_hydrated = True
    except Exception:
        pass

    return {
        "job_url": clean_url,
        "job_title": final_title,
        "company": final_company,
        "jd_text": final_jd,
        "jd_hydrated": jd_hydrated,
    }