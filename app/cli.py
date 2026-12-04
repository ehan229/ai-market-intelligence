"""Command line entry point: python -m app.cli [FILE] [--url URL] [--title TITLE]

Without FILE, the page at --url is fetched.
"""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from app.db.repository import DocumentRepository
from app.services.ingest import submit_document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest a text document.")
    parser.add_argument("file", type=Path, nargs="?", help="UTF-8 text file")
    parser.add_argument("--url", help="source URL; fetched when no file is given")
    parser.add_argument("--title")
    parser.add_argument("--db", type=Path, default=Path("data/app.db"))
    args = parser.parse_args(argv)
    if not args.file and not args.url:
        parser.error("give a FILE or --url")

    try:
        text = args.file.read_text(encoding="utf-8") if args.file else None
        args.db.parent.mkdir(parents=True, exist_ok=True)
        repo = DocumentRepository(args.db)
        try:
            submission = submit_document(repo, text, url=args.url, title=args.title)
        finally:
            repo.close()
    except (OSError, ValueError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(json.dumps({**asdict(submission.result), "job_id": submission.job_id}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
