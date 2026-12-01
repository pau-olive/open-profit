"""CLI wrapper to run Carrefour section discovery.

Usage:
  python -m app.discover_carrefour_sections --max-visits 400 --max-depth 6

This will append discovered listing URLs to app/urls/urls.csv.
"""

from app.link_discovery.carrefour_discover_sections import main


if __name__ == "__main__":
    main()
