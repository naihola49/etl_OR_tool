"""Split export.csv into monthly arrival sheets.

The source file is a single snapshot. Award dates are not sorted, so this
script buckets rows by AWARD_DATE month and writes one CSV per month.
Those files are the simulated inbox for later ingest workers.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

DATE_FORMAT = "%m/%d/%Y"
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = REPO_ROOT / "export.csv"
DEFAULT_OUT_DIR = REPO_ROOT / "data" / "inbox"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def award_month(value: str) -> str:
    parsed = datetime.strptime(value, DATE_FORMAT)
    return f"{parsed.year:04d}-{parsed.month:02d}"


def split_export(source: Path, out_dir: Path) -> dict:
    if not source.exists():
        raise FileNotFoundError(f"Source file not found: {source}")

    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.csv"):
        stale.unlink()

    writers: dict[str, csv.DictWriter] = {}
    handles: dict[str, TextIO] = {}
    row_counts: dict[str, int] = defaultdict(int)
    fieldnames: list[str] | None = None
    total_rows = 0

    try:
        with source.open(newline="", encoding="utf-8") as source_handle:
            reader = csv.DictReader(source_handle)
            if reader.fieldnames is None:
                raise ValueError(f"{source} has no header row")
            fieldnames = list(reader.fieldnames)

            for row in reader:
                month = award_month(row["AWARD_DATE"])
                if month not in writers:
                    sheet_path = out_dir / f"{month}.csv"
                    handle = sheet_path.open("w", newline="", encoding="utf-8")
                    writer = csv.DictWriter(handle, fieldnames=fieldnames)
                    writer.writeheader()
                    handles[month] = handle
                    writers[month] = writer
                writers[month].writerow(row)
                row_counts[month] += 1
                total_rows += 1
    finally:
        for handle in handles.values():
            handle.close()

    sheets = []
    for arrival_order, month in enumerate(sorted(row_counts), start=1):
        sheet_path = out_dir / f"{month}.csv"
        sheets.append(
            {
                "sheet_id": month,
                "arrival_order": arrival_order,
                "path": str(sheet_path),
                "award_month": month,
                "row_count": row_counts[month],
                "sha256": sha256_file(sheet_path),
            }
        )

    manifest = {
        "source": str(source),
        "source_sha256": sha256_file(source),
        "split_key": "AWARD_DATE month",
        "created_at": datetime.now(UTC).isoformat(),
        "sheet_count": len(sheets),
        "row_count": total_rows,
        "columns": fieldnames,
        "sheets": sheets,
    }

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    manifest = split_export(args.source, args.out_dir)
    print(
        f"Wrote {manifest['sheet_count']} sheets "
        f"({manifest['row_count']} rows) to {args.out_dir}"
    )
    print(f"Manifest: {args.out_dir / 'manifest.json'}")


if __name__ == "__main__":
    main()
