#!/usr/bin/env python3
"""
omdb_ratings.py — Local cached OMDb fetcher for IMDb rating, Rotten Tomatoes score, and plot.

Reads the API key from OMDB_API_KEY env var or Obsidian Media DB plugin config.
Never logs, returns, or writes the API key into cache or site output.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_CACHE_PATH = Path(__file__).resolve().parent / "omdb_cache.json"
DEFAULT_MEDIA_DB_CONFIG = (
    Path.home() / "Documents/Everything Else/.obsidian/plugins/obsidian-media-db-plugin/data.json"
)
EMPTY_META: Dict[str, Any] = {
    "imdb_id": None,
    "imdb_rating": None,
    "rt_rating": None,
    "plot": None,
}


def make_cache_key(
    imdb_id: Optional[str] = None,
    title: Optional[str] = None,
    year: Optional[str] = None,
) -> str:
    cleaned_id = str(imdb_id or "").strip()
    if cleaned_id:
        return cleaned_id
    t = str(title or "").strip().lower()
    y = str(year or "").strip()
    return f"title:{t}|{y}"


def load_omdb_api_key(config_path: Path = DEFAULT_MEDIA_DB_CONFIG) -> Optional[str]:
    env_key = os.environ.get("OMDB_API_KEY", "").strip()
    if env_key:
        return env_key
    if not config_path.is_file():
        return None
    try:
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        val = str(cfg.get("OMDbKeyId") or "").strip()
        return val or None
    except (OSError, json.JSONDecodeError):
        return None


def parse_omdb_response(raw: Dict[str, Any]) -> Dict[str, Any]:
    imdb_id_raw = str(raw.get("imdbID") or "").strip()
    imdb_id = imdb_id_raw if imdb_id_raw and imdb_id_raw != "N/A" else None

    imdb_rating: Optional[float] = None
    rating_raw = str(raw.get("imdbRating") or "").strip()
    if rating_raw and rating_raw != "N/A":
        try:
            imdb_rating = round(float(rating_raw), 1)
        except ValueError:
            imdb_rating = None

    rt_rating: Optional[int] = None
    for entry in raw.get("Ratings") or []:
        if isinstance(entry, dict) and entry.get("Source") == "Rotten Tomatoes":
            val = str(entry.get("Value") or "").strip()
            if val.endswith("%"):
                try:
                    rt_rating = int(val.rstrip("%").strip())
                except ValueError:
                    rt_rating = None
            break

    plot_raw = str(raw.get("Plot") or "").strip()
    plot = plot_raw if plot_raw and plot_raw != "N/A" else None

    return {
        "imdb_id": imdb_id,
        "imdb_rating": imdb_rating,
        "rt_rating": rt_rating,
        "plot": plot,
    }


def _fetch_one(
    api_key: str,
    imdb_id: Optional[str],
    title: Optional[str],
    year: Optional[str],
    timeout: int = 10,
) -> Optional[Dict[str, Any]]:
    params: Dict[str, str] = {"apikey": api_key}
    if imdb_id:
        params["i"] = imdb_id
    elif title:
        params["t"] = title
        if year:
            params["y"] = str(year).strip()
    else:
        return None

    url = f"https://www.omdbapi.com/?{urllib.parse.urlencode(params)}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("Response") == "True":
                return parse_omdb_response(data)
            return None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
            if attempt >= 2:
                return None
    return None


class OMDbCache:
    def __init__(
        self,
        cache_path: Path = DEFAULT_CACHE_PATH,
        config_path: Path = DEFAULT_MEDIA_DB_CONFIG,
    ) -> None:
        self.cache_path = Path(cache_path)
        self.config_path = Path(config_path)
        self._data: Dict[str, Dict[str, Any]] = self._load()

    def _load(self) -> Dict[str, Dict[str, Any]]:
        if not self.cache_path.is_file():
            return {}
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.cache_path.with_suffix(self.cache_path.suffix + ".tmp")
        tmp_path.write_text(json.dumps(self._data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp_path.replace(self.cache_path)

    def resolve_batch(
        self,
        requests: List[Dict[str, Any]],
        fetch_online: bool = True,
        max_workers: int = 4,
    ) -> Dict[str, Dict[str, Any]]:
        results: Dict[str, Dict[str, Any]] = {}
        misses: List[Dict[str, Any]] = []
        seen_misses: set[str] = set()

        for req in requests:
            key = str(req["key"])
            if key in self._data:
                results[key] = {**EMPTY_META, **self._data[key]}
            else:
                results[key] = dict(EMPTY_META)
                if fetch_online and key not in seen_misses:
                    seen_misses.add(key)
                    misses.append(req)

        if not misses:
            return results

        api_key = load_omdb_api_key(self.config_path)
        if not api_key:
            return results

        updated = False
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = {
                pool.submit(
                    _fetch_one,
                    api_key,
                    req.get("imdb_id"),
                    req.get("title"),
                    req.get("year"),
                ): str(req["key"])
                for req in misses
            }
            for fut in as_completed(futs):
                key = futs[fut]
                meta = fut.result()
                if meta is not None:
                    self._data[key] = meta
                    results[key] = dict(meta)
                    updated = True

        if updated:
            self._save()
        return results
