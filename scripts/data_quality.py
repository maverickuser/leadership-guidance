"""Count damaged or missing text in what search indexes: run it before and after a change.

Run: python scripts/data_quality.py [--config config.yaml] [--json out.json] [--before earlier.json]
Reads the saved pages, post files and config. No database, no network, no Gemini; changes nothing.
"""

import argparse
import sys
from pathlib import Path

from newsletter_archive.config import load_config
from newsletter_archive.errors import ArchiveError
from newsletter_archive.search.quality import run


def main() -> int:
    parser = argparse.ArgumentParser(description="Count damaged or missing text in what search indexes.")
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument("--json", type=Path, help="also save the counts and affected post ids")
    parser.add_argument("--before", type=Path, help="an earlier --json report to show beside this one")
    parser.add_argument(
        "--skip-headings",
        type=Path,
        help="a planned skip list, one heading per line, to count before it is in config.yaml",
    )
    parser.add_argument("--no-tokenizer", action="store_true", help="skip the re-ranker length check")
    args = parser.parse_args()
    try:
        config = load_config(args.config, args.config.parent / ".env")
    except ArchiveError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return run(
        config,
        json_path=args.json,
        before_path=args.before,
        skip_file=args.skip_headings,
        tokenizer=not args.no_tokenizer,
    )


if __name__ == "__main__":
    sys.exit(main())
