"""Regression tests for the shipped files, launchers and report locations."""

import hashlib
import json
import shutil
import subprocess
import sys
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "corpus" / "pickup.musicxml"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class OriginalFiles(unittest.TestCase):
    def test_exact_bytes_including_line_endings(self):
        expected = {
            "cleaning.dataCleaning": "8032010fb5a2eaf1951be36de696f109f9282cee156c5a6bd0c93756aa88672c",
            "validation.musicxml_corpus_validator": "99fc2c9b51a48b1071aff15d59166d430719e85e3db0c90875f4150b84e87064",
        }
        for module, digest in expected.items():
            with self.subTest(module=module):
                filename = find_spec(f"transfolk_utils.{module}").origin
                self.assertEqual(hashlib.sha256(Path(filename).read_bytes()).hexdigest(), digest)


class Workflow(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tf test ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.corpus = self.root / "examples" / "corpus"
        self.cleaned = self.root / "outputs" / "cleaned"
        self.reports = self.root / "outputs" / "reports"
        self.corpus.mkdir(parents=True)
        shutil.copyfile(DEMO, self.corpus / DEMO.name)
        shutil.copytree(ROOT / "scripts", self.root / "scripts")

    def launch(self, name, *args, status=0):
        script = self.root / "scripts" / f"{name}_corpus.py"
        proc = subprocess.run(
            [sys.executable, str(script), *map(str, args)],
            cwd=self.root / "examples",
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            timeout=180,
        )
        self.assertEqual(proc.returncode, status, proc.stdout)
        return proc.stdout

    def test_default_scripts_and_pickup_reports(self):
        self.launch("clean")
        self.launch("validate", "--no-plots")
        self.assertEqual((self.corpus / DEMO.name).read_bytes(), DEMO.read_bytes())
        xml = ElementTree.parse(self.cleaned / DEMO.name)
        self.assertIsNotNone(xml.find("./part/measure[1]/note[1]/rest"))
        self.assertIsNotNone(xml.find("./part/measure[last()]/note[last()]/rest"))
        for stage, count in (("before", 1), ("after", 0)):
            folder = self.reports / stage
            data = read_json(folder / "corpus_report.json")
            self.assertEqual(data["statistics"]["indicators"]["pickup_no_measures"]["files"], count)
            config = data["metadata"]["configuration"]
            self.assertEqual(config["CORPUS_BEFORE"], str(self.corpus))
            self.assertEqual(config["CORPUS_AFTER"], str(self.cleaned))
            self.assertEqual(config["OUTPUT_DIR"], str(self.reports))
            self.assertEqual(config["roots"], [str(self.corpus), str(self.cleaned)])
            self.assertTrue((folder / "corpus_issues.csv").is_file())
            with (folder / f"indicators_{stage}.xlsx").open("rb") as stream:
                book = load_workbook(stream, read_only=True)
                self.assertEqual(len(book.sheetnames), 18)
                self.assertIn("pickup_no_measures", book.sheetnames)
                book.close()
        comparison = self.reports / "comparison"
        stats = read_json(comparison / "comparison_statistics.json")
        self.assertEqual(stats["global_quality"]["paired"]["matched_files"], 1)
        self.assertEqual(stats["global_quality"]["after"]["score"], 100)
        self.assertTrue((comparison / "comparison_summary.csv").is_file())
        self.assertTrue((self.reports / "execution.log").is_file())

    def test_custom_paths_nested_names_and_compressed_files(self):
        source = self.root / "Canciones del año"
        dest = self.root / "clean scores"
        reports = self.root / "quality reports"
        for folder in ("A", "B"):
            (source / folder).mkdir(parents=True)
            shutil.copyfile(DEMO, source / folder / "song.xml")
        with ZipFile(source / "B" / "song.mxl", "w") as archive:
            archive.write(DEMO, "song.xml")
            archive.writestr(
                "META-INF/container.xml",
                '<container><rootfiles><rootfile full-path="song.xml"/></rootfiles></container>',
            )
        originals = {
            p.relative_to(source): p.read_bytes() for p in source.rglob("*") if p.is_file()
        }
        args = ("--corpus", source, "--cleaned", dest)
        self.launch("clean", *args, "--durations", "1/3", "1/2", "1", "2", "3", "4")
        self.assertEqual(
            {p.relative_to(dest) for p in dest.rglob("*") if p.is_file()}, set(originals)
        )
        for name, content in originals.items():
            self.assertEqual((source / name).read_bytes(), content)
        self.assertIn("Ignored: 3", self.launch("clean", *args))
        self.launch("validate", *args, "--reports", reports, "--no-plots", "--no-excel")
        stats = read_json(reports / "comparison" / "comparison_statistics.json")
        self.assertEqual(stats["global_quality"]["paired"]["matched_files"], 3)
        self.assertEqual(stats["distributions_after"]["interpretable"], 3)
        self.assertFalse(list(reports.rglob("*.xlsx")))

    def test_single_does_not_require_cleaned_scores(self):
        self.launch("validate", "--mode", "single", "--no-plots")
        data = read_json(self.reports / "corpus_report.json")
        self.assertEqual(data["metadata"]["configuration"]["roots"], [str(self.corpus)])
        self.assertFalse((self.reports / "comparison").exists())

    def test_existing_scores_and_explicit_overwrite(self):
        self.cleaned.mkdir(parents=True)
        existing = self.cleaned / DEMO.name
        existing.write_bytes(b"keep")
        self.launch("clean")
        self.assertEqual(existing.read_bytes(), b"keep")
        self.launch("clean", "--overwrite")
        self.assertEqual(ElementTree.parse(existing).getroot().tag, "score-partwise")

    def test_invalid_paths_and_durations(self):
        for path in (self.corpus, self.corpus / "child", self.corpus.parent):
            self.launch("clean", "--cleaned", path, status=2)
        self.launch("clean", "--corpus", self.root / "missing", status=2)
        self.launch("clean", "--durations", "1/0", status=2)
        self.launch("validate", "--mode", "single", "--reports", self.corpus, status=2)
        self.assertFalse(self.cleaned.exists())
        self.assertEqual((self.corpus / DEMO.name).read_bytes(), DEMO.read_bytes())

    def test_read_error_is_visible_to_automation(self):
        (self.corpus / "broken.xml").write_text("<invalid", encoding="utf-8")
        self.assertIn("Errors: 1", self.launch("clean", status=1))
        self.assertTrue((self.cleaned / DEMO.name).exists())
