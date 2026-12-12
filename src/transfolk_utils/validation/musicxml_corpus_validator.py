"""Auditoría MusicXML. Todas las duraciones se expresan en negras, en altura escrita.
Los indicadores de sospecha describen la codificación, no la intención editorial.
Se emparejan rutas relativas exactas. Las repeticiones no se despliegan.
"""

from __future__ import annotations
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timezone
from dataclasses import dataclass, field as data_field
from difflib import SequenceMatcher
from fractions import Fraction as F
import hashlib
import json
import logging
from pathlib import Path
import platform
import sys
from itertools import accumulate
from math import ceil, floor, log10, fsum
import zipfile
import warnings
from io import BytesIO
from importlib.metadata import version, PackageNotFoundError

from lxml import etree as ET
import matplotlib

matplotlib.use("Agg")
from matplotlib.colors import LogNorm
from matplotlib.ticker import FuncFormatter, LogLocator
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

try:
    from tqdm import tqdm
except ImportError:

    def tqdm(items, **kwargs):
        for i, item in enumerate(items, 1):
            print(f"\r{i}/{len(items)}", end="", flush=True)
            yield item
        print()


try:
    from music21 import converter
except ImportError:
    converter = None

# CONFIGURACIÓN DEL USUARIO
MODE = "compare"  # "single" o "compare"
CORPUS = r"C:\Users\Brian\Documents\Drive\TransFolk2\data\corpora\zaragoza_mingote"
CORPUS_DIR = rf"{CORPUS}\normalized"
CORPUS_BEFORE = CORPUS_DIR
CORPUS_AFTER = rf"{CORPUS}\cleaned"
OUTPUT_DIR = rf"{CORPUS}\reports\quality"
MIN_MIDI, MAX_MIDI = 30, 110
RECURSIVE = GENERATE_PLOTS = GENERATE_CSV = GENERATE_JSON = True
DETECT_DUPLICATES = CHECK_TUPLETS = CHECK_ANACRUSIS = CHECK_RHYTHM = (
    CHECK_VOICE_RANGE
) = True
RHYTHMIC_TOLERANCE = 0
RANGE_SEVERITY = "WARNING"
LARGE_LEAP = 12
SHORT_MELODY = 4
DENSE_MEASURE = 48
HIGH_REST_RATIO = 0.5
# Grosor de los trazos de datos en puntos (la cuadrícula se mantiene fina).
PLOT_LINEWIDTH = 6.0
GENERATE_EXCEL = True  # Dos libros de localización en modo compare.
# Orden de las 18 filas de referencia, compartido por gráfica, índice y hojas de Excel.
QUALITY_INDICATORS = (
    "invalid_durations",
    "invalid_ties",
    "invalid_tuplets",
    "malformed_anacrusis",
    "measure_number_gap",
    "measure_out_of_order",
    "multiple_parts",
    "multiple_staves",
    "multiple_voices",
    "no_time_signature",
    "out_of_range_notes",
    "overflow_measures",
    "pitch_above_range",
    "pitch_below_range",
    "rest_only_measures",
    "rhythmic_inconsistencies",
    "pickup_no_measures",
    "underfilled_measures",
)

FLAGS = """no_time_signature measure_number_gap multiple_parts multiple_staves multiple_voices has_chords
malformed_anacrusis pickup_no_measures duplicate_measure_numbers measure_out_of_order
pitch_below_range pitch_above_range has_anacrusis""".split()
LISTS = """overflow_measures underfilled_measures invalid_durations empty_measures rest_only_measures
invalid_tuplets rhythmic_inconsistencies invalid_ties out_of_range_notes grace_measures""".split()
COUNTS = """total_chords notes_inside_chords grace_notes total_notes total_rests total_measures total_parts
rounded_duration_notes total_part_measures total_voices total_staves max_simultaneous_notes tuplet_starts tuplet_modified_notes""".split()
METER_COUNTS = {
    "underfilled_measures": "underfilled_measure_count",
    "overflow_measures": "overflow_measure_count",
}
COUNTS += ["meter_measures_checked", *METER_COUNTS.values()]
FIELDS = "file code severity message part measure measure_index voice staff onset line expected observed start_measure start_measure_index".split()
TYPES = dict(
    zip(
        "maxima long breve whole half quarter eighth 16th 32nd 64th 128th 256th 512th 1024th".split(),
        [F(32, 2**i) for i in range(14)],
    )
)
RHY = {
    "OVERFLOW",
    "UNDERFILLED",
    "GAP",
    "OVERLAP",
    "INVALID_DURATION",
    "NOTATED_DURATION",
    "CURSOR",
    "CHORD_DURATION",
    "TUPLET_DURATION",
    "DIVISIONS",
}
CONTAINER_ERRORS = {"XML", "MXL", "STRUCTURE"}
STRUCTURE_ERRORS = CONTAINER_ERRORS | {
    "PART_STRUCTURE",
    "PART_IDS",
    "NO_MEASURES",
    "MEASURE_NUMBER",
}
QUALITY_METHOD = (
    "Q = 100 − media aritmética de las 18 prevalencias porcentuales de la gráfica. "
    "Cada prevalencia es 100 × obras afectadas / obras evaluables para ese indicador. "
    "Cada fila tiene el mismo peso, incluidas las tres filas de ámbito vocal. Los cálculos usan "
    "valores sin redondear. Si alguna fila carece de denominador, el índice queda sin determinar. "
    "La cobertura cuenta pares obra-indicador evaluados; los límites del corpus completo asignan "
    "todos los pares desconocidos primero a afectados y después a libres. Son límites, no intervalos de confianza."
)
# Una incidencia puede contribuir a varias listas. Los compases abreviados informativos
# se describen en underfilled_measures, pero sólo ERROR/WARNING cuentan como problemas rítmicos.
LIST_CODES = {
    "rhythmic_inconsistencies": RHY,
    "invalid_ties": {"TIE"},
    "invalid_tuplets": {"TUPLET", "TUPLET_COUNT", "TUPLET_DURATION"},
    "invalid_durations": {"INVALID_DURATION", "CHORD_DURATION"},
    "overflow_measures": {"OVERFLOW"},
    "underfilled_measures": {"UNDERFILLED"},
    "empty_measures": {"EMPTY"},
    "rest_only_measures": {"REST_ONLY"},
}
INDICATOR_BY_CODE = {
    **{code: field for field, codes in LIST_CODES.items() for code in codes},
    "TIE_UNVERIFIED": "invalid_ties",
    "VOCAL_RANGE": "out_of_range_notes",
    "PICKUP_FULL": "malformed_anacrusis",
    "PICKUP_NO_MEASURES": "pickup_no_measures",
    "PICKUP_COMPLEMENT": "has_anacrusis",
    "PICKUP_INFERRED": "has_anacrusis",
    "PICKUP_EXPLICIT": "has_anacrusis",
}
RANGE_FIELDS = ("out_of_range_notes", "pitch_below_range", "pitch_above_range")
PICKUP_FIELDS = ("has_anacrusis", "malformed_anacrusis", "pickup_no_measures")
METER_FIELDS = ("overflow_measures", "underfilled_measures", "rhythmic_inconsistencies")


def mark_incomplete(r: dict, fields, loc=None):
    """Conserva resultados positivos parciales y la localización de controles inconclusos."""
    loc = loc or {}
    for field in fields:
        r["_limits"].setdefault(field, set()).add(
            (loc.get("part"), loc.get("measure_index"))
        )


def file_prevalence(r: dict, field: str):
    value = r[field]
    if value is None:
        return None
    if value:
        return True
    return None if field in r["_limits"] else False


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def fingerprint(value) -> str:
    return digest(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


def xml(data: bytes):
    return ET.fromstring(
        data,
        ET.XMLParser(
            resolve_entities=False,
            no_network=True,
            remove_comments=True,
            remove_pis=True,
        ),
    )


def number(value):
    try:
        return F(value)
    except (ValueError, TypeError, ZeroDivisionError):
        return None


def issue(r, code, severity, message, loc=None, expected=None, observed=None):
    row = dict.fromkeys(FIELDS)
    row.update(
        file=r["file"], code=code, severity=severity, message=message, **(loc or {})
    )
    row.update(
        expected=None if expected is None else str(expected),
        observed=None if observed is None else str(observed),
    )
    r["issues"].append(row)
    for field, codes in LIST_CODES.items():
        if code in codes and r[field] is not None:
            if field == "rhythmic_inconsistencies" and severity not in (
                "ERROR",
                "WARNING",
            ):
                continue
            r[field].append(
                {
                    k: row[k]
                    for k in (
                        "code",
                        "severity",
                        "part",
                        "measure",
                        "measure_index",
                        "voice",
                        "staff",
                        "onset",
                        "line",
                        "expected",
                        "observed",
                        "start_measure",
                        "start_measure_index",
                    )
                }
            )
    return row


def template(name: str) -> dict:
    return dict(
        file=name,
        file_id=digest(name.encode()),
        sha256=None,
        xml_error=None,
        parser_error=None,
        parser_input=None,
        no_clef=None,
        clef_declarations=[],
        parser_warning_count=None,
        analyzed=False,
        quality_score=None,
        quality_basis=None,
        quality_indicators_assessed=0,
        incomplete_indicators=[],
        _limits={},
        _structure_measures={"multiple_voices": [], "multiple_staves": []},
        _repeated_measures=set(),
        pickup_durations={},
        issues=[],
        warnings=[],
        errors=[],
        min_midi_pitch=None,
        max_midi_pitch=None,
        melodic_range=None,
        anacrusis_duration=None,
        duration=None,
        musical_hash=None,
        signatures={},
        pitches={},
        fingerprints={},
        out_of_range_pct=None,
        **dict.fromkeys(FLAGS + LISTS + COUNTS),
    )


def meter(node):
    beats, units = node.findall("beats"), node.findall("beat-type")
    if not beats and node.find("senza-misura") is not None:
        return None, "senza-misura"
    label = "+".join(f"{a.text}/{b.text}" for a, b in zip(beats, units))
    try:
        if not beats or len(beats) != len(units):
            return None, label or "indeterminado"
        pairs = [
            ([int(k) for k in a.text.split("+")], int(b.text))
            for a, b in zip(beats, units)
        ]
        if any(den <= 0 or min(nums) <= 0 for nums, den in pairs):
            return None, label
        return sum(4 * F(sum(nums), den) for nums, den in pairs), "+".join(
            "+".join(map(str, nums)) + "/" + str(den) for nums, den in pairs
        )
    except (AttributeError, TypeError, ValueError, ZeroDivisionError):
        return None, label or "indeterminado"


def dotted(kind, dots):
    return TYPES[kind] * (2 - F(1, 2**dots)) if kind in TYPES else None


@dataclass
class ChordAnchor:
    start: F
    voice: str
    staff: str
    grace: bool
    duration: F
    event_index: int
    tones: int = 1


def tuplet_numbers(mod):
    """Lee la razón acumulada sin reducir el número escrito, por ejemplo 6:4."""
    if mod is None:
        return None
    actual = number(mod.findtext("actual-notes"))
    normal = number(mod.findtext("normal-notes"))
    if any(n is None or n <= 0 or n.denominator != 1 for n in (actual, normal)):
        return None
    return actual, normal


def written_unit(value):
    """¿Puede ser una figura MusicXML, incluidos los puntillos?"""
    base = max((length for length in TYPES.values() if length <= value), default=None)
    if base is None:
        return False
    # Una figura con d puntillos vale base × (2 − 1/2**d).
    remainder = 2 - value / base
    denominator = remainder.denominator
    return remainder.numerator == 1 and (denominator & (denominator - 1)) == 0


@dataclass
class TupletGroup:
    loc: dict
    opened: int
    count: F | None
    unit: F | None
    nested: bool = False
    written: F | None = F(0)
    sounding: F | None = F(0)
    direct_scales: set = data_field(default_factory=set)
    counts: set = data_field(default_factory=set)
    units: set = data_field(default_factory=set)
    written_values: set[F] = data_field(default_factory=set)

    def check_size(self, report, stop):
        count = self.count
        if count is None and len(self.counts) == 1:
            count = next(iter(self.counts))
        unit = self.unit
        if unit is None and len(self.units) == 1:
            unit = next(iter(self.units))
        span = self.written
        if self.nested:
            # Los hijos subdividen el tiempo del padre. Quitar sólo el factor
            # acumulado del padre devuelve sus unidades escritas locales.
            span = (
                self.sounding / next(iter(self.direct_scales))
                if self.sounding is not None and len(self.direct_scales) == 1
                else None
            )
        if span is None or not count or count <= 0 or len(self.direct_scales) > 1:
            mark_incomplete(report, ("invalid_tuplets",), self.loc)
            issue(
                report,
                "TUPLET_CARDINALITY",
                "UNVERIFIED",
                "Faltan datos para medir el grupo en su unidad local",
                self.loc,
            )
            return

        # Sin unidad declarada, dos corcheas con puntillo pueden ocupar las
        # tres corcheas escritas de un tresillo. Contar ataques daría dos.
        if unit is None:
            implied = span / count
            if written_unit(implied):
                return
            message = (
                "La extensión dividida por el número del grupo no da una figura escrita"
            )
            expected, observed = (
                f"{count} unidades de una figura",
                f"{implied} negras por unidad",
            )
        elif span != count * unit:
            # Algunos exportadores declaran la figura larga de un grupo mixto
            # como unidad. En negra + corchea de tresillo, las figuras aportan
            # 2 + 1 corcheas. Guardar la discrepancia sin invalidar ese ritmo.
            implied = span / count
            if (
                not self.nested
                and self.sounding is not None
                and self.counts == {count}
                and unit in self.written_values
                and implied < unit
                and implied in self.written_values
                and all((v / implied).denominator == 1 for v in self.written_values)
            ):
                issue(
                    report,
                    "TUPLET_UNIT_MISMATCH",
                    "INFO",
                    "La unidad declarada y la deducida de las figuras difieren "
                    "(en negras). Las figuras escritas completan la proporción en la unidad deducida.",
                    self.loc,
                    expected=unit,
                    observed=implied,
                )
                return
            message = "La suma de figuras y silencios difiere de la extensión declarada del grupo"
            expected, observed = count, span / unit
        else:
            return
        issue(
            report,
            "TUPLET_COUNT",
            "WARNING",
            message,
            dict(
                stop,
                start_measure=self.loc["measure"],
                start_measure_index=self.loc["measure_index"],
            ),
            expected,
            observed,
        )


class TupletTracker:
    """Marcas gráficas por voz y nivel. Cada acorde aporta un solo evento."""
    def __init__(self, report: dict):
        self.report = report
        self.voices = defaultdict(dict)
        self.sequence = 0
        self.reported_implicit = False

    def note(self, tones, voice, loc):
        n = tones[0]
        grace = n.find("grace") is not None
        groups = self.voices[voice, grace]
        marks = []
        previous_marks = set()
        for tone in tones:
            local = tone.findall("notations/tuplet")
            marks.extend(
                m
                for m in local
                if (m.get("type"), m.get("number", "1")) not in previous_marks
            )
            previous_marks.update((m.get("type"), m.get("number", "1")) for m in local)
        mod = next(
            (m for tone in tones if (m := tone.find("time-modification")) is not None),
            None,
        )
        if not marks and any(
            t.get("type") in ("start", "stop")
            for tone in tones
            for t in tone.findall("notations/ornaments/tremolo")
        ):
            return
        if not groups and not marks:
            if mod is not None and not self.reported_implicit:
                self.reported_implicit = True
                issue(
                    self.report,
                    "TUPLET_GROUP_IMPLICIT",
                    "INFO",
                    "Razón temporal sin límites gráficos declarados. Se comprueba cada figura.",
                    loc,
                )
            return

        self.sequence += 1
        opening = [m for m in marks if m.get("type") == "start"]
        closing = [m.get("number", "1") for m in marks if m.get("type") == "stop"]
        for m in marks:
            if m.get("type") not in ("start", "stop"):
                issue(
                    self.report,
                    "TUPLET",
                    "ERROR",
                    "Tipo de delimitador de tuplet inválido",
                    loc,
                    observed=m.get("type"),
                )
        if opening:
            for g in groups.values():
                g.nested = True
        for mark in opening:
            ident = mark.get("number", "1")
            if ident in groups:
                previous = groups[ident].loc
                issue(
                    self.report,
                    "TUPLET",
                    "ERROR",
                    "Inicio de tuplet repetido",
                    dict(
                        loc,
                        start_measure=previous["measure"],
                        start_measure_index=previous["measure_index"],
                    ),
                    observed=ident,
                )
            unit = dotted(
                mark.findtext("tuplet-actual/tuplet-type"),
                len(mark.findall("tuplet-actual/tuplet-dot")),
            )
            count = number(mark.findtext("tuplet-actual/tuplet-number"))
            for value in mark.findall("*/tuplet-number"):
                declared = number(value.text)
                if declared is None or declared <= 0 or declared.denominator != 1:
                    issue(
                        self.report,
                        "TUPLET",
                        "ERROR",
                        "El número declarado del grupo debe ser un entero positivo",
                        loc,
                        observed=value.text,
                    )
            groups[ident] = TupletGroup(loc, self.sequence, count, unit)
            self.report["tuplet_starts"] += 1

        value = dotted(n.findtext("type"), len(n.findall("dot")))
        numbers = tuplet_numbers(mod)
        scale = numbers[1] / numbers[0] if numbers else None
        for g in groups.values():
            if value is not None:
                g.written_values.add(value)
            g.written = (
                g.written + value
                if g.written is not None and value is not None
                else None
            )
            g.sounding = (
                g.sounding + value * scale
                if g.sounding is not None and value is not None and scale is not None
                else None
            )
        if groups and numbers:
            latest = max(g.opened for g in groups.values())
            innermost = [g for g in groups.values() if g.opened == latest]
            if len(innermost) == 1:
                innermost[0].direct_scales.add(scale)
            if len(groups) == 1:
                g = innermost[0]
                g.counts.add(numbers[0])
                unit = dotted(
                    mod.findtext("normal-type"), len(mod.findall("normal-dot"))
                )
                if unit is not None:
                    g.units.add(unit)

        # Los cierres de una misma figura son simultáneos. Su orden XML no
        # establece el orden de anidación (incluye el ejemplo anidado del W3C).
        closing_set = set(closing)
        for ident in closing:
            g = groups.get(ident)
            if g is None:
                issue(
                    self.report,
                    "TUPLET",
                    "WARNING",
                    "Final de tuplet sin inicio",
                    loc,
                    observed=ident,
                )
                continue
            for other_id, other in groups.items():
                if other_id == ident:
                    continue
                if other_id not in closing_set and other.opened > g.opened:
                    issue(
                        self.report,
                        "TUPLET",
                        "WARNING",
                        "Grupos de tuplet con extremos cruzados",
                        loc,
                        observed=ident,
                    )
                    break
            for other_id, other in groups.items():
                if other_id != ident and other.opened == g.opened:
                    if other_id in closing_set:
                        g.nested = (
                            True  # Ambos límites coinciden y el nivel local es ambiguo.
                        )
                    other.nested = True
            g.check_size(self.report, loc)
            del groups[ident]

    def finish(self):
        for groups in self.voices.values():
            for ident, g in groups.items():
                issue(
                    self.report,
                    "TUPLET",
                    "WARNING",
                    "Tuplet abierto al final",
                    g.loc,
                    observed=ident,
                )


def measure_coverage(lanes, capacity):
    """Unión de notas y silencios dentro del compás, y final del último evento."""
    intervals = sorted((a, b) for lane in lanes.values() for a, b, _, _ in lane)
    covered = last_end = F(0)
    for start, stop in intervals:
        left = max(start, last_end)
        right = min(stop, capacity)
        if right > left:
            covered += right - left
        last_end = max(last_end, stop)
    return covered, last_end


def missing_pickup_rests(lanes, sound, capacity, span, marked, closing_span, tol):
    """Duración de los silencios iniciales esperada y escrita, en negras, si falta relleno."""
    if span > capacity + tol:
        return None
    first = min(a for a, b, v in sound)
    written_left, _ = measure_coverage(lanes, first)
    covered, _ = measure_coverage(lanes, span)
    # Desde la primera nota hasta la barra debe haber figuras con duración.
    if (span - first) - (covered - written_left) > tol:
        return None
    expected_left = first + max(F(0), capacity - span)
    if abs(span - capacity) <= tol:
        last = max(b for a, b, v in sound)
        trailing = span - last
        # Un silencio final en un compás ordinario también puede ser intencional.
        if (marked and first <= tol) or (
            closing_span is not None and abs(first + trailing - closing_span) <= tol
        ):
            expected_left += trailing
    if expected_left > written_left + tol:
        return expected_left, written_left
    return None


def voice_texture(sound):
    """Episodios de simultaneidad dentro de una parte, sin depender del orden XML."""
    changes = defaultdict(Counter)
    for a, b, v in sound:
        changes[a][v] += 1
        changes[b][v] -= 1
    active = Counter()
    episodes = []
    previous = None
    for t in sorted(changes):
        active.update(changes[t])
        active = +active
        shape = (len(active), active.total())
        if shape != previous and shape[1] > 1:
            episodes.append(shape)
        previous = shape
    return episodes


def check_clefs(root, parts, r):
    """Presencia declarada por partitura y por parte. Una declaración persiste entre compases."""
    declarations = []
    parsed_nodes = set()
    missing_parts = []
    for pi, part in enumerate(parts, 1):
        first_pitched = None
        has_clef = False
        for bi, bar in enumerate(part.findall("measure"), 1):
            loc = dict(part=pi, measure=bar.get("number"), measure_index=bi)
            if first_pitched is None:
                note = bar.find("note/pitch")
                if note is not None:
                    first_pitched = dict(loc, line=note.sourceline)
            for clef in bar.findall("attributes/clef"):
                has_clef = True
                parsed_nodes.add(clef)
                where = dict(loc, staff=clef.get("number", "1"), line=clef.sourceline)
                sign = (clef.findtext("sign") or "").strip()
                declarations.append(
                    dict(
                        where,
                        part_id=part.get("id"),
                        sign=sign,
                        staff_line=clef.findtext("line"),
                        printed=clef.get("print-object", "yes"),
                    )
                )
                if not sign:
                    issue(
                        r,
                        "CLEF_SIGN_MISSING",
                        "WARNING",
                        "Declaración de clave sin signo",
                        where,
                    )
        if first_pitched is not None and not has_clef:
            missing_parts.append((part.get("id"), first_pitched))
    r["clef_declarations"] = declarations
    # Un elemento fuera de attributes es evidencia de una etiqueta, pero su alcance no es inequívoco.
    other = [node for node in root.iter("clef") if node not in parsed_nodes]
    for element in other:
        issue(
            r,
            "CLEF_LOCATION",
            "UNVERIFIED",
            "Etiqueta de clave fuera de los atributos de un compás",
            {"line": element.sourceline},
            observed=element.getparent().tag,
        )
    r["no_clef"] = (
        False if declarations else (None if other or not missing_parts else True)
    )
    if r["no_clef"] is True:
        issue(
            r,
            "NO_CLEF",
            "WARNING",
            "Ninguna parte de la partitura declara una clave en el XML",
            expected="measure/attributes/clef",
            observed="0 declaraciones; hay notas con altura",
        )
    elif declarations:
        for ident, where in missing_parts:
            issue(
                r,
                "PART_CLEF_UNSPECIFIED",
                "INFO",
                "Parte con notas sin declaración propia de clave",
                where,
                observed=ident,
            )


@dataclass
class TieEnd:
    bar: int
    start: F
    duration: F
    pitch: F | None
    kind: str
    level: str
    passes: str
    grace: bool
    loc: dict
    mixed: bool = False


def read_tie_marks(note):
    """Devuelve extremos musicales y su numeración; conserva el orden de los signos gráficos."""
    sound = [
        (n.get("type", ""), n.get("time-only", "").strip()) for n in note.findall("tie")
    ]
    drawn = [
        (n.get("type", ""), n.get("number", "").strip())
        for n in note.findall("notations/tied")
    ]
    if not sound and not drawn:
        return [], (), False
    # Un start seguido de stop sobre la MISMA nota puede representar un arco gráfico
    # que sale hacia una coda/repetición. El orden inverso sí expresa una cadena.
    graphical = defaultdict(list)
    for typ, level in drawn:
        if typ in ("start", "stop"):
            graphical[level].append(typ)
    by_type = defaultdict(list)
    for level, types in graphical.items():
        if types == ["start", "stop"]:
            continue
        for typ in types:
            by_type[typ].append(level)
    audible_types = {kind for kind, passes in sound if kind in ("start", "stop")}
    mixed = bool(audible_types and by_type and audible_types != set(by_type))
    result = []
    if sound:
        # La capa sonora define los extremos. El número gráfico ayuda con los unísonos.
        order = Counter()
        for typ, passes in sound:
            if typ not in ("start", "stop"):
                continue
            levels = by_type[typ]
            index = order[typ]
            level = (
                levels[index]
                if index < len(levels)
                else (levels[0] if len(levels) == 1 else "")
            )
            result.append((typ, level, passes))
            order[typ] += 1
        if mixed:
            for typ, levels in by_type.items():
                if typ not in audible_types:
                    result.extend((typ, level, "") for level in levels)
    else:
        for typ, levels in by_type.items():
            result.extend((typ, level, "") for level in levels)
    # La huella musical no cambia al duplicar las mismas instrucciones en sonido y dibujo.
    special = tuple((typ, lvl) for typ, lvl in drawn if typ == "let-ring")
    graphic_only = tuple(
        sorted(
            level
            for level, types in graphical.items()
            if types == ["start", "stop"] and not sound
        )
    )
    signature = (
        (tuple(sorted(result)), special, graphic_only)
        if result or special or graphic_only
        else ()
    )
    if (
        not sound and not result
    ):  # Un continue gráfico también puede acompañar una nota intermedia.
        result.extend((typ, level, "") for typ, level in drawn if typ == "continue")
    return result, signature, mixed


def tie_routes(parts):
    """Límites de repetición y saltos. MusicXML puede marcarlos sólo en la primera parte."""
    incoming, outgoing, branched = set(), set(), set()
    for part in parts:
        bars = part.findall("measure")
        forward = 0
        for bi, bar in enumerate(bars):
            for line in bar.findall("barline"):
                side = line.get("location", "right")
                repeat = line.find("repeat")
                if repeat is not None:
                    if repeat.get("direction") == "forward":
                        forward = bi if side == "left" else bi + 1
                        incoming.add(forward)
                    elif repeat.get("direction") == "backward":
                        end = bi if side == "right" else bi - 1
                        outgoing.add(end)
                        incoming.add(forward)
                        forward = end + 1
                if line.find("ending") is not None:
                    edge = bi if side == "left" else bi + 1
                    incoming.add(edge)
                    outgoing.add(edge - 1)
            for el in bar.iter("sound"):
                if any(
                    el.get(k) is not None
                    for k in (
                        "dacapo",
                        "dalsegno",
                        "tocoda",
                        "forward-repeat",
                        "segno",
                        "coda",
                        "fine",
                    )
                ):
                    branched.add(bi)
                    if el.get("dacapo") is not None:
                        incoming.add(0)
            if (
                bar.find(".//direction-type/segno") is not None
                or bar.find(".//direction-type/coda") is not None
            ):
                branched.add(bi)
    return incoming, outgoing, branched


def check_ties(
    r, events, parts, bar_lengths, part_bar_lengths, aligned, unreliable_bars, tol, notes
):
    """Comprueba el destino de cada ligadura saliente en el siguiente ataque de su voz."""
    if not any(e.kind in ("start", "continue") for e in events):
        return
    by_part = defaultdict(list)
    for e in events:
        by_part[e.loc["part"]].append(e)

    # Un acorde es un ataque con varias alturas. Los silencios también ocupan
    # su posición en la voz. Las notas simultáneas de otra voz no se intercalan.
    attacks = defaultdict(lambda: defaultdict(set))
    for pi, bi, onset, _, voice, pitch, _, grace, _, _ in notes:
        if pi in by_part and not grace:
            value = "rest" if pitch == "rest" else number(pitch)
            attacks[pi, voice][bi, onset].add(value)
    order = {lane: sorted(groups) for lane, groups in attacks.items()}

    _, repeat_ends, jumps = tie_routes(parts)
    for pi, marks in by_part.items():
        local_lengths = part_bar_lengths[pi]
        lengths = (
            [max(bar_lengths[i]) for i in range(len(local_lengths))]
            if aligned
            else local_lengths
        )
        starts = list(accumulate(lengths, initial=F(0)))
        local_starts = list(accumulate(local_lengths, initial=F(0)))

        # Un cierre explícito puede identificar una prolongación entre voces.
        # Una nota sin marca en otra voz no demuestra ese cambio.
        closes = defaultdict(list)
        for e in marks:
            if e.kind in ("stop", "continue") and not e.grace:
                closes[starts[e.bar] + e.start].append(e)
        close_times = sorted(closes)

        for e in marks:
            if e.kind not in ("start", "continue") or e.pitch is None:
                continue
            voice = e.loc["voice"]
            end = starts[e.bar] + e.start + e.duration
            lane = pi, voice
            positions = order.get(lane, ())
            i = bisect_right(positions, (e.bar, e.start))
            bar = e.bar
            when = None
            pitches = set()
            if i < len(positions):
                bar, offset = positions[i]
                when = starts[bar] + offset
                pitches = attacks[lane][bar, offset]
                if abs(when - end) <= tol and e.pitch in pitches:
                    continue

            left = bisect_left(close_times, end - tol)
            right = bisect_right(close_times, end + tol)
            if any(
                dest.loc["voice"] != voice
                and dest.pitch == e.pitch
                and (dest.bar, dest.start) > (e.bar, e.start)
                and (not e.level or not dest.level or dest.level == e.level)
                and (not e.passes or not dest.passes or dest.passes == e.passes)
                for t in close_times[left:right]
                for dest in closes[t]
            ):
                continue

            ambiguous_time = bar != e.bar and (
                not aligned
                or starts[bar] - starts[e.bar] != local_starts[bar] - local_starts[e.bar]
            )
            ends_at_repeat = (
                e.bar in repeat_ends and abs(e.start + e.duration - lengths[e.bar]) <= tol
            )
            if (
                e.grace or e.mixed or e.passes or e.duration <= 0
                or None in pitches or ambiguous_time or ends_at_repeat or e.bar in jumps
                or any(b in jumps or b in repeat_ends for b in range(e.bar, bar))
                or any((pi, b) in unreliable_bars for b in range(e.bar, bar + 1))
            ):
                mark_incomplete(r, ("invalid_ties",), e.loc)
                issue(
                    r, "TIE_UNVERIFIED", "UNVERIFIED",
                    "Destino de ligadura con altura, tiempo o recorrido incierto", e.loc,
                )
                continue

            if when is None:
                reason, observed = "Ligadura saliente al final de la voz", "sin figura siguiente"
            elif pitches == {"rest"}:
                reason, observed = "La ligadura desemboca en un silencio", "silencio"
            elif e.pitch in pitches:
                issue(
                    r, "TIE_TIMING", "INFO",
                    "La altura coincide, pero las figuras no son contiguas",
                    e.loc, expected="0 negras de separación", observed=f"{when - end} negras",
                )
                continue
            else:
                reason = "La figura siguiente de la voz tiene otra altura"
                observed = "MIDI " + ", ".join(str(p) for p in sorted(pitches - {"rest"}))
            issue(r, "TIE", "WARNING", reason, e.loc, f"MIDI {e.pitch} al final de la nota", observed)


def analyze_music(root, r):
    """Lee el cursor XML antes de cualquier normalización de music21."""
    parts = root.findall("part")
    if not parts or root.find("part-list") is None:
        issue(r, "PART_STRUCTURE", "ERROR", "Falta part-list o contenido de partes")
    declared = [n.get("id") for n in root.findall("part-list/score-part")]
    actual = [p.get("id") for p in parts]
    if (
        Counter(declared) != Counter(actual)
        or None in actual
        or len(actual) != len(set(actual))
    ):
        issue(
            r,
            "PART_IDS",
            "ERROR",
            "Identificadores de parte incompatibles",
            expected=declared,
            observed=actual,
        )
    r.update(dict.fromkeys(FLAGS, False))
    r.update({k: [] for k in LISTS})
    r.update(dict.fromkeys(COUNTS, 0))
    r.update(total_parts=len(parts), multiple_parts=len(parts) > 1)
    events, measures, meters, sound_events = [], [], [], []
    bar_lengths = defaultdict(list)
    bar_labels = [[bar.get("number") for bar in p.findall("measure")] for p in parts]
    aligned = all(labels == bar_labels[0] for labels in bar_labels)
    time_reliable = True
    opening_bars = []
    opening_lanes, opening_sound = {}, []
    second_capacities, final_capacities = set(), set()
    unreliable_bars = set()
    part_bar_lengths = defaultdict(list)
    tie_events = []
    voice_textures = []
    pitch_incomplete = False
    tie_marks = []
    seen_attrs = set()
    tol = F(str(RHYTHMIC_TOLERANCE))
    check_clefs(root, parts, r)
    for pi, part in enumerate(parts, 1):
        divisions, capacity, previous_number = None, None, None
        numbered_meters = {}
        part_attrs = set()
        last_meter = {}
        texture = []
        pickup_meter = None
        first_meter = None
        labels, voices, staves = set(), set(), {"1"}
        declared_staves = 1
        tuplets = TupletTracker(r)
        melody, attributes = defaultdict(lambda: defaultdict(list)), {}
        pickup = None
        bars = part.findall("measure")
        if not bars:
            issue(r, "NO_MEASURES", "ERROR", "Parte sin compases", {"part": pi})
        for bi, bar in enumerate(bars):
            label = bar.get("number")
            loc = dict(
                part=pi, measure=label, measure_index=bi + 1, line=bar.sourceline
            )

            def add(code, severity, msg, expected=None, observed=None, where=None):
                return issue(r, code, severity, msg, where or loc, expected, observed)

            if label is None:
                add("MEASURE_NUMBER", "ERROR", "Falta número de compás")
            repeated = label is not None and label in labels
            if repeated:
                r["_repeated_measures"].add((pi, label))
                r["duplicate_measure_numbers"] = True
                add("DUPLICATE_NUMBER", "WARNING", "Número de compás repetido")
            labels.add(label)
            try:
                current = int(label)
            except (TypeError, ValueError):
                current = None  # Las numeraciones no enteras pueden ser legítimas.
            if current is not None and previous_number is not None:
                if current > previous_number + 1:
                    r["measure_number_gap"] = True
                    add(
                        "NUMBER_GAP",
                        "WARNING",
                        "Salto en la numeración",
                        previous_number + 1,
                        current,
                    )
                elif current < previous_number:
                    r["measure_out_of_order"] = True
                    add(
                        "NUMBER_ORDER",
                        "WARNING",
                        "Número de compás decreciente",
                        previous_number + 1,
                        current,
                    )
            previous_number = current
            cursor = end = F(0)
            lanes = defaultdict(list)
            anchor = None
            grace_order = Counter()
            tuplet_events = []
            note_count = rest_count = 0
            sound = []
            bar_voices, bar_staves = set(), set()
            declared_here = False
            metric_known = True
            changed_meter = False
            for n in bar:
                if n.tag == "attributes":
                    if n.find("divisions") is not None:
                        divisions = number(n.findtext("divisions"))
                        if divisions is None or divisions <= 0:
                            add("DIVISIONS", "ERROR", "Divisions debe ser positivo")
                            divisions = None
                    num = number(n.findtext("staves"))
                    if num and num.denominator == 1 and num > 0:
                        declared_staves = int(num)
                        declared_here |= declared_staves > 1
                        staves.update(str(i + 1) for i in range(int(num)))
                    for attr in n:
                        if attr.tag not in ("clef", "key", "time"):
                            continue
                        seen_attrs.add(attr.tag)
                        part_attrs.add(attr.tag)
                        key = attr.tag, attr.get("number", "1")
                        val = tuple(
                            (x.tag, (x.text or "").strip())
                            for x in attr.iterdescendants()
                        )
                        if key in attributes and attributes[key] != val:
                            add(
                                attr.tag.upper() + "_CHANGE",
                                "INFO",
                                "Cambio de " + attr.tag,
                            )
                        attributes[key] = val
                        if attr.tag == "time":
                            length, ts = meter(attr)
                            number_staff = attr.get("number")
                            if number_staff is None:
                                capacity = length
                                numbered_meters.clear()
                            else:
                                numbered_meters[number_staff] = length
                            if last_meter.get(number_staff) != ts:
                                meters.append(
                                    (pi, bi, str(cursor), number_staff or "*", ts)
                                )
                                last_meter[number_staff] = ts
                            r["signatures"][ts] = r["signatures"].get(ts, 0) + 1
                            if length is None and attr.find("senza-misura") is None:
                                add(
                                    "INVALID_METER",
                                    "ERROR",
                                    "Indicación de compás incompleta o inválida",
                                    observed=ts,
                                )
                            changed_meter |= cursor != 0
                    continue
                if n.tag not in ("backup", "forward", "note"):
                    continue
                raw = number(n.findtext("duration"))
                dur = raw / divisions if raw is not None and divisions else None
                if n.tag != "note":
                    anchor = None
                    if dur is None or dur <= 0:
                        metric_known = False
                        add(
                            "INVALID_DURATION",
                            "ERROR",
                            "Desplazamiento temporal inválido",
                        )
                        continue
                    cursor += dur if n.tag == "forward" else -dur
                    if cursor < 0:
                        metric_known = False
                        add("CURSOR", "ERROR", "Backup anterior al inicio", 0, cursor)
                    end = max(cursor, end)
                    continue
                chord = n.find("chord") is not None
                voice = n.findtext("voice", anchor.voice if chord and anchor else "1")
                staff = n.findtext("staff", anchor.staff if chord and anchor else "1")
                voices.add(voice)
                staves.add(staff)
                bar_voices.add(voice)
                bar_staves.add(staff)
                pos = dict(
                    loc, voice=voice, staff=staff, onset=str(cursor), line=n.sourceline
                )
                grace = n.find("grace") is not None
                rest = n.find("rest") is not None
                kind = n.findtext("type")
                if (
                    sum(
                        n.find(tag) is not None
                        for tag in ("pitch", "unpitched", "rest")
                    )
                    != 1
                ):
                    add(
                        "NOTE_CONTENT",
                        "ERROR",
                        "Cada nota requiere exactamente pitch, unpitched o rest",
                        where=pos,
                    )

                if grace:
                    r["grace_notes"] += int(not rest)
                    if loc not in r["grace_measures"]:
                        r["grace_measures"].append(loc.copy())
                    if raw is not None:
                        add(
                            "GRACE_DURATION",
                            "WARNING",
                            "Adorno con duración métrica explícita",
                            where=pos,
                        )
                    dur = F(0)
                elif dur is None or dur <= 0:
                    metric_known = False
                    add(
                        "INVALID_DURATION",
                        "ERROR",
                        "Duración ausente, no positiva o divisions inválido",
                        observed=n.findtext("duration"),
                        where=pos,
                    )
                    dur = F(0)
                start = cursor
                chord_member = bool(
                    chord and not rest and anchor and anchor.grace == grace
                )
                if chord_member:
                    start = anchor.start
                    pos["onset"] = str(start)
                    if dur > anchor.duration + tol:
                        add(
                            "CHORD_DURATION",
                            "ERROR",
                            "Nota del acorde más larga que la nota base",
                            anchor.duration,
                            dur,
                            pos,
                        )
                    if anchor.tones == 1:
                        head = events[anchor.event_index]
                        events[anchor.event_index] = head[:-1] + (True,)
                        r["total_chords"] += 1
                        r["notes_inside_chords"] += 1
                    anchor.tones += 1
                    r["notes_inside_chords"] += 1
                elif chord:
                    metric_known = False
                    add(
                        "CHORD_ANCHOR",
                        "ERROR",
                        "Acorde sin nota precedente compatible",
                        where=pos,
                    )
                else:
                    anchor = (
                        ChordAnchor(start, voice, staff, grace, dur, len(events))
                        if not rest
                        else None
                    )
                    cursor += dur
                end = max(end, start + dur)
                if grace and not chord:
                    grace_order[(voice, start)] += 1
                if not grace and dur > 0:
                    lanes[voice].append((start, start + dur, chord, staff))
                written = dotted(kind, len(n.findall("dot")))
                mod = n.find("time-modification")
                tremolo = any(
                    t.get("type") in ("start", "stop")
                    for t in n.findall("notations/ornaments/tremolo")
                )
                if mod is not None:
                    numbers = tuplet_numbers(mod)
                    if not tremolo:
                        r["tuplet_modified_notes"] += 1
                    if numbers:
                        a, b = numbers
                        # La razón temporal se aplica a la figura escrita de esta nota,
                        # incluso si la unidad declarada del grupo es otra.
                        written = written * b / a if written else None
                    else:
                        written = None
                        if CHECK_TUPLETS and not tremolo:
                            add(
                                "TUPLET",
                                "ERROR",
                                "Relación temporal inválida",
                                where=pos,
                            )
                    if (
                        CHECK_TUPLETS
                        and numbers
                        and not tremolo
                        and not grace
                        and (written is None or dur <= 0)
                    ):
                        mark_incomplete(r, ("invalid_tuplets",), pos)
                        add(
                            "TUPLET_TIMING_UNVERIFIED",
                            "UNVERIFIED",
                            "No hay figura o duración efectiva para contrastar la razón temporal",
                            where=pos,
                        )
                if (
                    written is not None
                    and not grace
                    and raw is not None
                    and raw > 0
                    and divisions
                    and abs(written - dur) > tol
                    and n.find("rest[@measure='yes']") is None
                ):
                    expected_ticks = written * divisions
                    nearest_grid = (
                        raw.denominator == 1
                        and expected_ticks.denominator != 1
                        and raw in (floor(expected_ticks), ceil(expected_ticks))
                    )
                    if nearest_grid:
                        r["rounded_duration_notes"] += 1
                    elif mod is not None and CHECK_TUPLETS and not tremolo:
                        add(
                            "TUPLET_DURATION",
                            "WARNING",
                            "Difieren duración efectiva y notada del tuplet",
                            written,
                            dur,
                            pos,
                        )
                    elif CHECK_RHYTHM:
                        add(
                            "NOTATED_DURATION",
                            "WARNING",
                            "Difieren duración notada y efectiva",
                            written,
                            dur,
                            pos,
                        )
                if CHECK_TUPLETS:
                    if chord_member:
                        tuplet_events[-1][0].append(n)
                    else:
                        tuplet_events.append(([n], voice, pos))
                pitch = None
                if rest:
                    rest_count += 1
                    r["total_rests"] += 1
                    if chord or n.find("pitch") is not None:
                        add(
                            "REST_STRUCTURE",
                            "ERROR",
                            "Silencio con acorde o altura",
                            where=pos,
                        )
                else:
                    note_count += 1
                    r["total_notes"] += 1
                    try:
                        step = n.findtext("pitch/step")
                        octave = int(n.findtext("pitch/octave"))
                        alter = F(n.findtext("pitch/alter", "0"))
                        pitch = float(
                            12 * (octave + 1)
                            + dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)[step]
                            + alter
                        )
                        accidental = {-2: "bb", -1: "b", 0: "", 1: "#", 2: "##"}.get(
                            alter
                        )
                        name = (
                            f"{step}{accidental}{octave}"
                            if accidental is not None
                            else f"{step}{octave} ({alter} st)"
                        )
                        r["pitches"][str(pitch)] = r["pitches"].get(str(pitch), 0) + 1
                        if abs(alter) > 2:
                            add(
                                "ACCIDENTAL",
                                "WARNING",
                                "Alteración inusual",
                                observed=alter,
                                where=pos,
                            )
                        if CHECK_VOICE_RANGE and not MIN_MIDI <= pitch <= MAX_MIDI:
                            r["out_of_range_notes"].append(
                                dict(pos, midi=pitch, name=name)
                            )
                            r["pitch_below_range"] |= pitch < MIN_MIDI
                            r["pitch_above_range"] |= pitch > MAX_MIDI
                            add(
                                "VOCAL_RANGE",
                                RANGE_SEVERITY,
                                name,
                                (MIN_MIDI, MAX_MIDI),
                                pitch,
                                pos,
                            )
                    except (
                        ValueError,
                        KeyError,
                        TypeError,
                        ZeroDivisionError,
                        OverflowError,
                    ):
                        pitch_incomplete = True
                        mark_incomplete(r, RANGE_FIELDS, pos)
                        add(
                            "PITCH",
                            "UNVERIFIED",
                            "Altura escrita no interpretable",
                            where=pos,
                        )
                    if not grace and dur > 0:
                        melody[voice][(bi, start)].append((pitch, start + dur, pos))
                        sound.append((start, start + dur, voice))
                        sound_events.append((pi, bi, start, dur))
                    ends, signature, mixed = read_tie_marks(n)
                    if mixed:
                        mark_incomplete(r, ("invalid_ties",), pos)
                        issue(
                            r,
                            "TIE_LAYER_MISMATCH",
                            "UNVERIFIED",
                            "Los extremos de tie y tied difieren en esta nota",
                            pos,
                        )
                    if signature:
                        tie_marks.append(
                            (pi, bi, str(start), staff, voice, str(pitch), signature)
                        )
                    if pitch is None and any(typ in ("start", "continue") for typ, _, _ in ends):
                        mark_incomplete(r, ("invalid_ties",), pos)
                        issue(
                            r,
                            "TIE_UNVERIFIED",
                            "UNVERIFIED",
                            "No se puede identificar la altura del extremo de ligadura",
                            pos,
                        )
                    for typ, level, passes in ends:
                        midi = F(str(pitch)) if pitch is not None else None
                        tie_events.append(
                            TieEnd(
                                bi,
                                start,
                                dur,
                                midi,
                                typ,
                                level,
                                passes,
                                grace,
                                pos,
                                mixed,
                            )
                        )
                events.append(
                    (
                        pi,
                        bi,
                        start,
                        staff,
                        voice,
                        "rest" if rest else str(pitch),
                        str(dur),
                        grace,
                        grace_order[(voice, start)] if grace else 0,
                        chord,
                    )
                )
            for tones, v, position in tuplet_events:
                tuplets.note(tones, v, position)
            if not note_count:
                add(
                    "REST_ONLY" if rest_count else "EMPTY",
                    "INFO" if rest_count else "WARNING",
                    "Compás sin notas",
                )
            if note_count + rest_count > DENSE_MEASURE:
                add(
                    "DENSITY",
                    "WARNING",
                    "Alta densidad de eventos",
                    observed=note_count + rest_count,
                )
            # Una voz puede cambiar de pentagrama. La simultaneidad de voces es descriptiva.
            pattern = voice_texture(sound)
            texture.extend(pattern)
            if any(active_voices > 1 for active_voices, n_notes in pattern):
                add("VOICE_POLYPHONY", "INFO", "Voces con notas simultáneas")
            if numbered_meters:
                capacities = {numbered_meters.get(staff, capacity) for staff in staves}
                effective = capacities.pop() if len(capacities) == 1 else None
            else:
                effective = capacity
            if bi == 0:
                first_meter = tuple(sorted(last_meter.items(), key=lambda x: str(x[0])))
            bar_metric_known = (
                effective is not None and metric_known and not changed_meter
            )
            if CHECK_ANACRUSIS and bi == 1:
                second_capacities.add(effective if bar_metric_known else None)
            if CHECK_ANACRUSIS and bi == len(bars) - 1:
                final_capacities.add(effective if bar_metric_known else None)
            if not metric_known:
                time_reliable = False
                unreliable_bars.add((pi, bi))
            implicit = bar.get("implicit") == "yes"
            explicit = bi == 0 and (implicit or label == "0")
            if CHECK_RHYTHM and not bar_metric_known:
                mark_incomplete(r, METER_FIELDS, loc)
                add(
                    "METER_CHECK",
                    "UNVERIFIED",
                    "Duración métrica esperada indeterminada",
                )
            elif CHECK_RHYTHM:
                r["meter_measures_checked"] += 1
                covered, note_end = measure_coverage(lanes, effective)
                if note_end > effective + tol:
                    add(
                        "OVERFLOW",
                        "ERROR",
                        "Una nota o silencio rebasa el final del compás (negras)",
                        effective,
                        note_end,
                    )
                elif end > effective + tol:
                    add(
                        "CURSOR",
                        "WARNING",
                        "El cursor rebasa el compás mediante un forward",
                        effective,
                        end,
                    )
                if covered + tol < effective:
                    legitimate = (
                        bi == 0
                        or bi == len(bars) - 1
                        or implicit
                        or bar.get("non-controlling") == "yes"
                    ) and note_end + tol < effective
                    add(
                        "UNDERFILLED",
                        "INFO" if legitimate else "WARNING",
                        "Duración cubierta por notas y silencios inferior a la capacidad (negras)",
                        effective,
                        covered,
                    )
            if CHECK_RHYTHM and metric_known:
                for v, intervals in lanes.items():
                    limit = None
                    for a, b, c, staff in sorted(intervals, key=lambda i: (i[0], i[2])):
                        where = dict(loc, staff=staff, voice=v, onset=str(a))
                        if limit is not None and a > limit + tol:
                            add(
                                "GAP",
                                "WARNING",
                                "Hueco interior en la voz",
                                limit,
                                a,
                                where,
                            )
                        if limit is not None and a < limit - tol and not c:
                            add(
                                "OVERLAP",
                                "WARNING",
                                "Solapamiento en la misma voz",
                                limit,
                                a,
                                where,
                            )
                        limit = max(limit or F(0), b)
            if CHECK_ANACRUSIS and bi == 0:
                opening_lanes.update({(pi, v): intervals for v, intervals in lanes.items()})
                opening_sound.extend(sound)
                opening_bars.append(
                    (effective, end, bar_metric_known, bool(sound), explicit)
                )
                if not bar_metric_known or not sound:
                    mark_incomplete(r, PICKUP_FIELDS, loc)
                    if not bar_metric_known and not CHECK_RHYTHM:
                        add(
                            "PICKUP_CHECK",
                            "UNVERIFIED",
                            "Métrica inicial indeterminada",
                        )
                else:
                    if explicit or end > 0 and end + tol < effective:
                        pickup = end
                        pickup_meter = first_meter
                        r["has_anacrusis"] = True
                        r["pickup_durations"][str(pi)] = str(end)
                        add(
                            "PICKUP_EXPLICIT" if explicit else "PICKUP_INFERRED",
                            "INFO",
                            "Primer compás candidato a anacrusa",
                            effective,
                            end,
                        )
                    if explicit and end >= effective - tol:
                        r["malformed_anacrusis"] = True
                        add(
                            "PICKUP_FULL",
                            "WARNING",
                            "Primer compás marcado completo o excedido",
                            effective,
                            end,
                        )
            final_meter = tuple(sorted(last_meter.items(), key=lambda x: str(x[0])))
            if (
                CHECK_ANACRUSIS
                and bi
                and bi == len(bars) - 1
                and pickup
                and bar_metric_known
                and pickup_meter == final_meter
                and end < effective - tol
                and abs(end + pickup - effective) > tol
            ):
                add(
                    "PICKUP_COMPLEMENT",
                    "WARNING",
                    "Último compás abreviado no complementario",
                    effective,
                    end + pickup,
                )
            measures.append((pi, bi, str(end)))
            if len(bar_voices) > 1:
                r["_structure_measures"]["multiple_voices"].append(loc)
            if (
                declared_staves > 1
                or declared_here
                or any(staff != "1" for staff in bar_staves)
            ):
                r["_structure_measures"]["multiple_staves"].append(loc)
            bar_lengths[bi].append(end)
            part_bar_lengths[pi].append(end)
        for stream in melody.values():
            previous = None
            for (bar_index, onset), tones in sorted(stream.items()):
                if len(tones) != 1 or tones[0][0] is None:
                    previous = None
                    continue
                pitch, note_end, pos = tones[0]
                if previous is not None:
                    old_bar, old_end, old_pitch = previous
                    if (old_bar != bar_index or onset >= old_end) and abs(
                        pitch - old_pitch
                    ) >= LARGE_LEAP:
                        issue(
                            r,
                            "LEAP",
                            "WARNING",
                            "Salto amplio entre notas sucesivas de la voz",
                            pos,
                            observed=pitch - old_pitch,
                        )
                previous = (bar_index, note_end, pitch)
        if CHECK_TUPLETS:
            tuplets.finish()
        for tag in ("time", "key"):
            if tag not in part_attrs:
                issue(
                    r,
                    "NO_" + tag.upper(),
                    "WARNING",
                    "Falta indicación explícita en la parte: " + tag,
                    {"part": pi},
                )
        voice_textures.append((len(staves), len(voices), texture))
        r["total_voices"] += len(voices)
        r["total_staves"] += len(staves)
        r["total_part_measures"] += len(bars)
        r["multiple_voices"] |= len(voices) > 1
        r["multiple_staves"] |= len(staves) > 1
    for indicator, count in METER_COUNTS.items():
        # Cada parte/compás aporta como máximo una incidencia de cada tipo.
        r[count] = len(r[indicator]) if r["meter_measures_checked"] else None
    if not CHECK_RHYTHM:
        r["meter_measures_checked"] = None
    r["has_chords"] = bool(r["total_chords"])
    if r["rounded_duration_notes"]:
        issue(
            r,
            "DURATION_ROUNDING",
            "INFO",
            "Duraciones compatibles con redondeo a las divisiones del archivo",
            observed=r["rounded_duration_notes"],
        )
    for flag in ["multiple_parts", "multiple_staves", "multiple_voices", "has_chords"]:
        if r[flag]:
            issue(r, flag.upper(), "INFO", flag.replace("_", " "))
    r["no_time_signature"] = "time" not in seen_attrs
    if r["total_notes"] < SHORT_MELODY:
        issue(
            r,
            "SHORT" if r["total_notes"] else "NO_NOTES",
            "WARNING",
            "Melodía muy corta o sin notas",
        )
    if r["total_rests"] / max(1, r["total_notes"] + r["total_rests"]) > HIGH_REST_RATIO:
        issue(r, "REST_RATIO", "WARNING", "Alta proporción de eventos de silencio")
    for flag, enabled, keys in [
        (
            "RHYTHM",
            CHECK_RHYTHM,
            ["overflow_measures", "underfilled_measures", "rhythmic_inconsistencies"],
        ),
        (
            "RANGE",
            CHECK_VOICE_RANGE,
            ["out_of_range_notes", "pitch_below_range", "pitch_above_range"],
        ),
        ("PICKUP", CHECK_ANACRUSIS, PICKUP_FIELDS),
        ("TUPLET", CHECK_TUPLETS, ["invalid_tuplets", "tuplet_starts"]),
    ]:
        if not enabled:
            issue(r, flag + "_DISABLED", "UNVERIFIED", "Comprobación desactivada")
            mark_incomplete(r, keys)
            r.update(dict.fromkeys(keys))
    if not r["pitches"]:
        mark_incomplete(r, RANGE_FIELDS)
    if CHECK_ANACRUSIS and opening_bars:
        capacities = {m for m, end, known, sounding, explicit in opening_bars}
        if (
            aligned
            and len(capacities) == 1
            and all(bar[2] for bar in opening_bars)
            and any(bar[3] for bar in opening_bars)
        ):
            # La anacrusa global ocupa la duración de la primera columna de compases.
            # Una parte que entra tarde o termina antes no acorta esa columna.
            capacity = opening_bars[0][0]
            span = max(bar[1] for bar in opening_bars)
            marked = any(bar[4] for bar in opening_bars)
            r["has_anacrusis"] = marked or 0 < span and span + tol < capacity
            r["malformed_anacrusis"] = marked and span >= capacity - tol
            r["anacrusis_duration"] = str(span) if r["has_anacrusis"] else None
            for field in PICKUP_FIELDS:
                r["_limits"].pop(field, None)
            target = capacity
            bar_count = len(bar_labels[0])
            closing_span = max(bar_lengths[bar_count - 1]) if bar_count > 1 else None
            if len(second_capacities) == 1 and None not in second_capacities:
                following = next(iter(second_capacities))
                # Ciertos XML declaran un compás corto propio para la anacrusa.
                complementary = (
                    bar_count > 2
                    and final_capacities in ({following}, {closing_span})
                    and 0 < closing_span < following
                    and abs(span + closing_span - following) <= tol
                )
                if (
                    following > capacity + tol
                    and span <= capacity + tol
                    and (marked or complementary)
                ):
                    target = following
            if (
                closing_span is None or not 0 < closing_span < target - tol
                or final_capacities not in ({target}, {closing_span})
            ):
                closing_span = None
            missing = missing_pickup_rests(
                opening_lanes, opening_sound, target, span, marked, closing_span, tol
            )
            if missing:
                r["pickup_no_measures"] = True
                expected, written = missing
                issue(
                    r,
                    "PICKUP_NO_MEASURES",
                    "WARNING",
                    "Faltan silencios escritos a la izquierda de la anacrusa (negras)",
                    dict(part=1 if len(parts) == 1 else None,
                         measure=bar_labels[0][0], measure_index=1),
                    expected=expected,
                    observed=written,
                )
            if r["malformed_anacrusis"] and not any(
                i["code"] == "PICKUP_FULL" for i in r["issues"]
            ):
                issue(
                    r,
                    "PICKUP_FULL",
                    "WARNING",
                    "La columna inicial marcada alcanza o supera el compás",
                    dict(measure=bar_labels[0][0], measure_index=1),
                    expected=capacity,
                    observed=span,
                )
        else:
            r.update(dict.fromkeys(PICKUP_FIELDS))
            mark_incomplete(r, PICKUP_FIELDS)
            if len(parts) > 1 and len(capacities) > 1:
                issue(
                    r,
                    "PICKUP_PARTS",
                    "UNVERIFIED",
                    "Métricas iniciales incompatibles entre partes",
                )
    elif CHECK_ANACRUSIS:
        mark_incomplete(r, ("pickup_no_measures",))
    if r["pitches"]:
        pitches = list(map(float, r["pitches"]))
        r.update(
            min_midi_pitch=min(pitches),
            max_midi_pitch=max(pitches),
            melodic_range=(
                (max(pitches) - min(pitches)) if not pitch_incomplete else None
            ),
        )
        if CHECK_VOICE_RANGE:
            r["out_of_range_pct"] = (
                100 * len(r["out_of_range_notes"]) / sum(r["pitches"].values())
            )
    r["total_measures"] = (
        len(bar_labels[0]) if aligned and bar_labels else (0 if not parts else None)
    )
    if not aligned:
        issue(
            r,
            "PART_ALIGNMENT",
            "UNVERIFIED",
            "Las partes tienen series de compases diferentes",
        )
    # Usar por compás el mayor final codificado. Una parte corta no adelanta la siguiente.
    starts = list(
        accumulate((max(bar_lengths[i]) for i in range(len(bar_lengths))), initial=F(0))
    )
    check_ties(
        r,
        tie_events,
        parts,
        bar_lengths,
        part_bar_lengths,
        aligned,
        unreliable_bars,
        tol,
        events,
    )
    if aligned and time_reliable:
        deltas = Counter()
        for _, bi, start, dur in sound_events:
            deltas[starts[bi] + start] += 1
            deltas[starts[bi] + start + dur] -= 1
        active = 0
        for t in sorted(deltas):
            active += deltas[t]
            r["max_simultaneous_notes"] = max(active, r["max_simultaneous_notes"])
        r["duration"] = str(starts[-1])
        if len(parts) > 1:
            all_parts = [
                (starts[bi] + start, starts[bi] + start + dur, pi)
                for pi, bi, start, dur in sound_events
            ]
            voice_textures.append(voice_texture(all_parts))
    else:
        r["max_simultaneous_notes"] = None
        if not time_reliable:
            issue(
                r,
                "TIMELINE",
                "UNVERIFIED",
                "Duración o posición de uno o más eventos indeterminada",
            )

    # Orden canónico de los miembros del acorde; conservar la sucesión de adornos.
    def event_key(e):
        p, m, t, staff, v, h, d, g, order, c = e
        return (p, m, t, not g, order, staff, v, h == "rest", number(h) or F(0), d)

    ordered = [
        (p, m, str(t), staff, v, h, d, g, order, c)
        for p, m, t, staff, v, h, d, g, order, c in sorted(events, key=event_key)
    ]
    r["_sequence"] = [(e[5], e[6], e[7]) for e in ordered if e[5] != "rest"]
    r["fingerprints"] = {
        k: fingerprint(data) if data is not None else None
        for k, data in dict(
            pitches=[n[0] for n in r["_sequence"]] if not pitch_incomplete else None,
            durations=[e[6] for e in ordered] if time_reliable else None,
            measures=measures if time_reliable else None,
            meters=meters,
            polyphony=voice_textures if time_reliable and aligned else None,
            ties=sorted(tie_marks) if not pitch_incomplete and time_reliable else None,
            events=ordered if not pitch_incomplete and time_reliable else None,
        ).items()
    }
    if r["pitches"] and not pitch_incomplete and time_reliable:
        base = next(F(e[5]) for e in ordered if e[5] != "rest")
        normalized = [
            (e[:5], str(F(e[5]) - base) if e[5] != "rest" else "rest", e[6:])
            for e in ordered
        ]
        r["musical_hash"] = fingerprint(normalized)
    # Si no hubo ningún hallazgo, un control incompleto no equivale a ausencia verificada.
    for field in r["_limits"]:
        if field in FLAGS + LISTS and not r[field]:
            r[field] = None
    r["incomplete_indicators"] = sorted(r["_limits"])
    r["analyzed"] = True


def analyze(path: Path, corpus: Path) -> dict:
    r = template(path.relative_to(corpus).as_posix())
    stage = "READ"
    try:
        raw = path.read_bytes()
        r["sha256"] = digest(raw)
        if path.suffix.lower() == ".mxl":
            stage = "MXL"
            with zipfile.ZipFile(BytesIO(raw)) as z:
                container = xml(z.read("META-INF/container.xml"))
                members = container.xpath('//*[local-name()="rootfile"]')
                if not members:
                    raise ValueError("Falta rootfile en el contenedor")
                score_member = next(
                    (
                        m
                        for m in members
                        if m.get("media-type")
                        == "application/vnd.recordare.musicxml+xml"
                    ),
                    members[0],
                )
                raw = z.read(score_member.get("full-path"))
        stage = "XML"
        root = xml(raw)
        r["xml_error"] = False
        for el in root.iter():
            if isinstance(el.tag, str):
                el.tag = ET.QName(el).localname
        stage = "STRUCTURE"
        if root.tag not in ("score-partwise", "score-timewise"):
            raise ValueError(f"Raíz inesperada: {root.tag}")
        r["parser_input"] = root.tag
        if root.tag == "score-timewise":
            # Reorganizar por parte conservando los atributos y el orden de los compases.
            partwise = ET.Element("score-partwise")
            plist = root.find("part-list")
            if plist is not None:
                partwise.append(plist)
            by_id = {}
            for bar in root.findall("measure"):
                for segment in bar.findall("part"):
                    ident = segment.get("id", "")
                    if ident not in by_id:
                        by_id[ident] = ET.SubElement(partwise, "part", id=ident)
                    out = ET.SubElement(by_id[ident], "measure", **bar.attrib)
                    out.extend(list(segment))
            root = partwise
            r["parser_input"] = "score-timewise convertido a partwise"
        ET.cleanup_namespaces(root)
        if converter is None:
            issue(r, "PARSER_UNAVAILABLE", "UNVERIFIED", "music21 no instalado")
        else:
            try:
                with warnings.catch_warnings(record=True) as parser_warnings:
                    parsed = converter.parseData(
                        ET.tostring(root, encoding="unicode"), format="musicxml"
                    )
                    if root.find(".//note") is not None and not any(
                        parsed.recurse().notesAndRests
                    ):
                        raise ValueError(
                            "music21 devolvió una partitura vacía para un XML con notas"
                        )
                r["parser_warning_count"] = len(parser_warnings)
                for warning in parser_warnings:
                    logging.getLogger(__name__).warning(
                        "%s: music21: %s", r["file"], warning.message
                    )
                r["parser_error"] = False
            except Exception as exc:
                r["parser_error"] = True
                logging.info("%s: music21: %s", r["file"], exc)
                issue(r, "PARSER", "ERROR", str(exc))
        stage = "ANALYSIS"
        analyze_music(root, r)
    except Exception as exc:
        if stage == "XML":
            r["xml_error"] = True
        logging.exception("%s (%s)", r["file"], stage)
        if stage == "ANALYSIS":
            old = r
            r = template(old["file"])
            for key in (
                "issues",
                "sha256",
                "parser_error",
                "parser_input",
                "xml_error",
            ):
                r[key] = old[key]
        issue(
            r,
            stage,
            "UNVERIFIED" if stage in ("READ", "ANALYSIS") else "ERROR",
            str(exc),
            {"line": getattr(exc, "lineno", None)},
        )
        issue(r, "MUSIC_UNAVAILABLE", "UNVERIFIED", "Auditoría musical incompleta")
    return r


def percentage(n, d):
    return 100 * n / d if d else None


def distribution(seq):
    if not seq:
        return {}
    a = np.asarray(seq, dtype=float)
    return dict(
        n=len(seq),
        mean=float(a.mean()),
        sd_population=float(a.std()),
        **{
            k: float(np.percentile(a, p))
            for k, p in zip(
                ("min", "p05", "p25", "median", "p75", "p95", "max"),
                (0, 5, 25, 50, 75, 95, 100),
            )
        },
    )


def finalize_score(r: dict) -> None:
    """La cobertura se refiere a los controles habilitados con la configuración registrada."""
    r["warnings"] = [i for i in r["issues"] if i["severity"] == "WARNING"]
    r["errors"] = [i for i in r["issues"] if i["severity"] == "ERROR"]
    partial = not r["analyzed"] or any(
        i["severity"] == "UNVERIFIED" and not i["code"].endswith("_DISABLED")
        for i in r["issues"]
    )
    r["status"] = (
        "con errores" if r["errors"] else "parcial" if partial else "sin errores"
    )
    flags = [file_prevalence(r, k) for k in QUALITY_INDICATORS]
    known = sum(v is not None for v in flags)
    r["quality_indicators_assessed"] = known
    r["quality_score"] = (
        (100 * (len(flags) - sum(flags)) / len(flags)) if known == len(flags) else None
    )
    r["quality_basis"] = f"{known}/{len(flags)} indicadores evaluables"


def prevalence_table(rows, keys) -> dict:
    result = {}
    for key in keys:
        flags = [file_prevalence(r, key) for r in rows]
        affected = sum(x is True for x in flags)
        assessed = sum(x is not None for x in flags)
        result[key] = dict(
            files=affected,
            assessed=assessed,
            unassessed=len(rows) - assessed,
            pct=percentage(affected, assessed),
        )
    return result


def corpus_quality(rows, indicators=None) -> dict:
    """Aplica la misma media de prevalencias a ambos corpus, incluso con denominadores distintos."""
    if indicators is None:
        indicators = prevalence_table(rows, QUALITY_INDICATORS)
    components = {k: indicators[k] for k in QUALITY_INDICATORS}
    missing = [k for k, v in components.items() if v["pct"] is None]
    n = len(rows)
    k = len(components)
    opportunities = k * n
    affected = sum(v["files"] for v in components.values())
    known = sum(v["assessed"] for v in components.values())
    score = None if missing else 100.0 - fsum(v["pct"] for v in components.values()) / k
    complete = sum(r["quality_indicators_assessed"] == k for r in rows)
    return dict(
        score=score,
        method=QUALITY_METHOD,
        scored_files=complete,
        unscored_files=n - complete,
        components=components,
        missing_indicators=missing,
        total_files=n,
        fully_assessed_files=complete,
        fully_assessed_file_pct=percentage(complete, n),
        assessed_observations=known,
        total_observations=opportunities,
        coverage_pct=percentage(known, opportunities),
        full_corpus_bounds=(
            [
                100 * (known - affected) / opportunities,
                100 * (opportunities - affected) / opportunities,
            ]
            if opportunities
            else None
        ),
    )


def summarize(rows):
    counts, affected, severity, pitches, signatures = (Counter() for _ in range(5))
    by_level = {
        level: Counter() for level in ("ERROR", "WARNING", "INFO", "UNVERIFIED")
    }
    rhythmic = Counter()
    for r in rows:
        codes = [i["code"] for i in r["issues"]]
        counts.update(codes)
        affected.update(set(codes))
        for i in r["issues"]:
            by_level[i["severity"]][i["code"]] += 1
            severity[i["severity"]] += 1
        for i in r["rhythmic_inconsistencies"] or ():
            rhythmic[i["code"]] += 1
        pitches.update(r["pitches"])
        signatures.update(r["signatures"])
    n = len(rows)
    done = [r for r in rows if r["analyzed"]]
    clean = sum(r["status"] == "sin errores" for r in rows)
    indicators = prevalence_table(rows, FLAGS + LISTS)
    totals = {}
    assessed = {}
    for k in COUNTS:
        if k == "max_simultaneous_notes":
            continue
        vals = [r[k] for r in done if r[k] is not None]
        assessed[k] = len(vals)
        totals[k] = sum(vals) if vals or not n else None
    return dict(
        total_files=n,
        analyzed=len(done),
        interpretable=sum(r["parser_error"] is False for r in rows),
        xml_errors=sum(r["xml_error"] is True for r in rows),
        mxl_errors=sum(any(i["code"] == "MXL" for i in r["errors"]) for r in rows),
        parser_errors=sum(r["parser_error"] is True for r in rows),
        files_with_errors=sum(bool(r["errors"]) for r in rows),
        musical_errors=sum(
            any(i["code"] not in STRUCTURE_ERRORS | {"PARSER"} for i in r["errors"])
            for r in rows
        ),
        files_with_warnings=sum(bool(r["warnings"]) for r in rows),
        files_without_errors=clean,
        pct_without_errors_all_files=percentage(clean, n),
        pct_with_errors_all_files=percentage(sum(bool(r["errors"]) for r in rows), n),
        status=dict(Counter(r["status"] for r in rows)),
        indicators=indicators,
        global_quality=corpus_quality(rows, indicators),
        issue_counts=dict(counts),
        affected_files=dict(affected),
        issue_counts_by_severity={k: dict(v) for k, v in by_level.items()},
        rhythmic_issue_counts=dict(rhythmic),
        pct_affected_all_files={k: percentage(v, n) for k, v in affected.items()},
        severities=dict(severity),
        total=totals,
        total_assessed_files=assessed,
        duplicate_excess=(
            {
                k: sum(v - 1 for v in Counter(r[k] for r in rows if r[k]).values())
                for k in ("sha256", "musical_hash")
            }
            if DETECT_DUPLICATES
            else None
        ),
        distributions={
            k: distribution([r[k] for r in done if r[k] is not None])
            for k in (
                "total_notes",
                "total_measures",
                "total_part_measures",
                "melodic_range",
                "max_simultaneous_notes",
            )
        },
        pitches=dict(pitches),
        signatures=dict(signatures),
    )


def write_json(path, data):
    if GENERATE_JSON:
        with path.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, allow_nan=False, indent=1)


def csv(path, rows, columns):
    if GENERATE_CSV:
        pd.DataFrame(rows, columns=columns).to_csv(
            path, index=False, encoding="utf-8-sig"
        )


def human_number(value: float) -> str:
    if value == int(value):
        return f"{int(value):,}".replace(",", " ")
    return f"{value:.4g}".replace(".", ",")


def quality_label(q: dict) -> str:
    score = "s/d" if q["score"] is None else f'{q["score"]:.2f} %'
    cov = q["coverage_pct"]
    coverage = "s/d" if cov is None else f"{cov:.1f} %"
    return f"{score} (cobertura de los 18 indicadores: {coverage})"


def save_plot(fig, folder: Path, name: str):
    folder.mkdir(parents=True, exist_ok=True)
    try:
        for ext in ("png", "pdf"):
            fig.savefig(folder / f"{name}.{ext}", dpi=160, bbox_inches="tight")
    finally:
        plt.close(fig)


def log_chart(
    folder, name, title, series, unit, *, keys=None, fixed_max=None, caption=None
):
    """Log10 auténtico en el eje positivo; los ceros tienen su propia columna discreta."""
    if keys is None:
        keys = sorted(set().union(*(values.keys() for values in series.values())))
        if keys and all(number(k) is not None for k in keys):
            keys.sort(key=number)
    values = [x for d in series.values() for x in d.values() if x is not None]
    if any(x < 0 for x in values):
        raise ValueError(f"Valores negativos en {name}: se requiere escala con signo")
    pos = [x for x in values if x > 0]
    lo = min([1, *pos]) * 0.72
    upper = fixed_max if fixed_max is not None else max([1, *pos])
    hi = max(lo * 2, upper * 1.7)
    height = max(3.4, 1.8 + len(keys) * (0.55 if len(series) > 1 else 0.36))
    fig, (zero, ax) = plt.subplots(
        1,
        2,
        sharey=True,
        figsize=(10, height),
        gridspec_kw={"width_ratios": (0.48, 9.5), "wspace": 0.03},
        layout="constrained",
    )
    ax.set_xscale("log", base=10)
    ax.set_xlim(lo, hi)
    ticks = [10.0**n for n in range(ceil(log10(lo)), floor(log10(hi)) + 1)]
    if len(ticks) < 3:
        ticks = sorted(
            {
                m * 10.0**n
                for n in range(floor(log10(lo)), ceil(log10(hi)) + 1)
                for m in (1, 2, 5)
                if lo <= m * 10.0**n <= hi
            }
        )
    ax.set_xticks(ticks)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: human_number(x)))
    ax.xaxis.set_minor_locator(LogLocator(base=10, subs=(2, 5)))
    ax.tick_params(axis="x", which="minor", labelbottom=False)
    ax.grid(axis="x", which="major", alpha=0.24)
    ax.set_axisbelow(True)
    zero.set(
        xlim=(-1, 1),
        xticks=[0],
        xticklabels=["0"],
        yticks=np.arange(len(keys)),
        yticklabels=keys,
    )
    zero.set_facecolor("#f2f4f5")
    zero.tick_params(axis="y", length=0, labelsize=8)
    ax.tick_params(axis="y", left=False, labelleft=False)
    for a in (ax, zero):
        a.spines[["top", "right", "left"]].set_visible(False)
    colors = {
        "Antes": "#21618b",
        "Después": "#b34c19",
        "Errores": "#21618b",
        "Advertencias": "#b34c19",
    }
    for j, (label, counts) in enumerate(series.items()):
        color = colors.get(label, "#27685f")
        offset = (j - (len(series) - 1) / 2) * 0.72 / len(series)
        ax.plot(
            [],
            [],
            color=color,
            linewidth=PLOT_LINEWIDTH,
            solid_capstyle="butt",
            label=label,
        )
        for i, k in enumerate(keys):
            x = counts.get(k, 0)
            y = i + offset
            if x is None:
                ax.text(
                    0.012,
                    y,
                    "s/d",
                    va="center",
                    transform=ax.get_yaxis_transform(),
                    color="#555",
                    fontsize=8,
                )
            elif x == 0:
                zero.plot(0, y, "o", mfc="white", mec=color, ms=7, mew=2.0)
            else:
                ax.hlines(
                    y, lo, x, color=color, linewidth=PLOT_LINEWIDTH, capstyle="butt"
                )
                ax.annotate(
                    human_number(x),
                    (x, y),
                    xytext=(6, 0),
                    textcoords="offset points",
                    va="center",
                    color=color,
                    fontsize=8,
                )
    if not keys:
        ax.text(
            0.5,
            0.52,
            "Sin observaciones",
            ha="center",
            transform=ax.transAxes,
            color="#555",
        )
    ax.set_ylim(len(keys) - 0.35 if keys else 0.6, -0.65)
    ax.set_xlabel(unit + " · escala log₁₀" + ("\n" + caption if caption else ""))
    fig.suptitle(title)
    if len(series) > 1:
        ax.legend(
            loc="upper center",
            bbox_to_anchor=(0.5, 1.07),
            ncol=len(series),
            frameon=False,
        )
    save_plot(fig, folder, name)


def signed_chart(folder, name, title, values):
    """Los porcentajes con signo conservan su cero y su dirección (symlog, ±1 % lineal)."""
    keys = sorted(values)
    fig, ax = plt.subplots(
        figsize=(10, max(3.4, 1.9 + len(keys) * 0.29)), layout="constrained"
    )
    ax.set_xscale("symlog", base=10, linthresh=1)
    finite = [x for x in values.values() if x is not None]
    lo, hi = min([-1, *finite]), max([1, *finite])
    ax.set_xlim(lo * 1.7, hi * 1.7)
    ax.axvline(0, color="#555", lw=0.8)
    ax.grid(axis="x", alpha=0.2)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: human_number(x)))
    for i, k in enumerate(keys):
        x = values[k]
        if x is None:
            ax.annotate(
                "s/d",
                (0, i),
                xytext=(4, 0),
                textcoords="offset points",
                va="center",
                fontsize=8,
                color="#666",
            )
            continue
        color = "#27685f" if x > 0 else "#b34c19" if x < 0 else "#666"
        if x:
            ax.hlines(i, 0, x, color=color, linewidth=PLOT_LINEWIDTH, capstyle="butt")
        else:
            ax.plot(0, i, "o", mfc="white", mec=color, ms=7, mew=2)
        ax.annotate(
            human_number(x),
            (x, i),
            xytext=(4 if x >= 0 else -4, 0),
            textcoords="offset points",
            ha="right" if x < 0 else "left",
            va="center",
            fontsize=8,
            color=color,
        )
    ax.set(
        yticks=range(len(keys)),
        yticklabels=keys,
        title=title,
        xlabel="Reducción relativa (%) · escala logarítmica simétrica, lineal entre −1 y +1 %\ns/d = base cero o cobertura insuficiente",
    )
    ax.set_ylim(len(keys) - 0.5, -0.5)
    save_plot(fig, folder, name)


def frequency_bins(series: dict) -> tuple[dict, list]:
    """Una observación por archivo. Clases comunes; cero se mantiene como valor propio."""
    values = [float(x) for seq in series.values() for x in seq]
    distinct = sorted(set(values))
    if len(distinct) <= 14:
        keys = [human_number(v) for v in distinct]
        if len(set(keys)) != len(keys):
            keys = list(map(repr, distinct))
        result = {
            label: {k: counts.get(v, 0) for v, k in zip(distinct, keys)}
            for label, counts in (
                (label, Counter(seq)) for label, seq in series.items()
            )
        }
        return result, keys
    pos = [v for v in values if v > 0]
    bins = min(18, ceil(log10(len(pos)) / log10(2)) + 1)
    integral = all(x.is_integer() for x in pos)
    edges = np.geomspace(min(pos), max(pos), bins + 1)
    if integral:
        edges = np.unique(np.rint(edges).astype(float))
    edges[0], edges[-1] = min(pos), max(pos)
    keys = ["0"] if 0 in values else []
    for i, (a, b) in enumerate(zip(edges[:-1], edges[1:])):
        if integral:
            end = b if i == len(edges) - 2 else b - 1
            keys.append(
                human_number(a)
                if a == end
                else f"{human_number(a)} – {human_number(end)}"
            )
        else:
            keys.append(f"[{a:.6g}, {b:.6g}{']' if i==len(edges)-2 else ')'}")
    data = {}
    for label, seq in series.items():
        h = np.histogram([v for v in seq if v > 0], bins=edges)[0].tolist()
        counts = ([sum(v == 0 for v in seq)] if 0 in values else []) + h
        data[label] = dict(zip(keys, counts))
    return data, keys


def quality_chart(folder, qualities, *, comparison=False):
    keys = list(qualities)
    series = {"Índice": {label: q["score"] for label, q in qualities.items()}}
    coverage = [
        (
            f'{label} {human_number(q["coverage_pct"])} %'
            if q["coverage_pct"] is not None
            else f"{label} s/d"
        )
        for label, q in qualities.items()
    ]
    foot = "Cobertura de obra × indicador: " + ", ".join(coverage) + "."
    if comparison:
        before, after = qualities["Antes"]["score"], qualities["Después"]["score"]
        if before is not None and after is not None:
            foot += f"   Cambio: {after-before:+.2f} puntos."
    if any(q["missing_indicators"] for q in qualities.values()):
        foot += "\ns/d = al menos un indicador sin obras evaluables."
    if comparison:
        log_chart(
            folder,
            "global_quality_before_after",
            "Calidad global del corpus",
            series,
            "Calidad (%)",
            keys=keys,
            fixed_max=100,
            caption=foot,
        )
    else:
        fig, ax = plt.subplots(figsize=(8, 2.8), layout="constrained")
        for i, (k, v) in enumerate(series["Índice"].items()):
            if v is None:
                ax.text(2, i, "Sin cobertura de los 18 indicadores", va="center")
            else:
                ax.barh(i, v, color="#27685f", height=0.32)
                ax.plot(v, i, "o", color="#204d48", ms=4, clip_on=False)
                ax.annotate(
                    f"{v:.2f}",
                    (v, i),
                    xytext=(-5 if v > 85 else 5, 8),
                    textcoords="offset points",
                    ha="right" if v > 85 else "left",
                    fontweight="bold",
                )
        ax.set(
            xlim=(0, 100),
            ylim=(-0.65, 0.65),
            yticks=range(len(keys)),
            yticklabels=keys,
            title="Calidad global del corpus",
            xlabel="Calidad (%)\n" + foot,
        )
        ax.grid(axis="x", alpha=0.2)
        save_plot(fig, folder, "global_quality")


def chart(folder, name, title, series, xlabel, kind="bar"):
    """Dibuja recuentos o distribuciones con ejes y unidades compartidos."""
    folder.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(9, 5))
    if kind == "hist":
        all_values = [x for v in series.values() for x in v]
        bins = np.histogram_bin_edges(all_values or [0], bins="sturges")
        for label, values in series.items():
            if values:
                ax.hist(values, bins=bins, alpha=0.55, label=label)
        ax.set(xlabel=xlabel, ylabel="Archivos")
    else:
        keys = sorted({k for v in series.values() for k in v})
        if keys and all(number(k) is not None for k in keys):
            keys.sort(key=number)
        fig.set_size_inches(9, max(4, 1.6 + 0.28 * len(keys)))
        y = np.arange(len(keys))
        for j, (label, v) in enumerate(series.items()):
            h = 0.8 / len(series)
            ax.barh(
                y + (j - (len(series) - 1) / 2) * h,
                [v.get(k, 0) for k in keys],
                height=h,
                label=label,
            )
        ax.set_yticks(y, keys, fontsize=8)
        ax.set_xlabel(xlabel)
    if len(series) > 1 and ax.get_legend_handles_labels()[0]:
        ax.legend()
    ax.set_title(title)
    fig.tight_layout()
    save_plot(fig, folder, name)


def plots(out, rows, s):
    def bar(name, title, values, unit):
        chart(out, name, title, {"Corpus": values}, unit)

    indicators = {
        k: v["pct"] for k, v in s["indicators"].items() if v["pct"] is not None
    }
    errors = Counter(code for r in rows for code in {i["code"] for i in r["errors"]})
    log_chart(
        out,
        "errors_by_type",
        "Archivos con errores por tipo",
        {"Corpus": errors},
        "Archivos",
    )
    bar(
        "issues_by_type",
        "Archivos afectados por incidencia",
        s["affected_files"],
        "Archivos",
    )
    bar("indicator_percent", "Prevalencia entre archivos evaluables", indicators, "%")
    bar(
        "musical_features",
        "Características musicales",
        {
            k: indicators[k]
            for k in ("has_anacrusis", "has_chords", "multiple_voices")
            if k in indicators
        },
        "%",
    )
    bar("pitch_distribution", "Alturas escritas (MIDI)", s["pitches"], "Notas")
    bar(
        "time_signatures",
        "Indicaciones de compás explícitas",
        s["signatures"],
        "Declaraciones",
    )
    bar("severity", "Gravedad de las incidencias", s["severities"], "Incidencias")
    bar(
        "rhythmic_issues",
        "Incidencias rítmicas",
        s["rhythmic_issue_counts"],
        "Incidencias",
    )
    for k, name, unit in [
        ("errors", "errors_per_file", "Errores"),
        ("warnings", "warnings_per_file", "Advertencias"),
        ("total_notes", "notes_distribution", "Notas"),
        ("total_measures", "measures_distribution", "Compases"),
        ("melodic_range", "melodic_ranges", "Ámbito en semitonos"),
    ]:
        vals = [
            len(r[k]) if isinstance(r[k], list) else r[k]
            for r in rows
            if r[k] is not None
        ]
        chart(out, name, unit + " por archivo", {"Corpus": vals}, unit, "hist")
    label = {"before": "Antes", "after": "Después"}.get(out.parent.name, "Corpus")
    quality_chart(out, {label: s["global_quality"]})


def audit(root: Path, out: Path, config: dict):
    paths = sorted(
        p
        for p in (root.rglob("*") if RECURSIVE else root.iterdir())
        if p.is_file() and p.suffix.lower() in (".xml", ".musicxml", ".mxl")
    )
    print(f"{root} — {len(paths)} archivos")
    rows = [analyze(p, root) for p in tqdm(paths, unit="partitura")]
    if DETECT_DUPLICATES:
        for k in ("sha256", "musical_hash"):
            groups = defaultdict(list)
            for r in rows:
                if r[k]:
                    groups[r[k]].append(r)
            for group in groups.values():
                if len(group) > 1:
                    for r in group:
                        issue(
                            r,
                            "DUPLICATE_" + k.upper(),
                            "INFO",
                            "Grupo de duplicados candidatos",
                            observed=r[k],
                        )
    for r in rows:
        finalize_score(r)
    s = summarize(rows)
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "corpus_statistics.json", s)
    write_json(
        out / "corpus_report.json",
        dict(
            metadata=dict(
                corpus=str(root),
                total_files=len(rows),
                utc=datetime.now(timezone.utc).isoformat(),
                units=dict(
                    total_measures="Compases de la partitura alineados por ordinal y número impreso",
                    total_part_measures="Suma de compases de todas las partes",
                    duration="Negras cronológicas escritas; sin desplegar repeticiones",
                    multiple_voices="Alguna parte contiene más de un identificador de voz",
                    multiple_staves="Alguna parte contiene más de un pentagrama",
                    total_notes="Notas individuales, incluidos miembros de acordes, adornos y segmentos ligados",
                    files_without_errors="Archivos sin ERROR con evaluación de controles activos completa; pueden tener WARNING",
                    prevalence="Archivos con presencia confirmada / archivos con presencia o ausencia determinable",
                    no_clef="Ninguna parte de la partitura con notas declara clef en el XML. Una falta local se describe por parte.",
                    quality_score="En una obra, porcentaje de los 18 indicadores ausentes si todos son evaluables.",
                    global_quality=QUALITY_METHOD,
                    rhythmic_delta="Diferencia de incidencias ERROR o WARNING; sólo si la cobertura rítmica es completa en ambos archivos",
                    musical_hash="Secuencia de alturas relativas a la primera nota, duraciones, posiciones y voces; duplica candidatos incluso con transposición",
                    range_validation="MIDI escrito, límites inclusivos; se excluyen las alturas no interpretables del denominador",
                    incomplete_indicators="Con hallazgos parciales sólo se conoce un mínimo. Un valor nulo indica ausencia de evaluación concluyente",
                    pitches="Notas con altura escrita MIDI interpretable; incluye adornos",
                    out_of_range_pct="Porcentaje de notas con altura interpretable fuera del ámbito configurado",
                    tuplet_starts="Grupos con inicio gráfico explícito",
                    signatures="Número de declaraciones explícitas por indicación de compás",
                    invalid_ties="Ligadura saliente hacia otra altura, un silencio o el final de la voz. Un cierre aislado no cuenta. Si coincide la altura, la separación temporal sólo se informa en TIE_TIMING.",
                    invalid_tuplets="Contradicciones de duración, extensión o delimitación. Las barras de unión y el corchete gráfico son opcionales. Una unidad declarada distinta de la que completan las figuras de un grupo mixto se detalla en TUPLET_UNIT_MISMATCH (INFO).",
                    pickup_no_measures="Obras con una anacrusa inicial que aún necesita silencios escritos a la izquierda para completar el compás. Las duraciones esperada y observada se expresan en negras.",
                    underfilled_measures="Parte y compás con tiempo sin cubrir dentro de la barra. Incluye anacrusas y finales abreviados informativos.",
                    overflow_measures="Parte y compás en que alguna nota o silencio termina después de la barra.",
                    meter_measures_checked="Compases por parte con indicación métrica y cronología evaluables.",
                    underfilled_measure_count="Número de compases por parte con defecto entre los evaluados. Nulo si no se pudo evaluar ninguno.",
                    overflow_measure_count="Número de compases por parte con exceso entre los evaluados. Nulo si no se pudo evaluar ninguno.",
                    rhythmic_inconsistencies="Incidencias rítmicas con gravedad ERROR o WARNING",
                ),
                configuration=config,
            ),
            statistics=s,
            files=[{k: v for k, v in r.items() if not k.startswith("_")} for r in rows],
        ),
    )
    base = template("")
    cols = [
        k
        for k in base
        if not k.startswith("_")
        and k
        not in (
            "issues",
            "pitches",
            "signatures",
            "fingerprints",
            "pickup_durations",
            "clef_declarations",
        )
    ]
    cols += ["status"]
    compact = [
        {
            k: (
                ", ".join(r[k])
                if k == "incomplete_indicators"
                else len(r[k]) if isinstance(r[k], list) else r[k]
            )
            for k in cols
        }
        for r in rows
    ]
    csv(out / "corpus_summary.csv", compact, cols)
    csv(out / "corpus_issues.csv", (i for r in rows for i in r["issues"]), FIELDS)
    if GENERATE_PLOTS:
        plots(out / "plots", rows, s)
    print(
        "Estado:",
        s["status"],
        " XML:",
        s["xml_errors"],
        " Parser:",
        s["parser_errors"],
        " Con advertencias:",
        s["files_with_warnings"],
        " Calidad global:",
        quality_label(s["global_quality"]),
        " Compases incompletos / con exceso / evaluados:",
        " / ".join(
            str(s["total"][k]) if s["total"][k] is not None else "s/d"
            for k in (
                "underfilled_measure_count",
                "overflow_measure_count",
                "meter_measures_checked",
            )
        ),
        " Informes:",
        out,
    )
    return {r["file"]: r for r in rows}, s


def observable(r, identity):
    code, part, bar, *_ = identity
    if code == "PARSER":
        return r["parser_error"] is not None
    if code == "XML":
        return r["xml_error"] is not None
    if code == "MXL":
        return r["sha256"] is not None
    if code == "STRUCTURE":
        return r["xml_error"] is False
    if not r["analyzed"]:
        return False
    field = INDICATOR_BY_CODE.get(code)
    for p, m in r["_limits"].get(field, ()):
        if (p is None or part is None or p == part) and (
            m is None or bar is None or m == bar
        ):
            return False
    return True


def compare_issues(x, y, level):
    # Dos marcas del mismo tipo en un acorde se emparejan con su multiplicidad.
    # No usar línea XML ni el texto impreso del número de compás como identidad.
    def inventory(r):
        return Counter(
            tuple(
                i[k]
                for k in ("code", "part", "measure_index", "voice", "staff", "onset")
            )
            for i in r["issues"]
            if i["severity"] == level
        )

    old, new = inventory(x), inventory(y)
    changes = {"persistent": sum((old & new).values())}
    for label, other, unmatched in (
        ("corrected", y, old - new),
        ("introduced", x, new - old),
    ):
        count = sum(n for key, n in unmatched.items() if observable(other, key))
        changes[label] = count
        changes[label + "_unverified"] = sum(unmatched.values()) - count
    return {level + "_" + k: v for k, v in changes.items()}


def musical_difference(x, y):
    row = {}
    for k, left in x["fingerprints"].items():
        right = y["fingerprints"][k]
        row[k + "_changed"] = (
            left != right if left is not None and right is not None else None
        )
    for k in ("total_notes", "total_measures", "melodic_range", "malformed_anacrusis"):
        if x[k] is not None and y[k] is not None:
            row[k + "_delta"] = y[k] - x[k]
    if x["duration"] is not None and y["duration"] is not None:
        row["duration_delta"] = str(F(y["duration"]) - F(x["duration"]))
    if all(
        r["rhythmic_inconsistencies"] is not None
        and "rhythmic_inconsistencies" not in r["_limits"]
        for r in (x, y)
    ):
        row["rhythmic_delta"] = len(y["rhythmic_inconsistencies"]) - len(
            x["rhythmic_inconsistencies"]
        )
    if (
        row.get("pitches_changed") is not None
        and row.get("durations_changed") is not None
    ):
        old, new = x["_sequence"], y["_sequence"]
        added = removed = edited = 0
        if old != new:
            for op, i, j, h, k in SequenceMatcher(
                None, old, new, autojunk=False
            ).get_opcodes():
                if op != "equal":
                    paired = min(j - i, k - h)
                    edited += paired
                    added += k - h - paired
                    removed += j - i - paired
        row.update(notes_added=added, notes_removed=removed, notes_edited=edited)
    return row


def transition_plot(folder, transition):
    states = ["sin errores", "con errores", "parcial"]
    matrix = np.array(
        [[transition.get(i + " → " + j, 0) for j in states] for i in states]
    )
    fig, ax = plt.subplots(figsize=(6.2, 4.2), layout="constrained")
    # El eje X es categórico. El color toma el logaritmo del recuento positivo.
    vmax = max(2, int(matrix.max()))
    colors = plt.get_cmap("Blues").copy()
    colors.set_bad("#eeeeee")
    ax.imshow(
        np.ma.masked_equal(matrix, 0), cmap=colors, norm=LogNorm(vmin=1, vmax=vmax)
    )
    ax.set(
        xticks=range(3),
        yticks=range(3),
        xticklabels=states,
        yticklabels=states,
        xlabel="Después",
        ylabel="Antes",
        title="Transiciones de estado · archivos emparejados",
    )
    for (i, j), value in np.ndenumerate(matrix):
        ax.text(
            j,
            i,
            str(value),
            ha="center",
            va="center",
            color="white" if value > vmax**0.65 else "#151b23",
        )
    save_plot(fig, folder, "transition_matrix")


def indicator_measures(r, key):
    """Compases impresos con evidencia de este indicador; las repeticiones en un compás se agrupan."""
    if key in ("multiple_parts", "no_time_signature"):
        return "Obra completa", []
    if key in LISTS:
        entries = r[key] or []
    elif key in ("pitch_above_range", "pitch_below_range"):
        entries = [
            item
            for item in r["out_of_range_notes"] or ()
            if (
                item["midi"] > MAX_MIDI
                if key == "pitch_above_range"
                else item["midi"] < MIN_MIDI
            )
        ]
    elif key in ("multiple_staves", "multiple_voices"):
        entries = r["_structure_measures"][key]
    else:
        codes = {
            "measure_number_gap": "NUMBER_GAP",
            "measure_out_of_order": "NUMBER_ORDER",
            "malformed_anacrusis": "PICKUP_FULL",
            "pickup_no_measures": "PICKUP_NO_MEASURES",
        }
        entries = [item for item in r["issues"] if item["code"] == codes[key]]
    bars = {
        (item["measure_index"], item.get("part"), item.get("measure"))
        for item in entries
        if item.get("measure_index") is not None
    }
    if key in ("invalid_ties", "invalid_tuplets"):
        bars.update(
            (item["start_measure_index"], item.get("part"), item.get("start_measure"))
            for item in entries
            if item.get("start_measure_index") is not None
        )

    def display(ordinal, part, label):
        printed = label if label is not None else f"posición {ordinal} (sin número)"
        if (part, label) in r["_repeated_measures"]:
            printed = f"{printed} (posición {ordinal})"
        if r["total_parts"] > 1 and part is not None:
            return f"P{part} · {printed}"
        return printed

    result = [
        display(*place)
        for place in sorted(bars, key=lambda x: (x[0], x[1] or 0, str(x[2])))
    ]
    return ("Compases" if result else "Obra completa"), result


def write_indicator_workbook(path: Path, rows, stats, stage: str):
    """Una hoja por indicador y una fila por ruta afectada, con los mismos filtros que la gráfica."""
    from tempfile import TemporaryDirectory
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    book.remove(book.active)
    accent = "255777" if stage == "Antes" else "9B471B"
    header_fill = PatternFill(fill_type="solid", fgColor=accent)
    header_font = Font(name="Calibri", bold=True, color="FFFFFF")
    for key in QUALITY_INDICATORS:
        metric = stats["indicators"][key]
        sheet = book.create_sheet(key)
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.sheet_properties.tabColor = accent
        sheet.sheet_view.showGridLines = False
        sheet.freeze_panes = "B4"
        pct = metric["pct"]
        sheet["A1"] = f"{stage} · {key}"
        sheet["A1"].font = Font(name="Calibri", size=13, bold=True, color=accent)
        sheet.row_dimensions[1].height = 23
        sheet["A2"] = (
            f'{metric["files"]} obras afectadas / {metric["assessed"]} evaluables'
        )
        sheet["B2"] = "Prevalencia"
        if pct is None:
            sheet["C2"] = "s/d"
        else:
            sheet["C2"] = pct / 100
            sheet["C2"].number_format = "0.00%"
        sheet["A3"] = "Obra (ruta relativa)"
        sheet["B3"] = "Localización"
        meter_count = METER_COUNTS.get(key)
        first_bar_col = 4 if meter_count else 3
        if meter_count:
            sheet["D2"] = "Compases afectados"
            sheet["E2"] = stats["total"][meter_count]
            sheet["F2"] = "Compases evaluados"
            sheet["G2"] = stats["total"]["meter_measures_checked"]
            sheet["C3"] = "N.º de compases"
            sheet.column_dimensions["C"].width = 19
            sheet.column_dimensions["D"].width = sheet.column_dimensions["F"].width = 22
        sheet.row_dimensions[3].height = 20
        sheet.column_dimensions["A"].width = 52
        sheet.column_dimensions["B"].width = 20
        count = 0
        max_bars = 1
        widths = {}
        for report in rows:
            if file_prevalence(report, key) is not True:
                continue
            scope, bars = indicator_measures(report, key)
            count += 1
            if count > 1048573 or len(bars) > 16385 - first_bar_col:
                raise ValueError(
                    f"{key}: la tabla excede los límites de filas o columnas de Excel"
                )
            values = [report["file"], scope]
            if meter_count:
                values.append(report[meter_count])
            values.extend(bars)
            for column, value in enumerate(values, 1):
                cell = sheet.cell(count + 3, column, value)
                # Tanto la ruta como el número impreso son etiquetas libres del archivo original.
                if isinstance(value, str):
                    cell.data_type = "s"
                if column >= first_bar_col:
                    widths[column] = max(
                        widths.get(column, 14), min(48, len(str(value)) + 3)
                    )
            max_bars = max(max_bars, len(bars))
        if count != metric["files"]:
            raise ValueError(
                f"{key}: las filas del Excel y la prevalencia no coinciden"
            )
        for j in range(max_bars):
            col = j + first_bar_col
            sheet.cell(3, col, f"Compás afectado {j+1}")
            sheet.column_dimensions[get_column_letter(col)].width = max(
                19, widths.get(col, 0)
            )
        for cell in sheet[3]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(vertical="center")
        sheet.auto_filter.ref = (
            f"A3:{get_column_letter(first_bar_col-1+max_bars)}{3+count}"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    # Una exportación interrumpida o un libro abierto en Excel no trunca el informe anterior.
    with TemporaryDirectory(dir=path.parent) as tmp:
        candidate = Path(tmp) / path.name
        try:
            book.save(candidate)
            candidate.replace(path)
        except PermissionError as exc:
            raise PermissionError(
                f"No se pudo escribir {path}. Cierra ese libro si está abierto en Excel."
            ) from exc
        finally:
            book.close()


def compare(before, after, out: Path):
    a, sa = before
    b, sb = after
    rows = []
    totals = Counter(
        {
            level + "_" + key: 0
            for level in ("ERROR", "WARNING")
            for key in (
                "corrected",
                "persistent",
                "introduced",
                "corrected_unverified",
                "introduced_unverified",
            )
        }
    )
    transition = Counter()
    paired_scores = []
    for file in sorted(a.keys() | b.keys()):
        x, y = a.get(file), b.get(file)
        row = dict(
            file=file,
            quality_before=x["quality_score"] if x else None,
            quality_after=y["quality_score"] if y else None,
        )
        for indicator, count in METER_COUNTS.items():
            row[count + "_before"] = x[count] if x else None
            row[count + "_after"] = y[count] if y else None
            row[count + "_delta"] = (
                y[count] - x[count]
                if all(
                    r and r[count] is not None and indicator not in r["_limits"]
                    for r in (x, y)
                )
                else None
            )
        if x is None or y is None:
            row["change"] = "añadido" if x is None else "eliminado"
        else:
            row["change"] = (
                "desconocido"
                if not x["sha256"] or not y["sha256"]
                else "modificado" if x["sha256"] != y["sha256"] else "idéntico"
            )
            transition[x["status"] + " → " + y["status"]] += 1
            if all(r["quality_score"] is not None for r in (x, y)):
                paired_scores.append((x["quality_score"], y["quality_score"]))
                row["quality_delta"] = y["quality_score"] - x["quality_score"]
            if x["analyzed"] and y["analyzed"]:
                row.update(musical_difference(x, y))
            for level in ("ERROR", "WARNING"):
                changes = compare_issues(x, y, level)
                totals.update(changes)
                row.update(changes)
        rows.append(row)
    codes = sa["issue_counts"].keys() | sb["issue_counts"].keys()
    variation = {
        k: sb["issue_counts"].get(k, 0) - sa["issue_counts"].get(k, 0)
        for k in sorted(codes)
    }
    reductions, percentage_points = {}, {}
    for k in sa["indicators"]:
        left, right = sa["indicators"][k]["pct"], sb["indicators"][k]["pct"]
        percentage_points[k] = (
            right - left if left is not None and right is not None else None
        )
        reductions[k] = (
            100 * (left - right) / left if left and right is not None else None
        )
    qualities = {"Antes": sa["global_quality"], "Después": sb["global_quality"]}
    q0, q1 = sa["global_quality"]["score"], sb["global_quality"]["score"]
    n = len(paired_scores)
    # Mismo subconjunto de archivos con los 18 controles verificables en ambos lados.
    p0 = fsum(x for x, y in paired_scores) / n if n else None
    p1 = fsum(y for x, y in paired_scores) / n if n else None
    pair_quality = dict(
        method="Mismas obras con los 18 indicadores evaluables antes y después.",
        matched_files=len(a.keys() & b.keys()),
        both_scored=n,
        before=p0,
        after=p1,
        delta_points=(p1 - p0) if n else None,
    )
    stats = dict(
        files_before=len(a),
        files_after=len(b),
        changes=dict(Counter(r["change"] for r in rows)),
        issue_delta=variation,
        paired_issues=dict(totals),
        transition=dict(transition),
        indicator_pct_reduction=reductions,
        indicator_delta_percentage_points=percentage_points,
        global_quality=dict(
            before=sa["global_quality"],
            after=sb["global_quality"],
            delta_points=q1 - q0 if q0 is not None and q1 is not None else None,
            paired=pair_quality,
        ),
        distributions_before=sa,
        distributions_after=sb,
    )
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "comparison_statistics.json", stats)
    write_json(out / "comparison_report.json", dict(statistics=stats, files=rows))
    csv(
        out / "comparison_summary.csv",
        rows,
        list(dict.fromkeys(["file", "change"] + [k for r in rows for k in r])),
    )
    if GENERATE_EXCEL:
        write_indicator_workbook(
            out.parent / "before" / "indicators_before.xlsx",
            list(a.values()),
            sa,
            "Antes",
        )
        write_indicator_workbook(
            out.parent / "after" / "indicators_after.xlsx",
            list(b.values()),
            sb,
            "Después",
        )
    if GENERATE_PLOTS:
        dest = out / "plots"
        for level, name, title in [
            ("ERROR", "errors_before_after", "Errores por tipo"),
            ("WARNING", "warnings_before_after", "Advertencias por tipo"),
        ]:
            log_chart(
                dest,
                name,
                title,
                {
                    "Antes": sa["issue_counts_by_severity"][level],
                    "Después": sb["issue_counts_by_severity"][level],
                },
                "Incidencias",
            )
        for key, name, title, unit in [
            (
                "issue_counts",
                "issues_before_after",
                "Incidencias de todas las gravedades",
                "Incidencias",
            ),
            (
                "pitches",
                "pitch_distribution_comparison",
                "Distribución de alturas MIDI",
                "Notas",
            ),
            ("status", "quality_states", "Estados de las partituras", "Archivos"),
        ]:
            log_chart(dest, name, title, {"Antes": sa[key], "Después": sb[key]}, unit)
        log_chart(
            dest,
            "indicator_prevalence_before_after",
            "Archivos afectados entre los evaluables",
            {
                label: {k: s["indicators"][k]["pct"] for k in QUALITY_INDICATORS}
                for label, s in (("Antes", sa), ("Después", sb))
            },
            "%",
            keys=QUALITY_INDICATORS,
        )
        signed_chart(
            dest,
            "improvements_by_category",
            "Cambio relativo de prevalencia de cada indicador",
            reductions,
        )
        labels = {
            "corrected": "Corregidas",
            "introduced": "Introducidas",
            "persistent": "Persistentes",
            "corrected_unverified": "Desaparición sin verificar",
            "introduced_unverified": "Aparición sin verificar",
        }
        log_chart(
            dest,
            "introduced_vs_corrected",
            "Incidencias en archivos emparejados",
            {
                label: {
                    title: totals[level + "_" + key] for key, title in labels.items()
                }
                for level, label in (("ERROR", "Errores"), ("WARNING", "Advertencias"))
            },
            "Incidencias",
            keys=list(labels.values()),
        )
        changes = {}
        for k, label in (
            ("events", "Eventos"),
            ("durations", "Duraciones"),
            ("measures", "Organización de compases"),
            ("meters", "Indicaciones de compás"),
            ("pitches", "Alturas"),
            ("polyphony", "Estructura polifónica"),
            ("ties", "Ligaduras"),
        ):
            values = [
                r[k + "_changed"] for r in rows if r.get(k + "_changed") is not None
            ]
            changes[label] = sum(values) if values else None
        log_chart(
            dest,
            "musical_changes",
            "Archivos emparejados con cambios musicales",
            {"Corpus": changes},
            "Archivos",
        )
        for k, unit in [
            ("errors", "Errores"),
            ("melodic_range", "Ámbito en semitonos"),
            ("total_notes", "Notas"),
            ("duration", "Duración en negras"),
        ]:
            datasets = {
                label: [
                    len(r[k]) if k == "errors" else float(F(str(r[k])))
                    for r in source.values()
                    if r[k] is not None
                ]
                for label, source in (("Antes", a), ("Después", b))
            }
            data, keys = frequency_bins(datasets)
            log_chart(
                dest,
                k + "_comparison",
                unit + " por archivo",
                data,
                "Frecuencia (archivos)",
                keys=keys,
            )
        transition_plot(dest, transition)
        quality_chart(dest, qualities, comparison=True)
    print(
        "Calidad antes:",
        quality_label(qualities["Antes"]),
        "   Después:",
        quality_label(qualities["Después"]),
    )
    return stats, rows


def self_test():
    """Casos con soluciones conocidas, independientes de las rutas y preferencias del usuario."""
    from contextlib import redirect_stdout, redirect_stderr
    from io import StringIO
    from tempfile import TemporaryDirectory
    from unittest.mock import patch

    def note(
        step="C",
        duration=1,
        *,
        octave=4,
        voice="1",
        prefix="",
        suffix="",
        staff="1",
        kind=None,
    ):
        body = (
            "<rest/>"
            if step is None
            else f"<pitch><step>{step}</step><octave>{octave}</octave></pitch>"
        )
        length = f"<duration>{duration}</duration>" if duration is not None else ""
        typ = f"<type>{kind}</type>" if kind else ""
        return f"<note>{prefix}{body}{length}<voice>{voice}</voice>{typ}<staff>{staff}</staff>{suffix}</note>"

    def attrs(divisions=1, meter="4", staves=1):
        ts = (
            f"<time><beats>{meter}</beats><beat-type>4</beat-type></time>"
            if meter
            else ""
        )
        return (
            f"<attributes><divisions>{divisions}</divisions><key><fifths>0</fifths></key>{ts}"
            f"<staves>{staves}</staves><clef><sign>G</sign><line>2</line></clef></attributes>"
        )

    def bar(label, content):
        return f'<measure number="{label}">{content}</measure>'

    def score(*parts):
        listing = "".join(
            f'<score-part id="P{i}"><part-name>Voz {i}</part-name></score-part>'
            for i in range(len(parts))
        )
        content = "".join(
            f'<part id="P{i}">{part}</part>' for i, part in enumerate(parts)
        )
        return f'<score-partwise version="4.0"><part-list>{listing}</part-list>{content}</score-partwise>'.encode()

    def codes(r):
        return Counter(i["code"] for i in r["issues"])

    def check(condition, description):
        if not condition:
            raise AssertionError(description)

    settings = dict(
        MIN_MIDI=57,
        MAX_MIDI=72,
        SHORT_MELODY=4,
        LARGE_LEAP=12,
        HIGH_REST_RATIO=0.5,
        RHYTHMIC_TOLERANCE=0,
        RANGE_SEVERITY="WARNING",
        CHECK_TUPLETS=True,
        CHECK_RHYTHM=True,
        CHECK_ANACRUSIS=True,
        CHECK_VOICE_RANGE=True,
        DETECT_DUPLICATES=True,
        RECURSIVE=True,
        GENERATE_PLOTS=False,
        GENERATE_EXCEL=True,
        GENERATE_JSON=True,
        GENERATE_CSV=True,
    )
    with TemporaryDirectory() as temp, patch.multiple(
        sys.modules[__name__], **settings
    ):
        root = Path(temp)
        path = root / "melodía.musicxml"

        def run(*parts):
            raw = score(*parts)
            path.write_bytes(raw)
            r = analyze(path, root)
            check(r["analyzed"] and path.read_bytes() == raw, (r["file"], r["issues"]))
            return r

        clean = bar(1, attrs() + note() * 4)
        outside = bar(1, attrs() + note(octave=3) * 4)
        overflow = bar(1, attrs() + note(duration=2) + note() * 3)
        unknown = bar(1, attrs(meter=None) + note() * 4)
        # NO_CLEF se decide sobre el XML completo, incluyendo partes auxiliares, ámbitos y namespaces.
        symbol = "<clef><sign>G</sign><line>2</line></clef>"
        clean_without = clean.replace(symbol, "")
        check(
            codes(run(clean, clean_without))["NO_CLEF"] == 0,
            "Una parte sin clave propia no borra la clave de la obra",
        )
        check(
            codes(run(clean, bar(1, "")))["PART_CLEF_UNSPECIFIED"] == 0,
            "Parte auxiliar vacía",
        )
        r = run(clean_without)
        check(
            r["no_clef"] is True and codes(r)["NO_CLEF"] == 1,
            "Ausencia en toda la obra",
        )
        r = run(
            clean_without
            + bar(2, "<attributes>" + symbol + "</attributes>" + note() * 4)
        )
        check(
            r["no_clef"] is False and r["clef_declarations"][0]["measure"] == "2",
            "Clave en un compás posterior",
        )
        r = run(
            clean.replace(
                symbol, '<clef number="2" print-object="no"><sign>F</sign></clef>'
            )
        )
        check(
            not r["no_clef"] and r["clef_declarations"][0]["staff"] == "2",
            "Clave numerada no impresa",
        )
        check(
            codes(run(clean.replace(symbol, "<clef/>")))["CLEF_SIGN_MISSING"] == 1,
            "Clave mal formada localizada",
        )
        path.write_bytes(
            score(clean).replace(
                b"<score-partwise ", b'<score-partwise xmlns="urn:musicxml" '
            )
        )
        check(analyze(path, root)["no_clef"] is False, "Clave con namespace")
        path.write_bytes(
            (
                '<score-timewise><part-list><score-part id="P"><part-name>V</part-name></score-part>'
                '</part-list><measure number="1"><part id="P">'
                + attrs()
                + note() * 4
                + "</part></measure></score-timewise>"
            ).encode()
        )
        check(analyze(path, root)["no_clef"] is False, "Clave en MusicXML timewise")
        clean_only = run(clean_without)
        finalize_score(clean_only)
        check(
            clean_only["quality_score"] == 100,
            "Una incidencia ajena a las 18 filas no resta",
        )
        check(
            corpus_quality([clean_only])["score"] == 100,
            "Todas las prevalencias a cero",
        )

        # Capas sonora y gráfica; extremos realmente rotos y contextos ambiguos.
        def sound_mark(typ):
            return '<tie type="' + typ + '"/>'

        def draw(*kinds):
            return (
                "<notations>"
                + "".join('<tied type="' + kind + '"/>' for kind in kinds)
                + "</notations>"
            )

        chain = run(
            bar(
                1,
                attrs()
                + note(suffix=draw("start"))
                + note(suffix=draw("stop", "start"))
                + note(suffix=draw("stop")),
            )
        )
        check(chain["invalid_ties"] == [], "Cadena gráfica stop/start en la nota media")
        graphic = run(bar(1, attrs() + note(suffix=draw("start", "stop"))))
        check(
            graphic["invalid_ties"] == [],
            "Arco gráfico con dos extremos en la misma nota",
        )
        special = run(
            bar(
                1,
                attrs()
                + note(suffix=draw("let-ring"))
                + note(suffix='<notations><slur type="start"/></notations>'),
            )
        )
        check(special["invalid_ties"] == [], "Let-ring y ligadura de expresión")
        continuation = run(
            bar(
                1,
                attrs()
                + note(suffix=draw("start"))
                + note(suffix=draw("continue"))
                + note(suffix=draw("stop")),
            )
        )
        check(
            continuation["invalid_ties"] == [],
            "Continuación gráfica sobre nota intermedia",
        )
        voice_swap = run(
            bar(
                1,
                attrs(staves=2)
                + note(voice="1", suffix=sound_mark("start") + draw("start"))
                + note(voice="2", staff="2", suffix=sound_mark("stop") + draw("stop")),
            )
        )
        check(
            voice_swap["invalid_ties"] == [],
            "Ligadura inequívoca entre voces y pentagramas, sin duplicar capas",
        )
        coincident = run(
            bar(
                1,
                attrs()
                + note(suffix=sound_mark("start") + draw("start", "stop"))
                + note(suffix=sound_mark("stop")),
            )
        )
        check(
            coincident["invalid_ties"] == [],
            "Arco de salida visual junto a prolongación sonora válida",
        )

        # Unísono con dos trazados paralelos, cierres en orden inverso.
        def numbered(typ, k):
            return f'<notations><tied type="{typ}" number="{k}"/></notations>'

        unison = run(
            bar(
                1,
                attrs()
                + note(suffix=numbered("start", 1))
                + note(prefix="<chord/>", suffix=numbered("start", 2))
                + note(suffix=numbered("stop", 2))
                + note(prefix="<chord/>", suffix=numbered("stop", 1)),
            )
        )
        check(
            unison["invalid_ties"] == [],
            "Unísonos numerados con reordenación del acorde",
        )
        abc = run(
            bar(
                1,
                attrs()
                + note(suffix=draw("start"))
                + note(prefix="<chord/>", suffix=draw("start"))
                + note(suffix=draw("stop"))
                + note(prefix="<chord/>", suffix=draw("stop")),
            )
        )
        check(
            abc["invalid_ties"] == [],
            "El acorde siguiente contiene la altura incluso sin números de ligadura",
        )
        repeat = run(
            bar(
                1,
                attrs()
                + note(duration=4, suffix=sound_mark("start"))
                + '<barline location="right"><repeat direction="backward"/></barline>',
            )
        )
        check(
            repeat["invalid_ties"] is None and codes(repeat)["TIE_UNVERIFIED"] == 1,
            "Enlace dependiente de repetición",
        )
        conditioned = run(
            bar(1, attrs() + note(suffix='<tie type="stop" time-only="2"/>'))
        )
        check(conditioned["invalid_ties"] == [], "Un cierre condicional no abre otra ligadura")
        mismatch = run(
            bar(
                1,
                attrs()
                + note(suffix=sound_mark("start"))
                + note("D", suffix=sound_mark("stop")),
            )
        )
        check(
            len(mismatch["invalid_ties"]) == 1 and mismatch["invalid_ties"][0]["onset"] == "0",
            "La altura incompatible se cuenta una sola vez, en el inicio",
        )
        gap = run(
            bar(
                1,
                attrs()
                + note(suffix=draw("start"))
                + note(None)
                + note(suffix=draw("stop")),
            )
        )
        check(
            len(gap["invalid_ties"]) == 1 and gap["invalid_ties"][0]["onset"] == "0",
            "Un silencio interrumpe la prolongación",
        )
        for closing in (sound_mark("stop"), draw("stop"), sound_mark("stop") + draw("stop")):
            lone = run(bar(1, attrs() + note("E") + note(suffix=closing) + note("D")))
            check(lone["invalid_ties"] == [], "Un stop aislado no compara sus vecinos")
        plain = run(bar(1, attrs() + note(duration=4, suffix=draw("start")))
                    + bar(2, note() + note("D", suffix=draw("stop"))))
        check(plain["invalid_ties"] == [], "Misma altura al cruzar la barra sin stop en el destino")
        skipped = run(bar(1, attrs() + note(suffix=draw("start"))
                          + note("D") + note(suffix=draw("stop"))))
        check(len(skipped["invalid_ties"]) == 1, "Una llegada posterior no salva la nota intermedia")
        dangling = run(bar(1, attrs() + note(suffix=draw("start"))))
        check(len(dangling["invalid_ties"]) == 1, "Inicio en la última nota de la voz")
        outgoing = run(bar(1, attrs() + note(suffix=draw("continue")) + note("D")))
        check(len(outgoing["invalid_ties"]) == 1, "Una continuación comprueba su tramo saliente")
        delayed = run(bar(1, attrs() + note(suffix=draw("start"))
                          + "<forward><duration>1</duration></forward>" + note()))
        check(delayed["invalid_ties"] == [] and codes(delayed)["TIE_TIMING"] == 1,
              "Un desfase con la misma altura se informa fuera de invalid_ties")
        chord_next = run(bar(1, attrs() + note("E", suffix=draw("start"))
                             + note("C") + note("E", prefix="<chord/>")))
        check(chord_next["invalid_ties"] == [], "Destino sin stop en una nota interior del acorde")
        clean_r = run(clean)
        check(
            (
                clean_r["total_notes"],
                clean_r["total_rests"],
                clean_r["min_midi_pitch"],
                clean_r["melodic_range"],
                clean_r["out_of_range_pct"],
            )
            == (4, 0, 60, 0, 0),
            "Conteo básico y ámbito",
        )
        r = run(
            bar(
                1,
                attrs()
                + note("A", octave=3)
                + note("C", octave=5)
                + note("C", octave=3)
                + note("D", octave=5),
            )
        )
        check(
            (
                r["min_midi_pitch"],
                r["max_midi_pitch"],
                r["melodic_range"],
                r["out_of_range_pct"],
            )
            == (48, 74, 26, 50),
            "Límites inclusivos 57..72 y denominador de notas",
        )
        check(
            r["pitch_above_range"]
            and r["pitch_below_range"]
            and len(r["out_of_range_notes"]) == 2,
            "Registro vocal",
        )
        check(codes(r)["LEAP"] == 3, "Saltos cronológicos")
        r = run(bar(0, attrs() + note()) + bar(1, note(duration=3)))
        check(
            r["has_anacrusis"]
            and r["anacrusis_duration"] == "1"
            and r["pickup_no_measures"] is True
            and indicator_measures(r, "pickup_no_measures") == ("Compases", ["0"])
            and not r["malformed_anacrusis"],
            "Anacrusa legítima",
        )
        check(
            len(r["underfilled_measures"]) == 2 and not r["rhythmic_inconsistencies"],
            "Compases complementarios",
        )
        r = run(bar(0, attrs() + note() + note(None, 3)))
        check(
            r["pickup_no_measures"]
            and r["malformed_anacrusis"]
            and codes(r)["PICKUP_FULL"] == 1,
            "Relleno a la derecha",
        )
        for label in (0, 1):
            r = run(bar(label, attrs() + note(None, 2) + note(None) + note()))
            check(r["pickup_no_measures"] is False, "Relleno izquierdo completo")
        r = run(bar(1, attrs() + note(None) + note()))
        problem = next(i for i in r["issues"] if i["code"] == "PICKUP_NO_MEASURES")
        check((problem["expected"], problem["observed"]) == ("3", "1"), "Relleno parcial")
        forward = "<forward><duration>3</duration></forward>"
        r = run(bar(1, attrs() + forward + note()))
        check(r["pickup_no_measures"] is True, "Un avance inicial no escribe un silencio")
        r = run(bar(1, attrs() + note() + note(None, 3)))
        check(r["pickup_no_measures"] is False, "Un silencio final ordinario")
        r = run(bar(1, attrs() + note() + note(None, 3)) + bar(2, note(duration=3)))
        check(r["pickup_no_measures"] is True, "Relleno a la derecha y final complementario")
        r = run(bar(1, attrs() + note(None) + note() + note(None, 2)) + bar(2, note(duration=3)))
        check(r["pickup_no_measures"] is True, "Relleno repartido y final complementario")
        short_meter = attrs(meter="1") + note()
        main_meter = bar(2, attrs() + note(duration=4))
        r = run(bar(1, short_meter) + main_meter + bar(3, note(duration=3)))
        check(r["pickup_no_measures"] is True, "Anacrusa con compás corto propio")
        r = run(bar(0, short_meter) + main_meter)
        check(r["pickup_no_measures"] is True, "Compás corto marcado antes de un 4/4")
        r = run(bar(1, short_meter) + main_meter + bar(3, note(duration=4)))
        check(r["pickup_no_measures"] is False, "Cambio de metro sin señal de anacrusa")
        r = run(clean, bar(1, attrs() + note()))
        check(r["pickup_no_measures"] is False, "Una parte breve no acorta el compás global")
        with patch.object(sys.modules[__name__], "CHECK_RHYTHM", False):
            r = run(bar(1, attrs() + note()))
            check(r["pickup_no_measures"] is True, "Evaluación independiente del control rítmico")
        with patch.object(sys.modules[__name__], "CHECK_ANACRUSIS", False):
            r = run(bar(1, attrs() + note()))
            check(r["pickup_no_measures"] is None, "Control de anacrusas desactivado")
        r = run(
            bar(
                1,
                attrs()
                + note()
                + note(None)
                + note()
                + "<forward><duration>1</duration></forward>",
            )
        )
        check(
            not r["pickup_no_measures"],
            "Un forward al final no es un silencio escrito",
        )
        r = run(clean + bar(2, note()) + bar(3, note() * 4))
        check(
            [i["code"] for i in r["rhythmic_inconsistencies"]] == ["UNDERFILLED"],
            "Compás interno incompleto",
        )
        r = run(overflow)
        check(
            len(r["overflow_measures"]) == len(r["rhythmic_inconsistencies"]) == 1,
            "Desbordamiento",
        )
        r = run(bar(1, attrs() + note(duration=0)))
        check(
            len(r["invalid_durations"]) == 1
            and r["duration"] is None
            and r["overflow_measures"] is None,
            "Duración desconocida",
        )
        r = run(
            bar(
                1,
                attrs()
                + note()
                + "<forward><duration>1</duration></forward>"
                + note(duration=2),
            )
        )
        check(
            codes(r)["GAP"] == 1 and not r["overflow_measures"], "Hueco real en una voz"
        )
        r = run(
            bar(
                1,
                attrs()
                + note(duration=2)
                + "<backup><duration>1</duration></backup>"
                + note(duration=3),
            )
        )
        check(codes(r)["OVERLAP"] == 1, "Solapamiento en la misma voz")
        r = run(unknown)
        check(
            r["overflow_measures"] is None
            and r["has_anacrusis"] is None
            and r["pickup_no_measures"] is None
            and r["no_time_signature"],
            "Métrica sin evaluar",
        )
        r = run(clean + bar(3, note() * 4) + bar(3, note() * 4) + bar(2, note() * 4))
        check(
            all(
                codes(r)[k] == 1
                for k in ("DUPLICATE_NUMBER", "NUMBER_GAP", "NUMBER_ORDER")
            ),
            "Tres diagnósticos de numeración distintos",
        )
        r = run(clean + bar(2, "") + bar(3, note(None, 4)))
        check(
            len(r["empty_measures"]) == len(r["rest_only_measures"]) == 1,
            "Compás vacío y compás de silencios",
        )
        r = run(
            bar(
                1,
                attrs(staves=2)
                + note(duration=4)
                + note("E", 4, prefix="<chord/>", staff="2")
                + "<backup><duration>4</duration></backup>"
                + note("G", 4, voice="2"),
            )
        )
        check(
            (
                r["total_chords"],
                r["notes_inside_chords"],
                r["total_voices"],
                r["total_staves"],
                r["max_simultaneous_notes"],
                r["duration"],
            )
            == (1, 2, 2, 2, 3, "4"),
            "Acorde y dos voces simultáneas",
        )
        check(
            codes(r)["VOICE_POLYPHONY"] == 1 and not r["rhythmic_inconsistencies"],
            "Polifonía legítima",
        )
        r = run(
            bar(1, attrs() + note(duration=4)) + bar(2, note(duration=1)),
            bar(1, attrs() + note(duration=1)) + bar(2, note(duration=4)),
        )
        check(
            (
                r["total_measures"],
                r["total_part_measures"],
                r["duration"],
                r["max_simultaneous_notes"],
            )
            == (2, 4, "8", 2),
            "Alineación multipartita por compás",
        )
        r = run(clean, clean + bar(2, note() * 4))
        check(
            r["total_measures"] is None
            and r["total_part_measures"] == 3
            and r["duration"] is None,
            "Alineación indeterminada",
        )
        r = run(
            bar(1, attrs() + note(duration=None, prefix="<grace/>") + note(duration=4))
        )
        check(
            r["grace_notes"] == 1
            and len(r["grace_measures"]) == 1
            and r["duration"] == "4"
            and r["max_simultaneous_notes"] == 1,
            "Adornos no métricos",
        )
        r = run(
            bar(1, attrs() + note(duration=1, prefix="<grace/>") + note(duration=4))
        )
        check(codes(r)["GRACE_DURATION"] == 1, "Duración métrica en adorno")
        start = '<notations><tied type="start"/></notations>'
        stop = '<notations><tied type="stop"/></notations>'
        r = run(
            bar(1, attrs() + note(duration=4, suffix=start))
            + bar(2, note(duration=4, suffix=stop))
        )
        check(not r["invalid_ties"], "Ligadura entre compases")
        r = run(bar(1, attrs() + note(suffix=start) + note("D", suffix=stop)))
        check(len(r["invalid_ties"]) == 1, "Ligadura saliente hacia una altura distinta")
        r = run(bar(1, attrs() + note(suffix=start) + note(None) + note(suffix=stop)))
        check(len(r["invalid_ties"]) == 1, "Discontinuidad de ligadura")
        mod = "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes><normal-type>eighth</normal-type></time-modification>"

        def tuplet(kind, d, mark):
            notation = f'<notations><tuplet type="{mark}"/></notations>' if mark else ""
            return note(duration=d, kind=kind, suffix=mod + notation)

        r = run(
            bar(
                1,
                attrs(3) + tuplet("quarter", 2, "start") + tuplet("eighth", 1, "stop"),
            )
        )
        check(
            r["duration"] == "1"
            and r["tuplet_starts"] == 1
            and r["tuplet_modified_notes"] == 2
            and not r["invalid_tuplets"],
            "Tresillo heterogéneo",
        )
        # MUR_201, último pulso de los compases 11 y 12. El exportador repite
        # «quarter» en la razón temporal y en las dos unidades del corchete.
        long_unit = "<normal-type>quarter</normal-type>"
        label = (
            '<tuplet type="start"><tuplet-actual><tuplet-number>3</tuplet-number>'
            "<tuplet-type>quarter</tuplet-type></tuplet-actual><tuplet-normal>"
            "<tuplet-number>2</tuplet-number><tuplet-type>quarter</tuplet-type>"
            "</tuplet-normal></tuplet>"
        )
        mixed = (
            tuplet("quarter", 6720, "start").replace('<tuplet type="start"/>', label)
            + tuplet("eighth", 3360, "stop")
        ).replace("<normal-type>eighth</normal-type>", long_unit)
        r = run(bar(11, attrs(10080, "1") + mixed))
        check(
            r["invalid_tuplets"] == []
            and codes(r)["TUPLET_UNIT_MISMATCH"] == 1
            and r["duration"] == "1",
            "Negra y corchea que completan tres unidades de corchea en MUR_201",
        )
        r = run(bar(11, attrs(10080, "1") + mixed.replace("3360", "3000")))
        check(codes(r)["TUPLET_DURATION"] == 1, "Ticks erróneos en el grupo mixto")
        unclosed = mixed.replace('<tuplet type="stop"/>', "")
        r = run(bar(11, attrs(10080, "1") + unclosed))
        check(codes(r)["TUPLET"] == 1, "Grupo mixto sin cierre")
        r = run(bar(11, attrs(10080, "1") + unclosed) + bar(12, mixed))
        check(
            indicator_measures(r, "invalid_tuplets") == ("Compases", ["11", "12"]),
            "Inicio sin cerrar y nuevo inicio en otro compás",
        )
        shorter = mixed.replace("<type>eighth</type>", "<type>16th</type>").replace(
            "3360", "1680"
        )
        r = run(bar(11, attrs(10080, "1") + shorter))
        check(codes(r)["TUPLET_COUNT"] == 1, "Grupo mixto que no alcanza tres unidades")
        r = run(
            bar(
                1, attrs(3) + tuplet("eighth", 1, "start") + tuplet("eighth", 1, "stop")
            )
        )
        check(
            codes(r)["TUPLET_COUNT"] == len(r["invalid_tuplets"]) == 1,
            "Tresillo incompleto",
        )
        r = run(
            bar(
                1,
                attrs(3)
                + tuplet("eighth", 1, "start") * 2
                + tuplet("eighth", 1, "stop"),
            )
        )
        check(codes(r)["TUPLET"] > 0 and r["analyzed"], "Inicio duplicado de grupo")
        r = run(
            bar(
                1,
                attrs(3)
                + note(duration=1, kind="eighth", suffix=mod.replace(">3<", ">0<")),
            )
        )
        check(codes(r)["TUPLET"] > 0, "Razón de tuplet inválida")
        r = run(bar(1, attrs(2) + note(duration=3, kind="quarter", suffix="<dot/>")))
        check(not codes(r)["NOTATED_DURATION"], "Negra con puntillo")
        with patch.multiple(
            sys.modules[__name__], CHECK_VOICE_RANGE=False, CHECK_RHYTHM=False
        ):
            r = run(clean)
            check(
                r["out_of_range_pct"] is None
                and r["out_of_range_notes"] is None
                and r["rhythmic_inconsistencies"] is None,
                "Controles desactivados",
            )
        # Miembros de un acorde pueden omitir voz y pentagrama. Los delimitadores
        # gráficos repetidos en sus tonos representan un solo grupo.
        t0 = tuplet("eighth", 1, "start").replace(
            "<voice>1</voice>", "<voice>3</voice>"
        )
        t1 = tuplet("eighth", 1, "stop").replace("<voice>1</voice>", "<voice>3</voice>")
        chord_copy = (
            lambda n: n.replace("<note>", "<note><chord/>")
            .replace("<step>C", "<step>E")
            .replace("<voice>3</voice>", "")
            .replace("<staff>1</staff>", "")
        )
        mid = tuplet("eighth", 1, "").replace("<voice>1</voice>", "<voice>3</voice>")
        r = run(bar(1, attrs(3) + t0 + chord_copy(t0) + mid + t1 + chord_copy(t1)))
        check(
            not r["invalid_tuplets"]
            and (
                r["tuplet_starts"],
                r["total_voices"],
                r["total_chords"],
                r["duration"],
            )
            == (1, 1, 2, "1"),
            "Herencia de voz y delimitadores de tuplet compartidos en el acorde",
        )
        quantized = run(
            bar(
                1,
                attrs(8)
                + tuplet("eighth", 3, "start")
                + tuplet("eighth", 2, "")
                + tuplet("eighth", 3, "stop"),
            )
        )
        check(
            quantized["rounded_duration_notes"] == 3
            and not quantized["invalid_tuplets"]
            and quantized["duration"] == "1",
            "Redondeo del tresillo a ticks enteros",
        )
        # Los tresillos pueden llevar plicas independientes, incluir silencios
        # o repartir sus tres unidades entre menos de tres ataques.
        def scaled(kind, ticks, marks="", *, ratio=(3, 2), dots=0, beam="", step="C"):
            actual, normal = ratio
            suffix = (
                "<dot/>" * dots
                + f"<time-modification><actual-notes>{actual}</actual-notes>"
                f"<normal-notes>{normal}</normal-notes></time-modification>"
            )
            if beam:
                suffix += f'<beam number="1">{beam}</beam>'
            if marks:
                suffix += f"<notations>{marks}</notations>"
            return note(step, duration=ticks, kind=kind, suffix=suffix)

        begin = '<tuplet type="start" number="1" bracket="no"/>'
        end_mark = '<tuplet type="stop" number="1"/>'
        for beams in (("", "", ""), ("begin", "continue", "end")):
            body = "".join(
                scaled("eighth", 2, mark, beam=beam)
                for mark, beam in zip((begin, "", end_mark), beams)
            )
            r = run(bar(1, attrs(6, "1") + body))
            check(
                r["invalid_tuplets"] == [] and r["underfilled_measure_count"] == 0,
                "Misma validación con y sin barrado",
            )
        r = run(bar(1, attrs(6, "1") + scaled("eighth", 2) * 3))
        check(
            r["invalid_tuplets"] == []
            and file_prevalence(r, "invalid_tuplets") is False,
            "El grupo gráfico es opcional cuando cada razón temporal es válida",
        )
        r = run(
            bar(
                1,
                attrs(6, "1")
                + scaled("eighth", 3, begin, dots=1)
                + scaled("eighth", 3, end_mark, dots=1, step=None),
            )
        )
        check(
            r["invalid_tuplets"] == [] and r["duration"] == "1",
            "Tresillo de dos figuras con puntillo sin unidad explícita",
        )
        r = run(
            bar(
                1,
                attrs(6, "1")
                + scaled("eighth", 2, begin)
                + scaled("eighth", 3, dots=1)
                + scaled("16th", 1, end_mark),
            )
        )
        check(r["invalid_tuplets"] == [], "Puntillo central y subdivisión del grupo")
        r = run(
            bar(
                1,
                attrs(7, "1")
                + "".join(
                    scaled("16th", 1, mark, ratio=(7, 4))
                    for mark in [begin, *[""] * 5, end_mark]
                ),
            )
        )
        check(
            r["invalid_tuplets"] == [] and r["underfilled_measure_count"] == 0,
            "Sieteillo de semicorcheas en una negra",
        )
        for mark in (begin, end_mark):
            r = run(bar(1, attrs(3) + scaled("eighth", 1, mark)))
            check(codes(r)["TUPLET"] == 1, "Delimitador gráfico sin pareja")
        r = run(bar(1, attrs(6) + scaled("eighth", 4) + scaled("eighth", 2) * 2))
        check(
            codes(r)["TUPLET_DURATION"] == 1,
            "Duración incompatible sin marcas gráficas",
        )
        r = run(
            bar(
                1, attrs(6) + scaled("eighth", 2, begin) + scaled("eighth", 2, end_mark)
            )
        )
        check(codes(r)["TUPLET_COUNT"] == 1, "Grupo truncado sin normal-type")

        inner = (
            '<tuplet type="start" number="2"><tuplet-actual><tuplet-number>3</tuplet-number>'
            "<tuplet-type>eighth</tuplet-type></tuplet-actual><tuplet-normal>"
            "<tuplet-number>1</tuplet-number><tuplet-type>quarter</tuplet-type>"
            "</tuplet-normal></tuplet>"
        )
        inner_end = '<tuplet type="stop" number="2"/>'
        for close in (end_mark + inner_end, inner_end + end_mark):
            # Ejemplo de grupos anidados de MusicXML 4.0, sin sus barras de unión.
            body = (
                scaled("quarter", 24, begin)
                + scaled("quarter", 24)
                + scaled("eighth", 8, inner, ratio=(9, 4))
                + scaled("eighth", 8, ratio=(9, 4))
                + scaled("eighth", 8, close, ratio=(9, 4))
            )
            r = run(bar(1, attrs(36, "2") + body))
            check(
                r["invalid_tuplets"] == [] and not codes(r)["TUPLET_CARDINALITY"],
                "Cierres anidados simultáneos y duración local del padre",
            )
        short = "<forward><duration>1</duration></forward>"
        full_rests = note(None, 4)
        example = (
            clean
            + bar(2, note(duration=2) + short + note())
            + bar(3, note(duration=5))
            + bar(4, full_rests)
        )
        r = run(example)
        check(
            (
                r["underfilled_measure_count"],
                r["overflow_measure_count"],
                r["meter_measures_checked"],
            )
            == (1, 1, 4)
            and r["underfilled_measures"][0]["observed"] == "3"
            and r["overflow_measures"][0]["observed"] == "5",
            "Defecto interno, exceso y silencio de compás completo",
        )
        r = run(
            bar(
                1,
                attrs()
                + note(duration=2)
                + "<forward><duration>2</duration></forward>",
            )
        )
        check(
            r["underfilled_measure_count"] == 1 and r["overflow_measure_count"] == 0,
            "El forward final no completa las figuras escritas",
        )
        r = run(bar(1, attrs() + short + note(duration=4)))
        check(
            (r["underfilled_measure_count"], r["overflow_measure_count"]) == (1, 1),
            "Un hueco y una nota después de la barra son hallazgos independientes",
        )
        r = run(
            bar(
                1,
                attrs()
                + note(duration=4)
                + "<backup><duration>4</duration></backup>"
                + note("G", duration=4, voice="2")
                + note("B", duration=4, voice="2", prefix="<chord/>"),
            )
        )
        check(
            (r["underfilled_measure_count"], r["overflow_measure_count"]) == (0, 0),
            "Duraciones simultáneas y acordes se cuentan una sola vez",
        )
        r = run(
            clean
            + bar(
                2,
                attrs(meter="3").replace("<beat-type>4", "<beat-type>8")
                + note(duration=2),
            )
            + bar(3, note())
        )
        check(
            (r["underfilled_measure_count"], r["overflow_measure_count"]) == (1, 1),
            "Cambio de compás y herencia de la nueva indicación",
        )
        r = run(bar(0, attrs() + note()) + bar(1, note(duration=3)))
        check(
            r["underfilled_measure_count"] == 2 and not r["rhythmic_inconsistencies"],
            "Anacrusa y final complementario se cuentan como informativos",
        )
        r = run(unknown)
        check(
            r["meter_measures_checked"] == 0
            and r["underfilled_measure_count"] is None
            and r["overflow_measure_count"] is None,
            "Sin compás evaluable no se afirma cero defectos",
        )
        r = run(example, example)
        check(
            (
                r["underfilled_measure_count"],
                r["overflow_measure_count"],
                r["meter_measures_checked"],
            )
            == (2, 2, 8),
            "La unidad del recuento coincide con las localizaciones parte y compás",
        )
        first = run(bar(1, attrs() + note() + note("E", prefix="<chord/>")))
        second = run(bar(1, attrs() + note("E") + note(prefix="<chord/>")))
        check(
            first["fingerprints"] == second["fingerprints"],
            "Reordenación XML de un acorde",
        )
        first = run(
            bar(
                1,
                attrs()
                + note("D", None, prefix="<grace/>")
                + note("E", None, prefix="<grace/>")
                + note(),
            )
        )
        second = run(
            bar(
                1,
                attrs()
                + note("E", None, prefix="<grace/>")
                + note("D", None, prefix="<grace/>")
                + note(),
            )
        )
        check(
            first["fingerprints"]["pitches"] != second["fingerprints"]["pitches"],
            "Secuencia ordenada de adornos",
        )
        r = run(bar(1, attrs() + note("D") * 4))
        check(
            clean_r["musical_hash"] == r["musical_hash"]
            and clean_r["fingerprints"]["pitches"] != r["fingerprints"]["pitches"],
            "Separar duplicados transpuestos de cambios absolutos de altura",
        )
        r = run(bar(1, attrs() + note() + note(None) + note() * 3))
        check(
            r["fingerprints"]["pitches"] == clean_r["fingerprints"]["pitches"],
            "Un silencio añadido no añade una altura",
        )
        path = root / "prueba.mxl"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(
                "META-INF/container.xml",
                '<container><rootfiles><rootfile full-path="partitura.xml"/></rootfiles></container>',
            )
            z.writestr("partitura.xml", score(clean))
        check(analyze(path, root)["total_notes"] == 4, "Lectura de MXL")
        before = root / "original"
        after = root / "limpio"
        before.mkdir()
        after.mkdir()
        for folder, items in [
            (
                before,
                {
                    "same": score(clean),
                    "fixed": score(outside),
                    "broken": b"<bad",
                    "partial": score(unknown),
                    "removed": score(overflow),
                },
            ),
            (
                after,
                {
                    "same": score(clean),
                    "fixed": score(clean),
                    "broken": score(clean),
                    "partial": score(unknown),
                    "added": b"<bad",
                },
            ),
        ]:
            for name, raw in items.items():
                (folder / (name + ".xml")).write_bytes(raw)
        outputs = root / "informes"
        hashes = lambda: {
            f: digest(f.read_bytes())
            for folder in (before, after)
            for f in folder.rglob("*.xml")
        }
        originals = hashes()
        with patch.object(logging, "exception"), redirect_stdout(
            StringIO()
        ), redirect_stderr(StringIO()):
            path.write_bytes(b"mxl corrupto")
            check(analyze(path, root)["issues"][0]["code"] == "MXL", "MXL corrupto")
            pair = [
                audit(folder, outputs / name, {})
                for folder, name in [(before, "before"), (after, "after")]
            ]
            stats, rows = compare(*pair, outputs / "comparison")
        left, right = pair[0][1], pair[1][1]
        check(
            (
                left["interpretable"] == 4
                if converter is not None
                else left["interpretable"] == 0
            ),
            "Archivos interpretables",
        )
        check(
            left["total_files"] == 5
            and left["xml_errors"] == 1
            and left["total"]["total_notes"] == 16,
            "Agregación",
        )
        check(
            left["indicators"]["overflow_measures"]
            == dict(files=1, assessed=3, unassessed=2, pct=100 / 3),
            "Denominador del indicador",
        )
        check(
            left["total"]["overflow_measure_count"] == 1
            and left["total"]["underfilled_measure_count"] == 0
            and left["total"]["meter_measures_checked"] == 3,
            "Número de compases por corpus, separado de la prevalencia por obra",
        )
        check(
            left["issue_counts_by_severity"]["WARNING"]["VOCAL_RANGE"] == 4
            and left["affected_files"]["VOCAL_RANGE"] == 1,
            "Ocurrencias y archivos afectados",
        )
        check(
            "UNDERFILLED" not in left["issue_counts_by_severity"]["ERROR"],
            "Gravedad en comparativas",
        )
        check(
            right["duplicate_excess"] == dict(sha256=2, musical_hash=3),
            "Exceso sobre la primera copia de cada grupo",
        )
        q = stats["global_quality"]
        expected_before = 100 - (25 + 25 + 100 / 3 + 100 / 3 + 25) / 18
        check(
            np.isclose(q["before"]["score"], expected_before)
            and len(q["before"]["components"]) == 18,
            "Media de las 18 prevalencias con denominadores distintos",
        )
        check(
            np.isclose(q["after"]["score"], 100 - 25 / 18)
            and np.isclose(q["delta_points"], (25 + 25 + 100 / 3 + 100 / 3) / 18),
            "Calidad global antes y después",
        )
        check(
            np.isclose(q["paired"]["delta_points"], (100 / 18)),
            "Calidad en obras emparejadas completamente evaluables",
        )
        no_assessment = dict.fromkeys(QUALITY_INDICATORS)
        no_assessment.update(_limits={}, quality_indicators_assessed=0)
        check(
            corpus_quality([no_assessment])["score"] is None,
            "Todos los indicadores desconocidos",
        )
        for flag in QUALITY_INDICATORS:
            flags = dict.fromkeys(QUALITY_INDICATORS, False)
            flags.update(_limits={}, quality_indicators_assessed=18)
            flags[flag] = True
            check(
                np.isclose(corpus_quality([flags])["score"], 100 - 100 / 18),
                "Mismo peso por fila: " + flag,
            )
            flags[flag] = None
            check(
                corpus_quality([flags])["score"] is None,
                "Un denominador vacío no equivale a cero",
            )
        flags = dict.fromkeys(QUALITY_INDICATORS, True)
        flags.update(_limits={}, quality_indicators_assessed=18)
        check(corpus_quality([flags])["score"] == 0, "Todos los porcentajes en 100")
        check(
            stats["paired_issues"]["WARNING_corrected"] == 4
            and stats["paired_issues"]["ERROR_corrected"] == 1,
            "Incidencias corregidas en archivos emparejados",
        )
        check(
            stats["paired_issues"]["ERROR_introduced"] == 0,
            "Un archivo añadido no es un error introducido en un archivo emparejado",
        )
        empty = summarize([])
        check(
            empty["global_quality"]["score"] is None
            and empty["global_quality"]["coverage_pct"] is None,
            "Corpus vacío",
        )
        check(
            all(
                sum(v.values()) == 40
                for v in frequency_bins({"A": list(range(40)), "B": [0] * 40})[
                    0
                ].values()
            ),
            "Clases compartidas sin pérdida de observaciones",
        )
        for folder in ("before", "after"):
            check(
                {f.name for f in (outputs / folder).iterdir()}
                == {
                    "corpus_report.json",
                    "corpus_summary.csv",
                    "corpus_issues.csv",
                    "corpus_statistics.json",
                    f"indicators_{folder}.xlsx",
                },
                "Sólo informes consolidados",
            )
        from openpyxl import load_workbook

        for label, (dictionary, statistics) in zip(("before", "after"), pair):
            book = load_workbook(
                outputs / label / f"indicators_{label}.xlsx",
                read_only=True,
                data_only=True,
            )
            check(
                book.sheetnames == list(QUALITY_INDICATORS),
                "Orden exacto de las 18 hojas",
            )
            for sheet in book:
                affected = {
                    r["file"]
                    for r in dictionary.values()
                    if file_prevalence(r, sheet.title) is True
                }
                names = [row[0] for row in sheet.iter_rows(min_row=4, values_only=True)]
                check(
                    affected == set(names)
                    and len(names) == statistics["indicators"][sheet.title]["files"],
                    "Coincidencia Excel / gráfica para " + sheet.title,
                )
            if label == "before":
                metric_sheet = book["overflow_measures"]
                check(
                    metric_sheet["C4"].value == 1
                    and metric_sheet["D4"].value == "1"
                    and metric_sheet["E2"].value == 1
                    and metric_sheet["G2"].value == 3,
                    "Excel muestra el número, la localización y el total de compases evaluados",
                )
                check(
                    book["out_of_range_notes"]["C4"].value == "1"
                    and book["out_of_range_notes"].max_column == 3,
                    "Cuatro notas afectadas en el mismo compás ocupan una sola columna",
                )
                check(
                    book["no_time_signature"]["B4"].value == "Obra completa"
                    and book["no_time_signature"]["C4"].value is None,
                    "Un indicador global no inventa número de compás",
                )
            book.close()
        check(hashes() == originals, "Originales intactos")
        # Validar el tipo de eje en los objetos que efectivamente se exportan.
        export = save_plot

        def check_axes(fig, dest, name):
            ax = fig.axes[-1]
            if name == "escala":
                check(
                    ax.get_xscale() == "log" and len(fig.axes) == 2,
                    "Eje X log con columna independiente para cero",
                )
                check(
                    all(
                        np.allclose(item.get_linewidths(), PLOT_LINEWIDTH)
                        for item in ax.collections
                    ),
                    "Grosor del trazo realmente exportado",
                )
                check(
                    np.allclose(
                        ax.xaxis.get_transform().transform([1, 10, 10000]), [0, 1, 4]
                    ),
                    "Décadas correctas",
                )
                check(
                    any(
                        np.array_equal(line.get_xdata(), [0])
                        for line in fig.axes[0].lines
                    ),
                    "Cero real visible",
                )
            elif name == "signo":
                check(
                    ax.get_xscale() == "symlog"
                    and ax.get_xlim()[0] < 0 < ax.get_xlim()[1],
                    "Reducciones con signo",
                )
            export(fig, dest, name)

        with patch.object(sys.modules[__name__], "save_plot", side_effect=check_axes):
            log_chart(
                outputs,
                "escala",
                "Errores de prueba",
                {"Antes": {"a": 10000, "b": 1}, "Después": {"a": 0, "b": 10}},
                "Incidencias",
            )
            signed_chart(
                outputs, "signo", "Reducción", {"a": -1000, "b": 100, "c": 0, "d": None}
            )
        for name in ("signo", "escala"):
            check(
                plt.imread(outputs / (name + ".png")).size > 0
                and (outputs / (name + ".pdf")).read_bytes().startswith(b"%PDF-"),
                "Gráficas PNG y PDF válidas",
            )
    print(
        "Pruebas musicales, índice de 18 indicadores, gráficas y exportación Excel superados."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("single", "compare"), default=MODE)
    for name, value in [
        ("corpus", CORPUS_DIR),
        ("before", CORPUS_BEFORE),
        ("after", CORPUS_AFTER),
        ("output", OUTPUT_DIR),
    ]:
        parser.add_argument("--" + name, type=Path, default=Path(value))
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Ejecuta pruebas con partituras sintéticas",
    )
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    roots = [args.corpus] if args.mode == "single" else [args.before, args.after]
    roots = [p.resolve() for p in roots]
    out = args.output.resolve()
    if not all(p.is_dir() for p in roots):
        parser.error("Directorio de corpus inexistente")
    if any(p == out or out in p.parents for p in roots):
        parser.error("La salida debe ser una carpeta de informes separada del corpus")
    if args.mode == "compare" and GENERATE_EXCEL:
        try:
            import openpyxl
        except ImportError:
            parser.error(
                "Para generar los dos Excel, instala openpyxl: python -m pip install openpyxl"
            )
    if RANGE_SEVERITY not in ("WARNING", "ERROR", "INFO"):
        parser.error("RANGE_SEVERITY debe ser WARNING, ERROR o INFO")
    if not 0 < PLOT_LINEWIDTH or not np.isfinite(PLOT_LINEWIDTH):
        parser.error("PLOT_LINEWIDTH debe ser un número positivo finito")
    if MIN_MIDI > MAX_MIDI or F(str(RHYTHMIC_TOLERANCE)) < 0:
        parser.error("Límites MIDI o tolerancia inválidos")
    out.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=out / "execution.log",
        filemode="w",
        encoding="utf-8",
        level=logging.INFO,
        force=True,
    )
    config = {
        k: v
        for k, v in globals().items()
        if k.isupper() and isinstance(v, (str, bool, int, float))
    }
    config.update(
        mode=args.mode,
        roots=list(map(str, roots)),
        output=str(out),
        python=platform.python_version(),
    )
    config["versions"] = {}
    for package in (
        "music21",
        "lxml",
        "pandas",
        "numpy",
        "matplotlib",
        "tqdm",
        "openpyxl",
    ):
        try:
            config["versions"][package] = version(package)
        except PackageNotFoundError:
            config["versions"][package] = None
    logging.info("Configuración %s", config)
    if args.mode == "single":
        audit(roots[0], out, config)
    else:
        compare(
            audit(roots[0], out / "before", config),
            audit(roots[1], out / "after", config),
            out / "comparison",
        )
    print("Informes globales:", out)


if __name__ == "__main__":
    main()

# Para auditar un corpus:
# py musicxml_corpus_validator7.py --mode single --corpus "D:\TransFolk\corpus\original" --output "D:\TransFolk\reports\auditoria"
#
# Para comparar el corpus antes y después de la limpieza:
# py musicxml_corpus_validator7.py --mode compare --before "D:\TransFolk\corpus\original" --after "D:\TransFolk\corpus\cleaned" --output "D:\TransFolk\reports\comparacion"
