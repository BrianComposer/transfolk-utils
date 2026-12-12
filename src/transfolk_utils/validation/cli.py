"""Supply local paths to the original validator, including its report metadata."""

import argparse
import sys
from pathlib import Path

from transfolk_utils._paths import check_separate, configure_console, directory, score_files


def _run_validator(before: Path, after: Path | None, out: Path, args: argparse.Namespace) -> None:
    from . import musicxml_corpus_validator as validator

    # The validator serializes its module defaults in addition to its CLI arguments.
    # Override both sources of path information for the lifetime of this command.
    settings = {
        "MODE": args.mode,
        "CORPUS": str(before),
        "CORPUS_DIR": str(before),
        "CORPUS_BEFORE": str(before),
        "CORPUS_AFTER": str(after) if after is not None else "",
        "OUTPUT_DIR": str(out),
        "GENERATE_PLOTS": not args.no_plots,
        "GENERATE_EXCEL": not args.no_excel,
    }
    previous = {key: getattr(validator, key) for key in settings}
    argv = sys.argv
    try:
        for key, value in settings.items():
            setattr(validator, key, value)
        # main() accepts no argument list. Its parser can now use our resolved defaults.
        sys.argv = [argv[0]]
        validator.main()
    finally:
        sys.argv = argv
        for key, value in previous.items():
            setattr(validator, key, value)


def main(*, corpus=None, cleaned=None, reports=None, mode="compare") -> int:
    """Run a local audit or compare the original and cleaned scores."""
    configure_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("single", "compare"), default=mode)
    parser.add_argument("--corpus", "--before", default=corpus, help="Original corpus directory")
    parser.add_argument("--cleaned", "--after", default=cleaned, help="Cleaned corpus directory")
    parser.add_argument("--reports", "--output", default=reports, help="Report directory")
    parser.add_argument("--no-plots", action="store_true", help="Skip PNG and PDF plots")
    parser.add_argument("--no-excel", action="store_true", help="Skip both Excel workbooks")
    parser.add_argument("--self-test", action="store_true", help="Run the original built-in checks")
    args = parser.parse_args()
    if args.self_test:
        from .musicxml_corpus_validator import self_test

        self_test()
        return 0
    if args.mode not in ("single", "compare"):
        parser.error('MODE must be "single" or "compare".')
    if args.corpus is None or args.reports is None:
        parser.error("Provide --corpus and --reports.")
    if args.mode == "compare" and args.cleaned is None:
        parser.error("Compare mode also requires --cleaned.")

    try:
        before = directory(args.corpus)
        out = directory(args.reports)
        after = directory(args.cleaned) if args.mode == "compare" else None
        check_separate(before, out, *([after] if after else []))
        originals = {p.relative_to(before).as_posix() for p in score_files(before)}
        if after is not None:
            results = {p.relative_to(after).as_posix() for p in score_files(after)}
            print(
                f"Matched paths: {len(originals & results)} | "
                f"Originals only: {len(originals - results)} | "
                f"Cleaned only: {len(results - originals)}",
                flush=True,
            )
            if originals != results:
                print("Warning: only exact relative paths can be paired.", file=sys.stderr)
        _run_validator(before, after, out, args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0
