"""Command line entry point: python -m app.cli FILE [--url URL] [--title TITLE]"""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from app.db.repository import DocumentRepository
from app.services.ingest import submit_document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest a text document.")
    parser.add_argument("file", type=Path, help="UTF-8 text file")
    parser.add_argument("--url", help="source URL (recorded, not fetched)")
    parser.add_argument("--title")
    parser.add_argument("--db", type=Path, default=Path("data/app.db"))
    args = parser.parse_args(argv)

    try:
        text = args.file.read_text(encoding="utf-8")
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
