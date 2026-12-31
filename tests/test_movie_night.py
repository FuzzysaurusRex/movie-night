import json
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

SITE_DIR = Path(__file__).resolve().parents[1]
SKILL_SCRIPTS = Path.home() / ".gemini/config/skills/movie-night-lookup/scripts"
for p in (str(SITE_DIR), str(SKILL_SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from build_site import build_payload, write_site  # noqa: E402
from movie_lookup import MovieNightEngine  # noqa: E402


BOUNTIES_MD = textwrap.dedent("""\
    ---
    type: project
    domain: personal
    status: active
    season: 2027
    bounties:
      - id: tight-90
        title: "Tight 90"
        category: "Format & Craft"
        criteria: "Runtime <= 90 min"
        points: 1
      - id: pre-1960
        title: "Pre-1960"
        category: "Time & Origin"
        criteria: "Before 1960"
        points: 1
      - id: whodunit
        title: "Whodunit / Mystery"
        category: "Genres & Vibes"
        criteria: "Central mystery"
        points: 1
    ---
""")

NEXT_MD = textwrap.dedent("""\
    ---
    type: project
    domain: personal
    status: active
    schedule:
      day: Wednesday
      doors_time: "6:30 PM"
      start_time: "7:00 PM"
      runtime_target_min: 130
    next_screening:
      date: "2027-01-13"
      picker: "Alice"
      movie: "TBD"
      bounty_claim: ""
      note: "Test note"
    ---
""")

OLD_MD = textwrap.dedent("""\
    ---
    type: project
    domain: personal
    status: completed
    ---
    ## Watched
    Arrival*
    Blade Runner

    Twister - Jake
    The Mummy - Kat
    Role Models - ?
    ## To Bring?
    Moon
""")


def _write_movie(root: Path, filename: str, content: str) -> None:
    (root / filename).write_text(textwrap.dedent(content), encoding="utf-8")


class MovieNightTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "Movie Night Bounties.md").write_text(BOUNTIES_MD, encoding="utf-8")
        (self.root / "Movie Night Next.md").write_text(NEXT_MD, encoding="utf-8")
        (self.root / "Movie Night (Old).md").write_text(OLD_MD, encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_single_claim_and_tiebreaker(self) -> None:
        _write_movie(self.root, "Movie A (1955).md", """\
            ---
            event: movie-night
            date: 2027-01-06
            movie: Movie A
            picker: Alice
            year: "1955"
            genre: Drama
            bounty: pre-1960
            attendance:
              - "Bob: 7"
              - "Cara: 7"
            ---
        """)
        _write_movie(self.root, "Movie B (2020).md", """\
            ---
            event: movie-night
            date: 2027-01-13
            movie: Movie B
            picker: Bob
            year: "2020"
            genre: Mystery
            bounty: whodunit
            attendance:
              - "Alice: 9"
              - "Cara: 9"
            ---
        """)
        engine = MovieNightEngine(str(self.root))
        b = engine.get_bounties("2027")
        self.assertEqual(b["errors"], [])
        self.assertEqual(b["claimed_count"], 2)
        self.assertEqual(b["open_count"], 1)
        # Bob wins tie-breaker (9.00 vs 7.00)
        self.assertEqual(b["leaderboard"][0]["picker"], "Bob")
        self.assertEqual(b["leaderboard"][0]["avg_rating"], 9.0)
        self.assertEqual(b["leaderboard"][1]["picker"], "Alice")

    def test_duplicate_multi_and_unknown_bounty_errors(self) -> None:
        _write_movie(self.root, "First (1950).md", """\
            ---
            event: movie-night
            date: 2027-01-06
            movie: First
            picker: Alice
            genre: Drama
            bounty: pre-1960
            attendance:
              - "Bob: 8"
            ---
        """)
        _write_movie(self.root, "Dup (1952).md", """\
            ---
            event: movie-night
            date: 2027-01-13
            movie: Dup
            picker: Bob
            genre: Drama
            bounty: pre-1960
            attendance:
              - "Alice: 7"
            ---
        """)
        _write_movie(self.root, "Multi (1990).md", """\
            ---
            event: movie-night
            date: 2027-01-20
            movie: Multi
            picker: Cara
            genre: Drama
            bounty:
              - tight-90
              - whodunit
            attendance:
              - "Alice: 8"
            ---
        """)
        _write_movie(self.root, "Unknown (2000).md", """\
            ---
            event: movie-night
            date: 2027-01-27
            movie: Unknown
            picker: Dan
            genre: Drama
            bounty: not-a-real-slug
            attendance:
              - "Alice: 6"
            ---
        """)
        engine = MovieNightEngine(str(self.root))
        b = engine.get_bounties("2027")
        self.assertEqual(len(b["errors"]), 3)
        with self.assertRaises(ValueError):
            build_payload(movie_dir=str(self.root))

    def test_rotation_carryover_and_legacy_parse(self) -> None:
        _write_movie(self.root, "Late 2026 (2026).md", """\
            ---
            event: movie-night
            date: 2026-12-01
            movie: Late 2026
            picker: Alice
            genre: Sci-Fi
            attendance:
              - "Bob: 8"
              - "Cara: 7"
            ---
        """)
        _write_movie(self.root, "Early 2027 (2027).md", """\
            ---
            event: movie-night
            date: 2027-01-06
            movie: Early 2027
            picker: Bob
            genre: Comedy
            attendance:
              - "Alice: 9"
              - "Cara: 8"
            ---
        """)
        engine = MovieNightEngine(str(self.root))
        q = engine.calculate_queue()
        # Cara never picked -> priority queue with 2 credits carried over
        self.assertEqual(q["priority_queue"], [{"name": "Cara", "status": "Pending 1st Pick", "credits": 2}])
        # Bob reset to 0 after picking in 2027; Alice has 1 credit
        self.assertEqual(q["regular_queue"][0]["name"], "Alice")
        self.assertEqual(q["regular_queue"][0]["credits"], 1)
        legacy = engine.get_legacy_watched()
        self.assertEqual([x["title"] for x in legacy], ["Twister", "The Mummy", "Role Models"])
        self.assertEqual(legacy[2]["picker"], "Unknown")

    def test_build_site_and_pii_scrub(self) -> None:
        _write_movie(self.root, "Safe (2027).md", """\
            ---
            event: movie-night
            date: 2027-01-06
            movie: Safe Film
            picker: Alice
            year: "2027"
            genre: Thriller
            bounty: tight-90
            attendance:
              - "Bob: 8"
            ---
        """)
        out_dir = self.root / "docs"
        write_site(
            movie_dir=str(self.root),
            docs_dir=out_dir,
            fetch_omdb=False,
            omdb_cache_path=self.root / "omdb_cache.json",
        )
        data_text = (out_dir / "data.json").read_text(encoding="utf-8")
        html_text = (out_dir / "index.html").read_text(encoding="utf-8")
        robots_text = (out_dir / "robots.txt").read_text(encoding="utf-8")
        self.assertNotIn("/home/", data_text)
        self.assertNotIn("/var/home/", data_text)
        self.assertNotIn("@", data_text)
        self.assertIn("noindex, nofollow", html_text)
        self.assertIn("Disallow: /", robots_text)
        self.assertNotIn("pre-tracker", html_text)
        parsed = json.loads(data_text)
        self.assertNotIn("legacy_watched", parsed)
        self.assertEqual(parsed["bounties_2027"]["claimed_count"], 1)

    def test_omdb_enrichment_and_next_blurb(self) -> None:
        _write_movie(self.root, "Rated Hit (2025).md", """\
            ---
            event: movie-night
            date: 2027-01-06
            movie: Rated Hit
            picker: Alice
            year: "2025"
            genre: Sci-Fi
            id: tt0000001
            attendance:
              - "Bob: 9"
              - "Cara: 8"
            ---

            **Overview:** Local overview synopsis for Rated Hit.
        """)
        _write_movie(self.root, "No RT (2024).md", """\
            ---
            event: movie-night
            date: 2027-01-13
            movie: No RT
            picker: Bob
            year: "2024"
            genre: Drama
            id: tt0000002
            attendance:
              - "Alice: 5"
            ---
        """)
        cache_path = self.root / "omdb_cache.json"
        cache_path.write_text(
            json.dumps({
                "tt0000001": {"imdb_id": "tt0000001", "imdb_rating": 7.5, "rt_rating": 82, "plot": "OMDb plot"},
                "tt0000002": {"imdb_id": "tt0000002", "imdb_rating": 7.0, "rt_rating": None, "plot": "No RT plot."},
                "tt0108358": {"imdb_id": "tt0108358", "imdb_rating": 7.8, "rt_rating": 77, "plot": "Lawman retires."},
            }),
            encoding="utf-8",
        )
        # First check TBD next_screening stays empty
        out_dir = self.root / "docs"
        payload_tbd = write_site(
            movie_dir=str(self.root),
            docs_dir=out_dir,
            fetch_omdb=False,
            omdb_cache_path=cache_path,
        )
        self.assertIsNone(payload_tbd["next_screening"]["imdb_rating"])
        self.assertIsNone(payload_tbd["next_screening"]["rt_rating"])
        self.assertEqual(payload_tbd["next_screening"]["plot"], "")

        by_id = {m["imdb_id"]: m for m in payload_tbd["movies"]}
        self.assertEqual(by_id["tt0000001"]["imdb_rating"], 7.5)
        self.assertEqual(by_id["tt0000001"]["rt_rating"], 82)
        self.assertEqual(by_id["tt0000001"]["imdb_delta"], 1.0)
        self.assertEqual(by_id["tt0000001"]["plot"], "Local overview synopsis for Rated Hit.")
        self.assertIsNone(by_id["tt0000002"]["rt_rating"])
        self.assertEqual(by_id["tt0000002"]["imdb_delta"], -2.0)
        self.assertEqual(by_id["tt0000002"]["plot"], "No RT plot.")

        html_text = (out_dir / "index.html").read_text(encoding="utf-8")
        self.assertIn("Overperformers (vs IMDb)", html_text)
        self.assertIn("IMDb &middot; RT &middot; &Delta;", html_text)

        # Now check picked next_screening gets ratings and plot
        (self.root / "Movie Night Next.md").write_text(
            NEXT_MD.replace('movie: "TBD"', 'movie: "Tombstone"\n  year: 1993\n  imdb_id: "tt0108358"'),
            encoding="utf-8",
        )
        payload_picked = build_payload(
            movie_dir=str(self.root),
            fetch_omdb=False,
            omdb_cache_path=cache_path,
        )
        self.assertEqual(payload_picked["next_screening"]["imdb_rating"], 7.8)
        self.assertEqual(payload_picked["next_screening"]["rt_rating"], 77)
        self.assertEqual(payload_picked["next_screening"]["plot"], "Lawman retires.")


if __name__ == "__main__":
    unittest.main()
