# Movie Night Hub

Static web hub for **Wednesday Movie Night** (doors 6:30 PM, movie 7:00 PM), generated automatically from local Obsidian notes and hosted on GitHub Pages.

- **Rotation Queue** (Priority debuts + regular credit queue)
- **Next Screening** & **Latest Recap**
- **2027 Bounty Board** (30 first-come bounties, 1 pt each, room-avg tie-breaker)
- **Watched Archive** ("Did We Watch It?" search including legacy pre-tracker picks)
- **Season Stats & Awards** (`2027`, `2026`, `All Time`)

## Privacy
This repository only publishes sanitized screening metadata (first names, movie titles, dates, ratings, and challenge definitions). No addresses, emails, last names, or local file paths are included, and `robots.txt` + `noindex, nofollow` keep the site unlisted.

## Weekly Update
After logging Wednesday's ratings in Obsidian (`Title (Year).md`) and updating `Movie Night Next.md`:

```bash
python3 -B /home/Jake/.gemini/antigravity/scratch/movie-night-site/publish_site.py
```

This validates bounty rules, rebuilds `docs/`, pushes to GitHub Pages, and prints (and copies via `wl-copy` when available) the weekly Signal blurb.
