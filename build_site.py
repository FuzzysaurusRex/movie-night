#!/usr/bin/env python3
"""
build_site.py — Static Site Generator for Wednesday Movie Night Hub

Reads directly from /home/Jake/Documents/Everything Else/Projects/Movie Night
via MovieNightEngine (zero duplicated math), validates 2027 bounty claims,
strips all PII/paths, and writes docs/data.json, docs/index.html, and
docs/robots.txt.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.dont_write_bytecode = True

DEFAULT_MOVIE_DIR = str(Path.home() / "Documents/Everything Else/Projects/Movie Night")
SKILL_SCRIPTS = Path.home() / ".gemini/config/skills/movie-night-lookup/scripts"
REPO_DIR = Path(__file__).resolve().parent
for _p in (str(SKILL_SCRIPTS), str(REPO_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from movie_lookup import (  # noqa: E402
    DEFAULT_HUB_URL,
    MovieNightEngine,
    _is_competition_record,
)
from omdb_ratings import DEFAULT_CACHE_PATH, OMDbCache, make_cache_key  # noqa: E402

TEMPLATE_PATH = REPO_DIR / "template.html"
DOCS_DIR = REPO_DIR / "docs"
DATA_PLACEHOLDER = "__MOVIE_NIGHT_DATA__"
OVERVIEW_RE = re.compile(r"\*\*Overview:\*\*\s*(.+?)(?:\n\s*\n|\Z)", re.S)


def _extract_overview(note_path: Optional[str]) -> Optional[str]:
    if not note_path:
        return None
    p = Path(note_path)
    if not p.is_file():
        return None
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    m = OVERVIEW_RE.search(text)
    if not m:
        return None
    cleaned = " ".join(m.group(1).strip().split())
    return cleaned or None


def _sanitize_movie(
    rec: Dict[str, Any],
    bounty_titles: Dict[str, str],
    omdb_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    b_slug = rec.get("bounty")
    b_label = bounty_titles.get(b_slug.lower(), b_slug) if isinstance(b_slug, str) else None
    ratings = {str(k): round(float(v), 2) for k, v in (rec.get("ratings") or {}).items()}
    meta = omdb_meta or {}
    avg_val = round(rec["avg"], 2) if rec.get("avg") is not None else None
    imdb_rating = meta.get("imdb_rating")
    imdb_rating = round(float(imdb_rating), 1) if imdb_rating is not None else None
    rt_raw = meta.get("rt_rating")
    rt_rating = int(rt_raw) if rt_raw is not None else None
    imdb_delta = round(avg_val - imdb_rating, 2) if (avg_val is not None and imdb_rating is not None) else None
    plot = _extract_overview(rec.get("path")) or str(meta.get("plot") or "").strip()
    return {
        "title": str(rec.get("title") or ""),
        "date": str(rec.get("date") or ""),
        "picker": rec.get("picker") or None,
        "year": str(rec.get("year") or "").strip(),
        "director": str(rec.get("director") or "").strip(),
        "genre": str(rec.get("genre") or "").strip(),
        "imdb_id": str(rec.get("id") or "").strip() or None,
        "imdb_rating": imdb_rating,
        "rt_rating": rt_rating,
        "imdb_delta": imdb_delta,
        "plot": plot,
        "bounty_id": b_slug,
        "bounty_title": b_label,
        "avg": avg_val,
        "stdev": round(rec.get("stdev", 0.0), 2),
        "turnout": int(rec.get("turnout", 0)),
        "ratings": ratings,
    }


def _genre_counts(recs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    counter: Counter[str] = Counter()
    for r in recs:
        raw = r.get("genre")
        if not raw:
            continue
        parts = raw if isinstance(raw, list) else str(raw).split(",")
        for g in parts:
            name = str(g).strip()
            if name:
                counter[name] += 1
    return [{"genre": g, "count": c} for g, c in counter.most_common(12)]


def _sanitize_award_movie(entry: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not entry:
        return None
    return {
        "title": str(entry.get("title") or ""),
        "picker": entry.get("picker") or "Group",
        "date": str(entry.get("date") or ""),
        "avg": round(float(entry["avg"]), 2) if entry.get("avg") is not None else None,
        "stdev": round(float(entry.get("stdev", 0.0)), 2),
        "turnout": int(entry.get("turnout", 0)),
    }


def _build_season_bundle(engine: MovieNightEngine, year_key: str) -> Dict[str, Any]:
    y_arg = year_key if year_key != "all" else "all"
    recs = engine.filter_by_year(y_arg)
    summary = engine.get_summary(y_arg)
    awards = engine.get_awards(y_arg)
    bounty_info = engine.get_bounties(year=y_arg if y_arg != "all" else "all")
    q = engine.calculate_queue()
    debuts = []
    for p, info in q["debut_picks"].items():
        if year_key == "all" or str(info.get("date", "")).startswith(year_key):
            debuts.append({"picker": p, **info})
    debuts.sort(key=lambda x: x.get("date", ""))

    return {
        "label": "All Time" if year_key == "all" else year_key,
        "summary": summary,
        "pickers": engine.get_picker_leaderboard(y_arg),
        "critics": engine.get_critic_leaderboard(y_arg),
        "attendance": engine.get_attendance(y_arg, exclude_hosts=False),
        "debuts": debuts,
        "genres": _genre_counts(recs),
        "awards": {
            "highest_rated_movie": _sanitize_award_movie(awards["highest_rated_movie"]["winner"]),
            "lowest_rated_movie": _sanitize_award_movie(awards["lowest_rated_movie"]["winner"]),
            "most_attendance": awards["most_attendance"]["winner"],
            "best_taste": awards["picker_awards"]["highest_avg"]["winner"],
            "worst_taste": awards["picker_awards"]["lowest_avg"]["winner"],
            "easiest_critic": awards["critic_awards"]["highest_avg"]["winner"],
            "hardest_critic": awards["critic_awards"]["lowest_avg"]["winner"],
            "hive_mind": awards["hive_mind"]["winner"],
            "franchise_award": awards["franchise_award"]["winner"],
            "time_traveler": awards["time_traveler"]["winner"],
            "bounty_hunter": bounty_info["leaderboard"][0] if bounty_info["leaderboard"] else None,
            "controversial_movie": _sanitize_award_movie(awards["controversial_movie"]),
            "consensus_movie": _sanitize_award_movie(awards["consensus_movie"]),
            "box_office_screening": _sanitize_award_movie(awards["box_office_screening"]),
            "iron_streak": awards["iron_streak"]["winner"],
        },
    }


def _assert_no_pii(payload_json: str) -> None:
    forbidden = ["/home/", "/var/home/", "/Users/", "@"]
    for token in forbidden:
        if token in payload_json:
            raise ValueError(f"PII/path scrub failed: found forbidden token {token!r} in generated JSON")


def build_payload(
    movie_dir: str = DEFAULT_MOVIE_DIR,
    hub_url: str = DEFAULT_HUB_URL,
    allow_errors: bool = False,
    fetch_omdb: bool = True,
    omdb_cache_path: Path = DEFAULT_CACHE_PATH,
) -> Dict[str, Any]:
    engine = MovieNightEngine(movie_dir)
    bounties_2027 = engine.get_bounties(year="2027")
    if bounties_2027["errors"] and not allow_errors:
        joined = "\n  - ".join(bounties_2027["errors"])
        raise ValueError(f"Bounty validation failed:\n  - {joined}")

    b_titles = {b["id"].lower(): b["title"] for b in bounties_2027["bounties"]}
    comp_recs = [r for r in engine.records if _is_competition_record(r)]

    nxt_cfg = engine.load_next_screening()
    sched = nxt_cfg.get("schedule") or {}
    nxt = dict(nxt_cfg.get("next_screening") or {})
    if nxt.get("bounty_claim"):
        b_id = str(nxt["bounty_claim"]).strip().lower()
        nxt["bounty_title"] = b_titles.get(b_id, nxt["bounty_claim"])
    else:
        nxt["bounty_title"] = ""

    omdb_reqs: List[Dict[str, Any]] = []
    rec_keys: List[str] = []
    ordered_recs = list(reversed(comp_recs))
    for r in ordered_recs:
        k = make_cache_key(r.get("id"), r.get("title"), str(r.get("year") or ""))
        rec_keys.append(k)
        omdb_reqs.append({
            "key": k,
            "imdb_id": str(r.get("id") or "").strip() or None,
            "title": str(r.get("title") or "").strip() or None,
            "year": str(r.get("year") or "").strip() or None,
        })

    nxt_movie = str(nxt.get("movie") or "").strip()
    nxt_is_picked = bool(nxt_movie) and nxt_movie.upper() != "TBD"
    nxt_key: Optional[str] = None
    if nxt_is_picked:
        nxt_key = make_cache_key(nxt.get("imdb_id"), nxt_movie, str(nxt.get("year") or ""))
        omdb_reqs.append({
            "key": nxt_key,
            "imdb_id": str(nxt.get("imdb_id") or "").strip() or None,
            "title": nxt_movie,
            "year": str(nxt.get("year") or "").strip() or None,
        })

    omdb_map = OMDbCache(omdb_cache_path).resolve_batch(omdb_reqs, fetch_online=fetch_omdb)
    movies = [
        _sanitize_movie(r, b_titles, omdb_map.get(k))
        for r, k in zip(ordered_recs, rec_keys)
    ]
    latest = movies[0] if movies else None

    if nxt_is_picked and nxt_key:
        n_meta = omdb_map.get(nxt_key) or {}
        n_imdb = n_meta.get("imdb_rating")
        n_rt = n_meta.get("rt_rating")
        nxt["imdb_rating"] = round(float(n_imdb), 1) if n_imdb is not None else None
        nxt["rt_rating"] = int(n_rt) if n_rt is not None else None
        explicit_plot = str(nxt.get("plot") or "").strip()
        nxt["plot"] = explicit_plot or str(n_meta.get("plot") or "").strip()
        if not nxt.get("imdb_id") and n_meta.get("imdb_id"):
            nxt["imdb_id"] = n_meta["imdb_id"]
    else:
        nxt["imdb_rating"] = None
        nxt["rt_rating"] = None
        nxt["plot"] = ""

    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "hub_url": hub_url,
        "schedule": {
            "day": str(sched.get("day", "Wednesday")),
            "doors_time": str(sched.get("doors_time", "6:30 PM")),
            "start_time": str(sched.get("start_time", "7:00 PM")),
            "runtime_target_min": int(sched.get("runtime_target_min", 130) or 130),
        },
        "rules": {
            "bounty_season": "2027",
            "max_bounties_per_movie": 1,
            "points_per_bounty": 1,
            "tie_breaker": "Highest average room score across that picker's bounty picks",
            "feature_baseline": "Standalone narrative feature > 40 min with a theatrical, festival, or official streaming release (TV movies count).",
            "excluded": "No documentaries, TV series/episodes/mini-series, stand-up specials, recorded stage plays/concerts, or recap/compilation films.",
        },
        "next_screening": nxt,
        "latest_screening": latest,
        "queue": engine.calculate_queue(),
        "bounties_2027": bounties_2027,
        "movies": movies,
        "seasons": {
            "2027": _build_season_bundle(engine, "2027"),
            "2026": _build_season_bundle(engine, "2026"),
            "all": _build_season_bundle(engine, "all"),
        },
    }
    _assert_no_pii(json.dumps(payload, ensure_ascii=False))
    return payload


def write_site(
    movie_dir: str = DEFAULT_MOVIE_DIR,
    docs_dir: Path = DOCS_DIR,
    template_path: Path = TEMPLATE_PATH,
    hub_url: str = DEFAULT_HUB_URL,
    allow_errors: bool = False,
    fetch_omdb: bool = True,
    omdb_cache_path: Path = DEFAULT_CACHE_PATH,
) -> Dict[str, Any]:
    payload = build_payload(
        movie_dir=movie_dir,
        hub_url=hub_url,
        allow_errors=allow_errors,
        fetch_omdb=fetch_omdb,
        omdb_cache_path=omdb_cache_path,
    )
    docs_dir.mkdir(parents=True, exist_ok=True)

    json_pretty = json.dumps(payload, indent=2, ensure_ascii=False)
    _assert_no_pii(json_pretty)
    (docs_dir / "data.json").write_text(json_pretty + "\n", encoding="utf-8")

    # Escape </script> safely for inline embedding
    json_embed = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    tpl = template_path.read_text(encoding="utf-8")
    if DATA_PLACEHOLDER not in tpl:
        raise ValueError(f"Template missing placeholder {DATA_PLACEHOLDER}")
    html_out = tpl.replace(DATA_PLACEHOLDER, json_embed, 1)
    (docs_dir / "index.html").write_text(html_out, encoding="utf-8")

    (docs_dir / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the static Movie Night web hub")
    parser.add_argument("--movie-dir", default=DEFAULT_MOVIE_DIR, help="Path to Obsidian Movie Night folder")
    parser.add_argument("--docs-dir", default=str(DOCS_DIR), help="Output directory for static site")
    parser.add_argument("--url", default=DEFAULT_HUB_URL, help="Public hub URL")
    parser.add_argument("--allow-errors", action="store_true", help="Proceed even if bounty validation reports errors")
    parser.add_argument("--no-fetch", action="store_true", help="Use cached OMDb metadata only (no network calls)")
    args = parser.parse_args()

    payload = write_site(
        movie_dir=args.movie_dir,
        docs_dir=Path(args.docs_dir),
        hub_url=args.url,
        allow_errors=args.allow_errors,
        fetch_omdb=not args.no_fetch,
    )
    b = payload["bounties_2027"]
    print(
        f"Built {args.docs_dir}/index.html | {len(payload['movies'])} screenings | "
        f"2027 bounties: {b['claimed_count']}/{b['total']} claimed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
