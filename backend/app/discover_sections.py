"""Generic section discovery CLI.

Goal: crawl a site (same-domain) and collect section/listing URLs where products appear.

If a matching domain exists in app/static_scraping_plans.json, we will use its "apartados"
selectors as listing detectors. Otherwise, you can pass --listing-selector.

Examples:
  python -m app.discover_sections --start-url https://www.carrefour.es/supermercado/ --max-visits 800 --max-depth 6
  python -m app.discover_sections --start-url https://www.carrefour.es/ --listing-selector .product-card --max-visits 500
"""

import argparse
import asyncio
import csv
import json
import os
from urllib.parse import urlparse

from app.link_discovery.carrefour_discover_sections import (
    discover_carrefour_sections,
    _normalize_url,  # type: ignore
)

from app.links_manager import guardar_urls


STATIC_PLAN_PATH = os.path.join(os.path.dirname(__file__), "static_scraping_plans.json")


def _load_listing_selectors_for_url(url: str) -> list[str]:
    norm = _normalize_url(url)
    if not norm:
        return []
    domain = urlparse(norm).netloc.replace("www.", "")

    try:
        with open(STATIC_PLAN_PATH, "r", encoding="utf-8") as f:
            plans = json.load(f)
        plan = plans.get(domain)
        if not isinstance(plan, dict):
            return []
        apartados = plan.get("apartados")
        if isinstance(apartados, list) and all(isinstance(x, str) for x in apartados):
            return [x for x in apartados if x.strip()]
    except Exception:
        return []

    return []


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover listing/section URLs for any site.")
    parser.add_argument("--start-url", required=True)
    parser.add_argument("--max-visits", type=int, default=500)
    parser.add_argument("--max-depth", type=int, default=5)
    parser.add_argument("--state", default=None)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--headful", action="store_true")
    parser.add_argument("--slow-ms", type=int, default=100)
    parser.add_argument("--save-every", type=int, default=10)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--storage-state", default=os.path.join(os.path.dirname(__file__), "urls", "storage_state.json"))
    parser.add_argument("--pause-on-block", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--descripcion", default="Sección detectada (sin paginar)")
    parser.add_argument("--listing-selector", action="append", default=None)
    parser.add_argument("--urls-csv", default=os.path.join(os.path.dirname(__file__), "urls", "urls.csv"))

    args = parser.parse_args()

    selectors = args.listing_selector or _load_listing_selectors_for_url(args.start_url)

    # Reuse the same crawler engine for now (it is domain-agnostic).
    # (Name still says carrefour, but it works for any domain.)
    listing_pages = asyncio.run(
        discover_carrefour_sections(
            start_url=args.start_url,
            max_visits=args.max_visits,
            max_depth=args.max_depth,
            state_path=args.state
            or os.path.join(os.path.dirname(__file__), "urls", "discovery_state.json"),
            resume=not args.no_resume,
            headless=(False if args.headful else args.headless),
            slow_ms=args.slow_ms,
            save_every=args.save_every,
            verbose=args.verbose,
            listing_selectors=selectors if selectors else None,
            storage_state_path=args.storage_state,
            pause_on_block=args.pause_on_block,
        )
    )

    urls_sorted = sorted(listing_pages)
    print(f"[DISCOVERY] Se detectaron {len(urls_sorted)} secciones con productos")

    if args.dry_run:
        for u in urls_sorted[:100]:
            print(u)
        if len(urls_sorted) > 100:
            print(f"... ({len(urls_sorted) - 100} más)")
        return

    # Save de-duped against existing urls.csv
    existing: set[str] = set()
    try:
        if os.path.exists(args.urls_csv):
            with open(args.urls_csv, "r", encoding="utf-8", newline="") as f:
                reader = csv.reader(f)
                for row in reader:
                    if not row:
                        continue
                    norm = _normalize_url((row[0] or "").strip())
                    if norm:
                        existing.add(norm)
    except Exception:
        existing = set()

    to_add = [u for u in urls_sorted if _normalize_url(u) not in existing]
    print(f"[DISCOVERY] Nuevas (no repetidas): {len(to_add)}")
    if to_add:
        n = guardar_urls(to_add, descripcion=args.descripcion)
        print(f"[DISCOVERY] Guardadas {n} URLs en urls.csv")


if __name__ == "__main__":
    main()
