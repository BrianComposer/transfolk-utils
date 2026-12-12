"""Edit these defaults or supply paths on the command line."""

from pathlib import Path

from transfolk_utils.validation.cli import main

ROOT = Path(__file__).resolve().parents[1]

# Local settings. Absolute paths such as Path(r"D:\TransFolk\corpora\original") also work.
CORPUS_DIR = ROOT / "examples" / "corpus"
CLEANED_DIR = ROOT / "outputs" / "cleaned"
REPORTS_DIR = ROOT / "outputs" / "reports"
MODE = "compare"  # Use "single" to audit CORPUS_DIR alone.

if __name__ == "__main__":
    raise SystemExit(
        main(
            corpus=CORPUS_DIR,
            cleaned=CLEANED_DIR,
            reports=REPORTS_DIR,
            mode=MODE))
