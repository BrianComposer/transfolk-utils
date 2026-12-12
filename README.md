# transfolk-utils

Clean MusicXML scores for TransFolk and measure what changed. The two launchers work independently. Run the cleaner on a source collection, compare the original and cleaned scores, or audit a single collection.

**Python 3.11+** · **Windows, macOS and Linux** · **Local processing**

The distribution is named `transfolk-utils`. Its Python import name is `transfolk_utils`. No TransFolk model, database or external notation program is needed.

## Install and try the example

Extract the ZIP and open a terminal in the directory containing `pyproject.toml`. Use a separate virtual environment. The commands below use Python 3.12.

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts\clean_corpus.py
.\.venv\Scripts\python.exe scripts\validate_corpus.py
```

These commands work without activating the environment. If you prefer an IDE, select `.venv\Scripts\python.exe` as its interpreter and run each script directly.

### macOS or Linux

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/clean_corpus.py
python scripts/validate_corpus.py
```

The requirements file installs the package in editable mode and selects the direct dependency versions for the example. For a standard installation with the dependency ranges in `pyproject.toml`, use `python -m pip install .` instead. The examples below use `python` from the virtual environment.

### Check the result

The included [pickup study](examples/corpus/pickup.musicxml) opens with one quarter note in 4/4 and ends with a three-beat measure. Open `outputs/cleaned/pickup.musicxml` to see the three beats of rest inserted before the first note and the one beat of rest added at the end.

| Expected result for the example | Before | After |
| --- | ---: | ---: |
| Files with `pickup_no_measures` | 1 | 0 |
| Underfilled measures | 2 | 0 |
| Global quality | 88.89% | 100% |

Open `outputs/reports/comparison/plots/global_quality_before_after.png` for the overall comparison. The two Excel workbooks locate individual findings. A score of 100% covers the 18 selected indicators. Other warnings can still appear in the issues CSV.

## Point the scripts at your corpus

Set the first two paths in both [clean_corpus.py](scripts/clean_corpus.py) and [validate_corpus.py](scripts/validate_corpus.py). Set the report directory and mode in the validation script only.

```python
CORPUS_DIR = Path(r"D:\TransFolk\data\corpora\collection\normalized")
CLEANED_DIR = Path(r"D:\TransFolk\data\corpora\collection\cleaned")

# Validation only
REPORTS_DIR = Path(r"D:\TransFolk\data\corpora\collection\reports\quality")
MODE = "compare"
```

Use absolute paths or expressions such as `ROOT / "data" / "original"` for paths relative to this repository. Both tools scan subdirectories for `.xml`, `.musicxml` and `.mxl` files. Keep the three directories separate, with none inside another. The cleaner creates its output directory and the validator creates the report directory.

### Override the paths for one run

Command-line arguments take precedence over script settings. Relative arguments resolve from the terminal's working directory. Quote paths that contain spaces.

```bash
python scripts/clean_corpus.py --corpus "data/original" --cleaned "data/cleaned"
python scripts/validate_corpus.py --corpus "data/original" --cleaned "data/cleaned" --reports "reports/quality"
```

To audit an existing collection on its own, set `MODE = "single"` and point `CORPUS_DIR` to it, or run the following command.

```bash
python scripts/validate_corpus.py --mode single --corpus "data/cleaned" --reports "reports/single"
```

The installed commands `transfolk-clean` and `transfolk-validate` accept the same flags in any directory. Supply the paths explicitly when using those commands. Use `--help` for all options. The validator also accepts `--before`, `--after` and `--output` as aliases for `--corpus`, `--cleaned` and `--reports`.

## Cleaning and preprocessing

The launcher calls `normalize_musicxml_corpus_new()` in [dataCleaning.py](src/transfolk_utils/cleaning/dataCleaning.py). The original function uses music21 to read each score and build a new melodic part.

1. It selects the first part. In measures with explicit voices it prefers the first voice containing music. Chords contribute their highest pitch.
2. It trims silent boundaries, removes empty and rest-only measures, and applies the original low-density rules.
3. It estimates the meter from measure duration, quantizes durations, shifts pitches by octaves into the configured range and processes grace notes and ties.
4. It checks ties, handles pickup and closing measures, then writes the resulting MusicXML.

The cleaner can change the meter when several signatures have the same duration, including 3/4 and 6/8. Review meter changes in the comparison before training. Keep the originals for editorial work.

### Cleaning settings

The launcher supplies a TransFolk preprocessing profile. Check the duration list against your tokenizer when preparing a model-specific corpus.

| Script setting | Default | Effect |
| --- | --- | --- |
| `ALLOWED_DURATIONS` | `DEFAULT_DURATIONS` | Allowed quarter lengths passed to the cleaner |
| `MIDI_MIN`, `MIDI_MAX` | 30, 110 | Inclusive pitch limits for octave shifts |
| `DELETE_GRACE_NOTES` | `False` | Keeps grace notes |
| `CREATE_TITLE` | `True` | Uses the file stem as the score title |
| `RESPECT_TIES` | `True` | Carries ties into the original consistency checks |
| `OVERWRITE` | `False` | Skips existing cleaned files |

One quarter note is 1. The default profile contains 16 quarter lengths.

```python
ALLOWED_DURATIONS = (
    1/12, 1/10, 1/8, 1/6, 1/5, 1/4, 1/3, 3/8,
    1/2, 3/4, 1, 3/2, 7/4, 2, 3, 4,
)
```

You can replace the sequence in the script or pass a complete list such as `--durations 1/3 1/2 1 2 3 4`. Fractions and decimals are accepted. To rerun with different settings, use a fresh cleaned directory or pass `--overwrite`. Existing files unrelated to the current run remain in place.

### Why relative paths matter

The validator pairs files by exact relative path, including the extension. The original cleaner writes basenames into one directory and exports compressed inputs as XML. The launcher handles file placement so that each cleaned file keeps its original relative path.

- A flat collection of XML or MusicXML files goes straight to the original function.
- Nested collections and compressed files are processed in temporary batches of up to 256 scores, grouped by directory and extension. Two folders may contain the same filename.
- For an MXL input the launcher places the cleaned XML bytes in a fresh MXL container. Extra assets from the source archive are omitted.

The cleaned directory path and score stems must avoid the literal substring `.mxl` because the original writer replaces it throughout its output path. The ordinary `.mxl` extension is supported.

## Validation and reports

[validate_corpus.py](scripts/validate_corpus.py) passes your chosen paths to the [original validator](src/transfolk_utils/validation/musicxml_corpus_validator.py) at runtime. The validator checks XML and archive readability, runs music21 parsing, examines the written music and looks for duplicate candidates. Durations use quarter lengths and pitches use written MIDI values. Repeats stay folded.

In `compare` mode, check the matched path count first. A file present on only one side is reported as added or removed. Only matched files contribute to paired changes. The example paths below are relative to `REPORTS_DIR`.

| Output | What to look for |
| --- | --- |
| `before/`, `after/` | Separate audits of the original and cleaned collections |
| `corpus_statistics.json`, `corpus_report.json` in each audit | Counts, coverage, configuration and per-file details |
| `corpus_summary.csv`, `corpus_issues.csv` in each audit | One row per score or per finding, with available locations |
| `before/indicators_before.xlsx`, `after/indicators_after.xlsx` | One sheet per indicator, with affected works and measure locations where available |
| `comparison/comparison_summary.csv` | Per-file changes in quality, meter, pitch, duration and other properties |
| `comparison/comparison_statistics.json`, `comparison/comparison_report.json` | Aggregate changes, matched scores and per-file results |
| `plots/` inside each audit and comparison | PNG and PDF charts |
| `execution.log` | Resolved paths, environment, settings and parser diagnostics |

In `single` mode the audit goes directly into `REPORTS_DIR`. The two Excel workbooks and the comparison directory are specific to compare mode. Use `--no-plots` or `--no-excel` to skip those exports. Use a new report directory for each run you want to retain. Reusing a directory replaces same-name reports and can leave older optional exports in place.

### Interpret the quality score

The global score is 100 minus the arithmetic mean of the 18 indicator percentages. Each percentage counts affected scores among the scores assessable for that indicator. All indicators carry equal weight.

| Group | Indicators |
| --- | --- |
| Duration and rhythm | `invalid_durations`, `invalid_tuplets`, `rhythmic_inconsistencies`, `overflow_measures`, `underfilled_measures` |
| Pickups | `malformed_anacrusis`, `pickup_no_measures` |
| Structure | `measure_number_gap`, `measure_out_of_order`, `no_time_signature`, `rest_only_measures` |
| Texture | `multiple_parts`, `multiple_staves`, `multiple_voices` |
| Pitch and ties | `out_of_range_notes`, `pitch_above_range`, `pitch_below_range`, `invalid_ties` |

A pickup that still needs written rests on the left contributes to `pickup_no_measures`. A decline in this count is useful evidence of successful padding. Check `coverage_pct` alongside the score. If any indicator has no assessable files, the global score is unavailable. Use `global_quality.paired` in `comparison_statistics.json` to compare only matched scores with complete assessments on both sides.

## Development and verification

| Path | Role |
| --- | --- |
| `scripts/` | Editable entry points for colleagues and IDE users |
| `src/transfolk_utils/cleaning/` | Original preprocessing module, command-line options and file placement |
| `src/transfolk_utils/validation/` | Original auditor and runtime path configuration |
| `examples/corpus/` | Synthetic demo score |
| `tests/` | Source integrity and end-to-end regression tests |
| `.github/workflows/tests.yml` | Test matrix for Windows and Linux |

Run these checks from the repository root.

```bash
python -m pip check
python -m unittest discover -s tests -v
python scripts/validate_corpus.py --self-test
```

The tests verify SHA-256 digests of both supplied modules, including line endings. Git attributes protect the original bytes during checkout. The validator's built-in tests use temporary synthetic scores. The project tests cover the pickup, separate paths, MXL archives, repeated names, Excel exports, single mode, overwriting and invalid inputs.

### Operational notes

- The cleaning launcher exits with code 1 if the cleaner records file errors. Inspect the ignored count as well. The validator exits successfully when reports are produced, even if they contain findings. Configuration errors return code 2.
- The supplied modules retain their original Spanish messages and report labels. The launchers, help text and documentation are in English.
- music21 9.9.2 can emit a deprecation warning about `.flat` in the original cleaner. The warning does not prevent processing. Close Excel workbooks before regenerating them.
- The validator source retains its original machine-specific Windows path. The launcher overrides those defaults for execution and report metadata. Review that source line before making the repository public. Keep personal paths out of shared script edits by using command-line overrides.
- Local score collections, generated reports, virtual environments and build products are excluded by `.gitignore`. The example score is tracked.
