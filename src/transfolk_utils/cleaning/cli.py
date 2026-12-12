"""Clean a MusicXML corpus and preserve its relative paths for comparison."""

import argparse
from fractions import Fraction

from transfolk_utils._paths import check_separate, configure_console, directory, score_files

# TransFolk preprocessing profile, in quarter lengths. The original cleaner
# converts each value to a Fraction with a maximum denominator of 96.
DEFAULT_DURATIONS = (7.0,
                     6.0,
                     4.666666666666667,
                     4.0,
                     3.5,
                     3.0,
                     2.6666666666666665,
                     2.3333333333333335,
                     2.0,
                     1.875,
                     1.75,
                     1.5,
                     1.3333333333333333,
                     1.25,
                     1.1666666666666667,
                     1.0,
                     0.9,
                     0.875,
                     0.8571428571428571,
                     0.8,
                     0.75,
                     0.6666666666666666,
                     0.6,
                     0.5833333333333334,
                     0.5,
                     0.4285714285714285714285714,
                     0.4375,
                     0.4,
                     0.375,
                     0.3333333333333333,
                     0.30,
                     0.2916666666666667,
                     0.285714285714285714285714285,
                     0.25,
                     0.222222222222222222222222,
                     0.21875,
                     0.20,
                     0.1875,
                     0.16666666666666666,
                     0.14583333333333334,
                     0.14285714285714285714285714285714,
                     0.125,
                     0.111111111111111,
                     0.1,
                     0.109375,
                     0.09375,
                     0.08333333333333333,
                     0.07291666666666667,
                     0.07142857142857142,
                     0.0625,
                     0.05,
                     0.041666666666666664)


def main(
    *,
    corpus=None,
    cleaned=None,
    durations=DEFAULT_DURATIONS,
    midi_min=30,
    midi_max=110,
    delete_grace_notes=False,
    create_title=True,
    respect_ties=True,
    overwrite=False,
) -> int:
    configure_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--corpus", default=corpus, required=corpus is None, help="Source directory"
    )
    parser.add_argument(
        "--cleaned", default=cleaned, required=cleaned is None, help="Output directory"
    )
    parser.add_argument(
        "--durations", nargs="+", default=durations, help="Quarter lengths, e.g. 1/3 1/2 1 2"
    )
    parser.add_argument("--midi-min", type=int, default=midi_min)
    parser.add_argument("--midi-max", type=int, default=midi_max)
    for name, default, help_text in (
        ("overwrite", overwrite, "Replace existing cleaned scores"),
        ("delete-grace-notes", delete_grace_notes, "Remove grace notes"),
        ("create-title", create_title, "Use the filename stem as title"),
        ("respect-ties", respect_ties, "Carry ties into the cleaner's consistency checks"),
    ):
        parser.add_argument(
            f"--{name}", action=argparse.BooleanOptionalAction, default=default, help=help_text
        )
    args = parser.parse_args()
    if not 0 <= args.midi_min <= args.midi_max <= 127 or args.midi_max - args.midi_min < 11:
        parser.error("Choose MIDI limits within 0..127 spanning all twelve pitch classes.")
    try:
        allowed = tuple(Fraction(value) for value in args.durations)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        parser.error("Use positive numbers or fractions for --durations.")
    if not allowed or any(d.limit_denominator(96) <= 0 for d in allowed):
        parser.error("Durations must stay positive at the cleaner's resolution.")

    try:
        source, target = directory(args.corpus), directory(args.cleaned)
        check_separate(source, target)
        files = score_files(source)
        # The original writer replaces '.mxl' throughout its output path.
        if ".mxl" in str(target) or any(".mxl" in p.stem for p in files):
            parser.error("Use a cleaned path and score stems without the literal substring '.mxl'.")
        for path in files:
            dest = target / path.relative_to(source)
            if dest.is_symlink() or (dest.exists() and not dest.is_file()):
                parser.error(f"Expected a regular output file at {dest}.")
            if args.overwrite and dest.is_file() and dest.stat().st_nlink > 1:
                parser.error(f"Refusing to overwrite a file with multiple hard links: {dest}")

        from .paths import clean_files

        totals = clean_files(
            source,
            target,
            files,
            allowed_durations=allowed,
            overwrite=args.overwrite,
            delete_grace_notes=args.delete_grace_notes,
            midi_min=args.midi_min,
            midi_max=args.midi_max,
            create_title=args.create_title,
            respect_time_signature_changes=True,
            respect_ties=args.respect_ties,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(
        f"Found: {len(files)} | Saved: {totals['saved']} | "
        f"Ignored: {totals['ignored']} | Errors: {totals['errors']}\nOutput: {target}"
    )
    return 1 if totals["errors"] else 0
