import json
import os
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup

TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "")
IST = timezone(timedelta(hours=5, minutes=30))
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; OTTCalendarBot/1.0)"}

# Source trust order used only when there is a tie in majority vote
SOURCE_PRIORITY = {
    "thirasheela": 3,
    "cinebuds": 2,
    "malayalammoviehub": 1,
}

# Typical IST drop times when a site only lists a date
DEFAULT_PLATFORM_TIMES_IST = {
    "netflix": "12:30",      # Global Netflix drops often land ~12:30/13:30 IST (or 00:00 for regional)
    "prime video": "00:00",
    "jiohotstar": "00:00",
    "sonyliv": "00:00",
    "zee5": "00:00",
    "manoramamax": "00:00",
    "sun nxt": "00:00",
    "saina play": "00:00",
}


def normalize_title(title: str) -> str:
    """Normalize titles so slight formatting differences still match across sites."""
    cleaned = re.sub(r"\(\d{4}\)", "", title.lower())
    cleaned = re.sub(r"[^a-z0-9\s]", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def parse_date(raw: str) -> str | None:
    """Convert common date strings into YYYY-MM-DD."""
    raw = raw.strip()
    for fmt in ("%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def default_time_for_platform(platform: str) -> str:
    p = platform.lower().strip()
    for key, t in DEFAULT_PLATFORM_TIMES_IST.items():
        if key in p:
            return t
    return "00:00"


# ---------------------------------------------------------------------------
# 1. Source Fetchers (Update CSS selectors if a site changes its HTML layout)
# ---------------------------------------------------------------------------
def fetch_cinebuds() -> list[dict]:
    items = []
    try:
        r = requests.get("https://cinebuds.com/ott-release-dates/", headers=HEADERS, timeout=20)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for row in soup.select("table tr"):
            cols = [c.get_text(" ", strip=True) for c in row.find_all("td")]
            if len(cols) >= 4:
                date_str, title, language, platform = cols[0], cols[1], cols[2], cols[3]
                if "malayalam" in language.lower():
                    parsed = parse_date(date_str)
                    if parsed and title:
                        items.append({
                            "title": title,
                            "release_date": parsed,
                            "platform": platform,
                            "source": "cinebuds",
                        })
    except Exception as e:
        print(f"[warn] cinebuds fetch failed: {e}")
    return items


def fetch_thirasheela() -> list[dict]:
    items = []
    try:
        r = requests.get("https://thirasheela.com/releases/ott", headers=HEADERS, timeout=20)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for row in soup.select("table tr"):
            cols = [c.get_text(" ", strip=True) for c in row.find_all("td")]
            if len(cols) >= 3:
                title, date_str, platform = cols[0], cols[1], cols[2]
                parsed = parse_date(date_str)
                if parsed and title:
                    items.append({
                        "title": title,
                        "release_date": parsed,
                        "platform": platform,
                        "source": "thirasheela",
                    })
    except Exception as e:
        print(f"[warn] thirasheela fetch failed: {e}")
    return items


def fetch_malayalammoviehub() -> list[dict]:
    items = []
    try:
        r = requests.get("https://www.malayalammoviehub.com/", headers=HEADERS, timeout=20)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for row in soup.select("table tr"):
            cols = [c.get_text(" ", strip=True) for c in row.find_all("td")]
            if len(cols) >= 3:
                title, platform, date_str = cols[0], cols[1], cols[2]
                parsed = parse_date(date_str)
                if parsed and title:
                    items.append({
                        "title": title,
                        "release_date": parsed,
                        "platform": platform,
                        "source": "malayalammoviehub",
                    })
    except Exception as e:
        print(f"[warn] malayalammoviehub fetch failed: {e}")
    return items


# ---------------------------------------------------------------------------
# 2. Consensus Engine (Majority Vote + Priority Tie-Breaker)
# ---------------------------------------------------------------------------
def pick_best(values_with_source: list[tuple[str, str]]) -> str:
    counts = Counter(val for val, _ in values_with_source)
    max_votes = max(counts.values())
    tied = [val for val, c in counts.items() if c == max_votes]
    if len(tied) == 1:
        return tied[0]
    # Tie-breaker: highest SOURCE_PRIORITY wins
    best_val, best_score = tied[0], -1
    for val, src in values_with_source:
        if val in tied:
            score = SOURCE_PRIORITY.get(src, 0)
            if score > best_score:
                best_val, best_score = val, score
    return best_val


def merge_consensus(raw_items: list[dict]) -> dict[str, dict]:
    grouped = defaultdict(list)
    for item in raw_items:
        key = normalize_title(item["title"])
        if key:
            grouped[key].append(item)

    merged = {}
    for key, entries in grouped.items():
        sources = sorted({e["source"] for e in entries})
        best_title = pick_best([(e["title"], e["source"]) for e in entries])
        best_date = pick_best([(e["release_date"], e["source"]) for e in entries])
        best_platform = pick_best([(e["platform"], e["source"]) for e in entries])

        confidence = "high" if len(sources) >= 2 else "medium"
        merged[key] = {
            "id": key.replace(" ", "-"),
            "title": best_title,
            "release_date": best_date,
            "release_time_ist": default_time_for_platform(best_platform),
            "platform": best_platform,
            "status": "confirmed" if confidence == "high" else "expected",
            "confidence": confidence,
            "sources": sources,
            "source_count": len(sources),
        }
    return merged


# ---------------------------------------------------------------------------
# 3. TMDB Enrichment
# ---------------------------------------------------------------------------
def enrich_with_tmdb(movie: dict) -> dict:
    if not TMDB_API_KEY:
        return movie
    try:
        search = requests.get(
            "https://api.themoviedb.org/3/search/movie",
            params={
                "api_key": TMDB_API_KEY,
                "query": movie["title"],
                "with_original_language": "ml",
                "region": "IN",
            },
            timeout=15,
        )
        search.raise_for_status()
        results = search.json().get("results", [])
        if not results:
            return movie

        top = results[0]
        tmdb_id = top["id"]
        movie["tmdb_id"] = tmdb_id
        movie["overview"] = top.get("overview", "")
        movie["poster_url"] = f"https://image.tmdb.org/t/p/w500{top['poster_path']}" if top.get("poster_path") else None
        movie["backdrop_url"] = f"https://image.tmdb.org/t/p/w780{top['backdrop_path']}" if top.get("backdrop_path") else None
        movie["rating"] = top.get("vote_average")

        # Fetch YouTube trailer if available
        videos = requests.get(
            f"https://api.themoviedb.org/3/movie/{tmdb_id}/videos",
            params={"api_key": TMDB_API_KEY},
            timeout=15,
        ).json().get("results", [])
        for v in videos:
            if v.get("site") == "YouTube" and v.get("type") == "Trailer":
                movie["trailer_url"] = f"https://www.youtube.com/watch?v={v['key']}"
                break
    except Exception as e:
        print(f"[warn] TMDB lookup failed for {movie['title']}: {e}")
    return movie


# ---------------------------------------------------------------------------
# 4. Main Runner
# ---------------------------------------------------------------------------
def main():
    raw = []
    raw.extend(fetch_cinebuds())
    raw.extend(fetch_thirasheela())
    raw.extend(fetch_malayalammoviehub())

    merged = merge_consensus(raw)

    # Apply manual_overrides.json (always wins)
    if os.path.exists("manual_overrides.json"):
        with open("manual_overrides.json", "r", encoding="utf-8") as f:
            overrides = json.load(f)
        for ov in overrides:
            key = normalize_title(ov["title"])
            if key in merged:
                merged[key].update(ov)
            else:
                merged[key] = {
                    "id": key.replace(" ", "-"),
                    "confidence": "high",
                    "sources": ["manual"],
                    "source_count": 1,
                    **ov,
                }

    today_ist = datetime.now(IST).strftime("%Y-%m-%d")
    results = []
    for movie in merged.values():
        movie["availability"] = "streaming" if movie["release_date"] <= today_ist else "upcoming"
        results.append(enrich_with_tmdb(movie))

    results.sort(key=lambda x: x["release_date"])

    output = {
        "updated_at_ist": datetime.now(IST).isoformat(),
        "total_movies": len(results),
        "movies": results,
    }

    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    print(f"Saved {len(results)} movies to releases.json")


if __name__ == "__main__":
    main()
