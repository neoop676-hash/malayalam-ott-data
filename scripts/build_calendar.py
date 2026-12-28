import json
import os
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup

TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "")
IST = timezone(timedelta(hours=5, minutes=30))
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    )
}

SOURCE_PRIORITY = {
    "cinebuds": 3,
    "thirasheela": 2,
    "malayalammoviehub": 1,
}

DEFAULT_PLATFORM_TIMES_IST = {
    "netflix": "12:30",
    "prime video": "00:00",
    "jiohotstar": "00:00",
    "sonyliv": "00:00",
    "zee5": "00:00",
    "manorama max": "00:00",
    "manoramamax": "00:00",
    "sun nxt": "00:00",
    "saina play": "00:00",
    "aha": "00:00",
    "lionsgate play": "00:00",
}

KNOWN_LANGUAGES = [
    "Malayalam",
    "Tamil",
    "Telugu",
    "Hindi",
    "Kannada",
    "English",
    "Bengali",
    "Marathi",
    "Punjabi",
]
KNOWN_LANGUAGES_LOWER = {lang.lower() for lang in KNOWN_LANGUAGES}

LANGUAGE_TO_TMDB = {
    "malayalam": "ml",
    "tamil": "ta",
    "telugu": "te",
    "hindi": "hi",
    "kannada": "kn",
    "english": "en",
    "bengali": "bn",
    "marathi": "mr",
    "punjabi": "pa",
}

TMDB_TO_LANGUAGE = {v: k.title() for k, v in LANGUAGE_TO_TMDB.items()}

DATE_REGEX = re.compile(
    r"(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*(?:\s+\d{4})?)",
    re.IGNORECASE,
)
DUPLICATED_INITIAL_RE = re.compile(r"^([A-Za-z])\s+(?=\1[A-Za-z])")
SERIES_TAG_RE = re.compile(r"\(\s*series\s*\)", re.IGNORECASE)


def normalize_title(title: str) -> str:
    cleaned = re.sub(r"\([^)]*\)", "", title.lower())
    cleaned = re.sub(r"[^a-z0-9\s]", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def clean_scraped_title(raw_title: str) -> tuple[str, str]:
    """Strip avatar/initial badges, 'Also in ...', '(Series)', and baked-in language tags."""
    title = raw_title.strip()
    media_type = "series" if SERIES_TAG_RE.search(title) else "movie"

    title = SERIES_TAG_RE.sub("", title)
    title = re.sub(r"\bAlso in .*", "", title, flags=re.IGNORECASE)
    title = re.sub(
        r"\b(" + "|".join(KNOWN_LANGUAGES) + r")\b",
        "",
        title,
        flags=re.IGNORECASE,
    )
    # Remove duplicated single-letter badge prefix (e.g., "R Raathiri" -> "Raathiri")
    title = DUPLICATED_INITIAL_RE.sub("", title.strip())
    title = re.sub(r"\s+", " ", title).strip(" -·,:")
    return title, media_type


def sanitize_platform(platform_raw: str | None) -> str | None:
    """Return None when the source only provides a language name instead of an OTT service."""
    if not platform_raw:
        return None
    cleaned = platform_raw.strip()
    if not cleaned or cleaned.lower() in KNOWN_LANGUAGES_LOWER:
        return None
    return cleaned


def extract_date(raw: str) -> str | None:
    match = DATE_REGEX.search(raw)
    if not match:
        return None
    date_part = match.group(1)
    has_year = bool(re.search(r"\d{4}", date_part))
    if not has_year:
        now = datetime.now(IST)
        year = now.year
        if now.month >= 11 and re.search(r"\bJan\b", date_part, re.I):
            year += 1
        date_part = f"{date_part} {year}"
    for fmt in ("%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(date_part, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def detect_languages(text: str, default: str = "Unknown") -> tuple[str, list[str]]:
    found = []
    for lang in KNOWN_LANGUAGES:
        if re.search(rf"\b{lang}\b", text, re.IGNORECASE):
            found.append(lang)
    if not found:
        return default, []
    return found[0], found[1:]


def default_time_for_platform(platform: str | None) -> str:
    if not platform:
        return "00:00"
    p = platform.lower().strip()
    for key, t in DEFAULT_PLATFORM_TIMES_IST.items():
        if key in p:
            return t
    return "00:00"


# ---------------------------------------------------------------------------
# 1. Source Fetchers (All Languages)
# ---------------------------------------------------------------------------
def fetch_cinebuds() -> list[dict]:
    items = []
    url = "https://cinebuds.com/ott-release-dates/"
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for row in soup.select("table tr"):
            tds = row.find_all("td")
            if len(tds) < 3:
                continue

            cols = [c.get_text(" ", strip=True) for c in tds]
            date_raw, title_raw = cols[0], cols[1]
            parsed = extract_date(date_raw)
            if not parsed or not title_raw:
                continue

            # If there is a 4th column, Cinebuds often puts Language in cols[2] and Platform in cols[3]
            platform_raw = cols[3] if len(cols) >= 4 else cols[2]
            platform = sanitize_platform(platform_raw)

            primary_lang, dubs = detect_languages(" ".join(cols[1:]), default="Unknown")
            title, media_type = clean_scraped_title(title_raw)
            if title:
                items.append({
                    "title": title,
                    "media_type": media_type,
                    "release_date": parsed,
                    "platform": platform,
                    "language": primary_lang,
                    "dubbed_languages": dubs,
                    "source": "cinebuds",
                })
    except Exception as e:
        print(f"[warn] cinebuds fetch failed: {e}")
    print(f"[info] cinebuds found {len(items)} items")
    return items


def fetch_thirasheela() -> list[dict]:
    items = []
    url = "https://thirasheela.com/releases/ott"
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for row in soup.select("table tr"):
            cols = [c.get_text(" ", strip=True) for c in row.find_all("td")]
            if len(cols) >= 3:
                parsed = None
                date_idx = -1
                for i, col in enumerate(cols):
                    d = extract_date(col)
                    if d:
                        parsed = d
                        date_idx = i
                        break
                if parsed and date_idx >= 2:
                    row_text = " ".join(cols)
                    primary_lang, dubs = detect_languages(row_text, default="Malayalam")
                    raw_title = re.sub(r"\b(Coming|Released|Confirmed|Expected)\b", "", cols[0], flags=re.I).strip()
                    title, media_type = clean_scraped_title(raw_title)
                    platform = sanitize_platform(cols[1])
                    if title:
                        items.append({
                            "title": title,
                            "media_type": media_type,
                            "release_date": parsed,
                            "platform": platform,
                            "language": primary_lang,
                            "dubbed_languages": dubs,
                            "source": "thirasheela",
                        })
    except Exception as e:
        print(f"[warn] thirasheela fetch failed: {e}")
    print(f"[info] thirasheela found {len(items)} items")
    return items


def fetch_malayalammoviehub() -> list[dict]:
    items = []
    url = "https://www.malayalammoviehub.com/"
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for row in soup.select("table tr"):
            cols = [c.get_text(" ", strip=True) for c in row.find_all("td")]
            if len(cols) >= 3:
                parsed = None
                for col in cols:
                    d = extract_date(col)
                    if d:
                        parsed = d
                        break
                if parsed:
                    title, media_type = clean_scraped_title(cols[0])
                    platform = sanitize_platform(cols[1])
                    if title:
                        items.append({
                            "title": title,
                            "media_type": media_type,
                            "release_date": parsed,
                            "platform": platform,
                            "language": "Malayalam",
                            "dubbed_languages": [],
                            "source": "malayalammoviehub",
                        })
    except Exception as e:
        print(f"[warn] malayalammoviehub fetch failed: {e}")
    print(f"[info] malayalammoviehub found {len(items)} items")
    return items


# ---------------------------------------------------------------------------
# 2. Consensus Engine (Majority Vote + Priority Tie-Breaker)
# ---------------------------------------------------------------------------
def pick_best(values_with_source: list[tuple[str, str]]) -> str | None:
    filtered = [(val, src) for val, src in values_with_source if val]
    if not filtered:
        return None
    counts = Counter(val for val, _ in filtered)
    max_votes = max(counts.values())
    tied = [val for val, c in counts.items() if c == max_votes]
    if len(tied) == 1:
        return tied[0]
    best_val, best_score = tied[0], -1
    for val, src in filtered:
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
        best_title = pick_best([(e["title"], e["source"]) for e in entries]) or key.title()
        best_date = pick_best([(e["release_date"], e["source"]) for e in entries])
        best_platform = pick_best([(e["platform"], e["source"]) for e in entries])
        best_type = pick_best([(e.get("media_type", "movie"), e["source"]) for e in entries]) or "movie"
        known_langs = [(e["language"], e["source"]) for e in entries if e["language"] != "Unknown"]
        best_language = pick_best(known_langs) if known_langs else "Unknown"
        dubs = sorted({d for e in entries for d in e.get("dubbed_languages", []) if d != best_language})

        confidence = "high" if len(sources) >= 2 else "medium"
        merged[key] = {
            "id": key.replace(" ", "-"),
            "title": best_title,
            "media_type": best_type,
            "language": best_language,
            "dubbed_languages": dubs,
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
# 3. TMDB Enrichment (Validated by Language + Release Year)
# ---------------------------------------------------------------------------
def enrich_with_tmdb(movie: dict) -> dict:
    if not TMDB_API_KEY:
        return movie
    try:
        endpoint = "tv" if movie.get("media_type") == "series" else "movie"
        expected_lang = LANGUAGE_TO_TMDB.get(movie.get("language", "").lower())
        expected_year = int(movie["release_date"][:4]) if movie.get("release_date") else None

        search = requests.get(
            f"https://api.themoviedb.org/3/search/{endpoint}",
            params={
                "api_key": TMDB_API_KEY,
                "query": movie["title"],
                "region": "IN",
            },
            timeout=15,
        )
        search.raise_for_status()
        results = search.json().get("results", [])

        top = None
        for cand in results:
            cand_lang = cand.get("original_language")
            cand_date = cand.get("release_date") or cand.get("first_air_date") or ""
            cand_year = int(cand_date[:4]) if len(cand_date) >= 4 else None

            lang_ok = (expected_lang is None) or (cand_lang == expected_lang)
            year_ok = (
                expected_year is None
                or cand_year is None
                or abs(cand_year - expected_year) <= 1
            )
            if lang_ok and year_ok:
                top = cand
                break

        if not top:
            return movie

        tmdb_id = top["id"]
        movie["tmdb_id"] = tmdb_id
        movie["overview"] = top.get("overview", "")
        movie["poster_url"] = (
            f"https://image.tmdb.org/t/p/w500{top['poster_path']}"
            if top.get("poster_path")
            else None
        )
        movie["backdrop_url"] = (
            f"https://image.tmdb.org/t/p/w780{top['backdrop_path']}"
            if top.get("backdrop_path")
            else None
        )
        movie["rating"] = top.get("vote_average")

        if movie.get("language") == "Unknown" and top.get("original_language"):
            movie["language"] = TMDB_TO_LANGUAGE.get(top["original_language"], "Unknown")

        videos = requests.get(
            f"https://api.themoviedb.org/3/{endpoint}/{tmdb_id}/videos",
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


def deduplicate_by_tmdb(results: list[dict]) -> list[dict]:
    """Merge duplicate entries that resolved to the same (tmdb_id, release_date)."""
    deduped = {}
    passthrough = []
    for m in results:
        tid = m.get("tmdb_id")
        if not tid:
            passthrough.append(m)
            continue
        key = (tid, m.get("release_date"))
        if key not in deduped:
            deduped[key] = m
        else:
            existing = deduped[key]
            existing["sources"] = sorted(set(existing.get("sources", []) + m.get("sources", [])))
            existing["source_count"] = len(existing["sources"])
            if existing["source_count"] >= 2:
                existing["confidence"] = "high"
                existing["status"] = "confirmed"
            if not existing.get("platform") and m.get("platform"):
                existing["platform"] = m["platform"]
            if not existing.get("poster_url") and m.get("poster_url"):
                existing["poster_url"] = m["poster_url"]
            if not existing.get("backdrop_url") and m.get("backdrop_url"):
                existing["backdrop_url"] = m["backdrop_url"]
            if not existing.get("trailer_url") and m.get("trailer_url"):
                existing["trailer_url"] = m["trailer_url"]
    return list(deduped.values()) + passthrough


def deduplicate_by_title_prefix(results: list[dict]) -> list[dict]:
    """Merge entries on the same release_date when one normalized title starts with the other."""
    results.sort(
        key=lambda m: (
            bool(m.get("tmdb_id")),
            bool(m.get("poster_url")),
            bool(m.get("platform")),
            len(m.get("title", "")),
        ),
        reverse=True,
    )
    kept = []
    for m in results:
        norm = normalize_title(m.get("title", ""))
        rdate = m.get("release_date")
        matched = None
        for existing in kept:
            if existing.get("release_date") != rdate:
                continue
            ex_norm = normalize_title(existing.get("title", ""))
            short, long = (norm, ex_norm) if len(norm) <= len(ex_norm) else (ex_norm, norm)
            if len(short) >= 12 and long.startswith(short + " "):
                matched = existing
                break
        if matched:
            matched["sources"] = sorted(set(matched.get("sources", []) + m.get("sources", [])))
            matched["source_count"] = len(matched["sources"])
            if matched["source_count"] >= 2:
                matched["confidence"] = "high"
                matched["status"] = "confirmed"
            if not matched.get("platform") and m.get("platform"):
                matched["platform"] = m["platform"]
            if m.get("language") and m["language"] != matched.get("language"):
                dubs = set(matched.get("dubbed_languages", []))
                dubs.add(m["language"])
                matched["dubbed_languages"] = sorted(dubs)
        else:
            kept.append(m)
    return kept


# ---------------------------------------------------------------------------
# 4. Main Runner (Saves lightweight releases.json + auto data/YYYY.json)
# ---------------------------------------------------------------------------
def main():
    raw = []
    raw.extend(fetch_cinebuds())
    raw.extend(fetch_thirasheela())
    raw.extend(fetch_malayalammoviehub())

    merged = merge_consensus(raw)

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
                    "dubbed_languages": [],
                    **ov,
                }

    now_ist = datetime.now(IST)
    today_ist = now_ist.strftime("%Y-%m-%d")
    results = []
    for movie in merged.values():
        movie["availability"] = "streaming" if movie["release_date"] <= today_ist else "upcoming"
        results.append(enrich_with_tmdb(movie))

    results = deduplicate_by_tmdb(results)
    results = deduplicate_by_title_prefix(results)
    results.sort(key=lambda x: x["release_date"], reverse=True)

    # 1. Lightweight releases.json (upcoming + last 60 days)
    cutoff = (now_ist - timedelta(days=60)).strftime("%Y-%m-%d")
    active = [m for m in results if m["release_date"] >= cutoff]
    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(
            {
                "updated_at_ist": now_ist.isoformat(),
                "total_movies": len(active),
                "movies": active,
            },
            f,
            indent=2,
            ensure_ascii=False,
        )

    # 2. Auto-create & merge into data/YYYY.json for each year
    os.makedirs("data", exist_ok=True)
    by_year = defaultdict(list)
    for m in results:
        year = m["release_date"][:4]
        by_year[year].append(m)

    for year, year_movies in by_year.items():
        path = os.path.join("data", f"{year}.json")
        existing = {}
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                for old_m in json.load(f).get("movies", []):
                    # Skip legacy dirty entries with duplicated leading initials so they don't stick around
                    if DUPLICATED_INITIAL_RE.search(old_m.get("title", "")):
                        continue
                    old_m["platform"] = sanitize_platform(old_m.get("platform"))
                    existing[old_m["id"]] = old_m

        for m in year_movies:
            existing[m["id"]] = m

        merged_year = deduplicate_by_tmdb(list(existing.values()))
        merged_year = deduplicate_by_title_prefix(merged_year)
        merged_year.sort(key=lambda x: x["release_date"], reverse=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "year": int(year),
                    "updated_at_ist": now_ist.isoformat(),
                    "total_movies": len(merged_year),
                    "movies": merged_year,
                },
                f,
                indent=2,
                ensure_ascii=False,
            )

    print(f"Saved {len(active)} active movies to releases.json and updated years: {sorted(by_year.keys())}")


if __name__ == "__main__":
    main()
