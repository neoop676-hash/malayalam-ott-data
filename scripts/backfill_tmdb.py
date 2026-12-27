import json
import os
import re
import time
from datetime import datetime, timezone, timedelta
import requests

TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "")
if not TMDB_API_KEY:
    raise SystemExit("Error: TMDB_API_KEY environment variable is not set.")

IST = timezone(timedelta(hours=5, minutes=30))

# Years to backfill
YEARS = [2021, 2022, 2023, 2024]

# TMDB ISO 639-1 language codes -> Display names
INDIAN_LANGUAGES = {
    "ml": "Malayalam",
    "ta": "Tamil",
    "te": "Telugu",
    "hi": "Hindi",
    "kn": "Kannada",
    "bn": "Bengali",
    "mr": "Marathi",
    "pa": "Punjabi",
}

# Max pages per language per year (20 movies per page; 5 pages = top 100 movies per language/year)
MAX_PAGES_PER_LANG = 5


def normalize_id(title: str) -> str:
    cleaned = re.sub(r"\([^)]*\)", "", title.lower())
    cleaned = re.sub(r"[^a-z0-9\s]", "", cleaned)
    return re.sub(r"\s+", "-", cleaned.strip())


def fetch_movies_for_year_lang(year: int, lang_code: str, lang_name: str) -> list[dict]:
    """Fetch top movies for a given year and Indian language from TMDB Discover API."""
    movies = []
    url = "https://api.themoviedb.org/3/discover/movie"

    for page in range(1, MAX_PAGES_PER_LANG + 1):
        params = {
            "api_key": TMDB_API_KEY,
            "with_original_language": lang_code,
            "primary_release_date.gte": f"{year}-01-01",
            "primary_release_date.lte": f"{year}-12-31",
            "sort_by": "popularity.desc",
            "include_adult": "false",
            "region": "IN",
            "page": page,
        }
        try:
            r = requests.get(url, params=params, timeout=20)
            if r.status_code == 429:
                time.sleep(2)
                r = requests.get(url, params=params, timeout=20)
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            print(f"[warn] Failed {year} {lang_name} page {page}: {e}")
            break

        results = data.get("results", [])
        if not results:
            break

        for top in results:
            title = top.get("title") or top.get("original_title") or ""
            release_date = top.get("release_date") or f"{year}-01-01"
            if not title:
                continue

            movies.append({
                "id": normalize_id(title),
                "title": title,
                "language": lang_name,
                "dubbed_languages": [],
                "release_date": release_date,
                "release_time_ist": "00:00",
                "platform": "TMDB Catalog",
                "status": "confirmed",
                "confidence": "medium",
                "sources": ["tmdb_backfill"],
                "source_count": 1,
                "availability": "streaming",
                "tmdb_id": top.get("id"),
                "overview": top.get("overview", ""),
                "poster_url": (
                    f"https://image.tmdb.org/t/p/w500{top['poster_path']}"
                    if top.get("poster_path")
                    else None
                ),
                "backdrop_url": (
                    f"https://image.tmdb.org/t/p/w780{top['backdrop_path']}"
                    if top.get("backdrop_path")
                    else None
                ),
                "rating": top.get("vote_average"),
            })

        total_pages = data.get("total_pages", 1)
        if page >= total_pages:
            break

        # Light throttle to stay well under TMDB rate limits
        time.sleep(0.15)

    return movies


def main():
    os.makedirs("data", exist_ok=True)
    now_ist = datetime.now(IST).isoformat()

    for year in YEARS:
        path = os.path.join("data", f"{year}.json")
        existing = {}

        # Preserve any existing entries (e.g., Cinebuds/Thirasheela OTT dates)
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                for old_m in json.load(f).get("movies", []):
                    existing[old_m["id"]] = old_m

        added = 0
        for lang_code, lang_name in INDIAN_LANGUAGES.items():
            fetched = fetch_movies_for_year_lang(year, lang_code, lang_name)
            for m in fetched:
                # Never overwrite an existing scraped OTT entry with TMDB backfill
                if m["id"] not in existing:
                    existing[m["id"]] = m
                    added += 1
            print(f"[info] {year} - {lang_name}: fetched {len(fetched)} movies")

        merged_year = sorted(existing.values(), key=lambda x: x["release_date"], reverse=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "year": year,
                    "updated_at_ist": now_ist,
                    "total_movies": len(merged_year),
                    "movies": merged_year,
                },
                f,
                indent=2,
                ensure_ascii=False,
            )
        print(f"[done] Saved {len(merged_year)} total movies to {path} (+{added} new)")


if __name__ == "__main__":
    main()
