"""Edit these defaults or supply paths on the command line."""

from pathlib import Path

from transfolk_utils.cleaning.cli import DEFAULT_DURATIONS, main

ROOT = Path(__file__).resolve().parents[1]

# Local settings. Absolute paths such as Path(r"D:\TransFolk\corpora\original") also work.
CORPUS_DIR = ROOT / "examples" / "corpus"
CLEANED_DIR = ROOT / "outputs" / "cleaned"

# One quarter note is 1. Replace DEFAULT_DURATIONS with your own sequence if needed.
ALLOWED_DURATIONS = DEFAULT_DURATIONS
# Example for a profile that also accepts seven equal notes per quarter note
# ALLOWED_DURATIONS = (*DEFAULT_DURATIONS, 1 / 7)
MIDI_MIN, MIDI_MAX = 30, 110
DELETE_GRACE_NOTES = False
CREATE_TITLE = True
RESPECT_TIES = True
OVERWRITE = False

if __name__ == "__main__":
    raise SystemExit(
        main(
            corpus=CORPUS_DIR,
            cleaned=CLEANED_DIR,
            durations=ALLOWED_DURATIONS,
            midi_min=MIDI_MIN,
            midi_max=MIDI_MAX,
            delete_grace_notes=DELETE_GRACE_NOTES,
            create_title=CREATE_TITLE,
            respect_ties=RESPECT_TIES,
            overwrite=OVERWRITE,
        )
    )
