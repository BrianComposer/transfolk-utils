"""Keep relative score names stable for the validator's exact path matching."""

from collections import Counter, defaultdict
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from .dataCleaning import normalize_musicxml_corpus_new

_BATCH_SIZE = 256

_CONTAINER = b"""<?xml version="1.0" encoding="UTF-8"?>
<container>
  <rootfiles>
    <rootfile full-path="score.xml" media-type="application/vnd.recordare.musicxml+xml"/>
  </rootfiles>
</container>"""


def _pack_mxl(xml: Path, target: Path) -> None:
    """Wrap the cleaner's XML bytes without parsing or rewriting the score."""
    with ZipFile(target, "w") as archive:
        archive.writestr("mimetype", "application/vnd.recordare.musicxml")
        archive.writestr("META-INF/container.xml", _CONTAINER, compress_type=ZIP_DEFLATED)
        archive.write(xml, "score.xml", compress_type=ZIP_DEFLATED)


def _clean_batch(sources: list[Path], dest: Path, cleaned: Path, options: dict) -> dict:
    """Stage at most one batch at a time, keeping source files read-only."""
    compressed = sources[0].suffix.lower() == ".mxl"
    dest.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cleaned, prefix="tf-") as tmp:
        inputs, outputs = Path(tmp) / "in", Path(tmp) / "out"
        inputs.mkdir()
        names = {}
        for source in sources:
            name = source.with_suffix(source.suffix.lower()).name
            names[name] = source.name
            copyfile(source, inputs / name)

        result = normalize_musicxml_corpus_new(inputs, outputs, **options)
        for item in result["files"]:
            if item["status"] != "saved":
                continue
            target = dest / names[item["file"]]
            xml = Path(item["output"])
            if compressed:
                archive = Path(tmp) / "cleaned.mxl"
                _pack_mxl(xml, archive)
                archive.replace(target)
            else:
                xml.replace(target)
        return result["totals"]


def clean_files(corpus: Path, cleaned: Path, files: list[Path], **options) -> Counter:
    """Delegate all musical processing to the original cleaner."""
    # The upstream function uses the basename as its entire output path. Keep
    # the usual single-directory case as one direct call, with no extra copies.
    if all(p.parent == corpus and p.suffix.lower() != ".mxl" for p in files):
        result = normalize_musicxml_corpus_new(corpus, cleaned, **options)
        return Counter(result["totals"])

    # Group by exact suffix as well as folder so that a.xml, a.XML and a.mxl
    # can coexist on file systems that distinguish them.
    groups = defaultdict(list)
    totals = Counter()
    for source in files:
        relative = source.relative_to(corpus)
        target = cleaned / relative
        if not target.resolve().is_relative_to(cleaned):
            raise ValueError(f"Destination escapes the cleaned directory: {target}")
        if target.exists() and not options["overwrite"]:
            totals["ignored"] += 1
            continue
        groups[relative.parent, source.suffix].append(source)

    for (folder, suffix), sources in groups.items():
        print(f"Processing {folder} ({suffix})")
        for start in range(0, len(sources), _BATCH_SIZE):
            batch = sources[start : start + _BATCH_SIZE]
            totals.update(_clean_batch(batch, cleaned / folder, cleaned, options))
    return totals
