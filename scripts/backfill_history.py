import json
import os
import re
from collections import defaultdict
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup

IST = timezone(timedelta(hours=5, minutes=30))
HEADERS = {"User-Agent": "Mozilla/5.0"}
DATE_REGEX = re.compile(
    r"(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})",
    re.IGNORECASE,
)

def normalize_title(title: str) -> str:
    cleaned = re.sub(r"\([^)]*\)", "", title.lower())
    cleaned = re.sub(r"[^a-z0-9\s]", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()

def extract_full_date(raw: str) -> str | None:
    m = DATE_REGEX.search(raw)
    if not m:
        return None
    for fmt in ("%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(m.group(1), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None

def main():
    url = "https://cinebuds.com/malayalam-movies-ott-release-dates/"
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")

    by_year = defaultdict(dict)
    for row in soup.select("table tr"):
        cols = [c.get_text(" ", strip=True) for c in row.find_all("td")]
        if len(cols) >= 3:
            title, date_raw, platform = cols[0], cols[1], cols[2]
            parsed = extract_full_date(date_raw)
            if parsed and title and platform:
                year = parsed[:4]
                key = normalize_title(title).replace(" ", "-")
                by_year[year][key] = {
                    "id": key,
                    "title": title.strip(),
                    "language": "Malayalam",
                    "dubbed_languages": [],
                    "release_date": parsed,
                    "release_time_ist": "00:00",
                    "platform": platform.strip(),
                    "status": "confirmed",
                    "confidence": "medium",
                    "sources": ["cinebuds_archive"],
                    "source_count": 1,
                    "availability": "streaming",
                }

    os.makedirs("data", exist_ok=True)
    now_ist = datetime.now(IST).isoformat()
    for year, movies_dict in by_year.items():
        path = os.path.join("data", f"{year}.json")
        existing = {}
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                for old_m in json.load(f).get("movies", []):
                    existing[old_m["id"]] = old_m
        existing.update(movies_dict)
        merged = sorted(existing.values(), key=lambda x: x["release_date"], reverse=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "year": int(year),
                    "updated_at_ist": now_ist,
                    "total_movies": len(merged),
                    "movies": merged,
                },
                f,
                indent=2,
                ensure_ascii=False,
            )
        print(f"Saved {len(merged)} movies to {path}")

if __name__ == "__main__":
    main()
