"""Deduplicador de URLs para app/urls/urls.csv.

- Modo informe (default): lista cuántas URLs duplicadas hay y ejemplos.
- Modo apply: reescribe el CSV eliminando duplicados (con backup automático).

Dedup se hace por coincidencia exacta de URL tras strip() (no normaliza query, http/https, etc.).
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Row:
    url: str
    desc: str


def _default_csv_path() -> Path:
    # backend/app/dedup_urls_csv.py -> backend/app/urls/urls.csv
    return Path(__file__).resolve().parent / "urls" / "urls.csv"


def _read_rows(csv_path: Path) -> list[Row]:
    if not csv_path.exists():
        raise FileNotFoundError(f"No existe el CSV: {csv_path}")

    rows: list[Row] = []
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        for raw in reader:
            if not raw:
                continue
            url = str(raw[0]).strip() if len(raw) > 0 else ""
            desc = str(raw[1]).strip() if len(raw) > 1 else ""
            if not url:
                continue
            rows.append(Row(url=url, desc=desc))
    return rows


def _find_duplicates(rows: list[Row]) -> dict[str, list[int]]:
    positions: dict[str, list[int]] = defaultdict(list)
    for idx, r in enumerate(rows):
        positions[r.url].append(idx)
    return {u: idxs for u, idxs in positions.items() if len(idxs) > 1}


def _write_rows(csv_path: Path, rows: list[Row]) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        for r in rows:
            writer.writerow([r.url, r.desc])


def _backup_path(csv_path: Path) -> Path:
    stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    return csv_path.with_suffix(csv_path.suffix + f".bak.{stamp}")


def dedup_rows(rows: list[Row], *, keep: str) -> tuple[list[Row], int]:
    if keep not in {"first", "last"}:
        raise ValueError("keep debe ser 'first' o 'last'")

    if keep == "first":
        seen: set[str] = set()
        out: list[Row] = []
        removed = 0
        for r in rows:
            if r.url in seen:
                removed += 1
                continue
            seen.add(r.url)
            out.append(r)
        return out, removed

    # keep == last
    # Recorremos al revés, y luego invertimos para mantener orden estable
    seen = set()
    out_rev: list[Row] = []
    removed = 0
    for r in reversed(rows):
        if r.url in seen:
            removed += 1
            continue
        seen.add(r.url)
        out_rev.append(r)
    out_rev.reverse()
    return out_rev, removed


def main() -> int:
    p = argparse.ArgumentParser(description="Detecta y elimina URLs duplicadas en urls.csv")
    p.add_argument("--csv", dest="csv_path", default=str(_default_csv_path()), help="Ruta al urls.csv")
    p.add_argument("--apply", action="store_true", help="Reescribe el CSV eliminando duplicados")
    p.add_argument("--keep", choices=["first", "last"], default="first", help="Qué aparición conservar")
    p.add_argument("--show", type=int, default=30, help="Máximo de URLs duplicadas a mostrar")

    args = p.parse_args()
    csv_path = Path(args.csv_path).expanduser().resolve()

    rows = _read_rows(csv_path)
    dups = _find_duplicates(rows)

    total_urls = len(rows)
    dup_urls = len(dups)
    dup_extra_rows = sum(len(idxs) - 1 for idxs in dups.values())

    print(f"CSV: {csv_path}")
    print(f"Total filas (URLs no vacías): {total_urls}")
    print(f"URLs duplicadas (distintas): {dup_urls}")
    print(f"Filas duplicadas (extra): {dup_extra_rows}")

    if dup_urls:
        print("\nEjemplos de duplicados:")
        for i, (url, idxs) in enumerate(list(dups.items())[: max(0, int(args.show))]):
            # idxs son posiciones 0-based en el array filtrado; para el usuario mostramos 1-based
            shown = ",".join(str(x + 1) for x in idxs[:10])
            more = "" if len(idxs) <= 10 else f" (+{len(idxs) - 10} más)"
            print(f"- ({len(idxs)}x) {url} | filas: {shown}{more}")

        if dup_urls > int(args.show):
            print(f"... y {dup_urls - int(args.show)} más")

    if not args.apply:
        print("\nModo informe: no se han hecho cambios. Usa --apply para deduplicar.")
        return 0

    if dup_extra_rows == 0:
        print("\nNo hay duplicados que eliminar.")
        return 0

    backup = _backup_path(csv_path)
    backup.write_bytes(csv_path.read_bytes())
    print(f"\nBackup creado: {backup}")

    deduped, removed = dedup_rows(rows, keep=args.keep)
    _write_rows(csv_path, deduped)

    print(f"Deduplicación aplicada (keep={args.keep}). Filas eliminadas: {removed}")
    print(f"Filas finales: {len(deduped)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
