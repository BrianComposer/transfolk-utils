from pathlib import Path
from fractions import Fraction
from music21 import converter, stream, meter, key, metadata, note, harmony, duration, chord
from music21 import pitch as m21pitch



def get_part1_all_voices(input_stream):
    """
    Recibe un music21.stream.Stream y devuelve un music21.stream.Part.
    Para cada compás, si Voice 1 está vacía (solo silencios) pero hay música
    en Voice 2, 3 o 4, copia la primera Voice con contenido musical a Voice 1.
    """

    # 1. Obtener la primera parte
    parts = input_stream.getElementsByClass(stream.Part)
    if not parts:
        raise ValueError("El stream no contiene ninguna Part")

    original_part = parts[0]

    # 2. Comprobamos que la parte no este vacia
    orig_measures = list(original_part.getElementsByClass(stream.Measure))
    if len(orig_measures) == 0:
        raise Exception(f"⚠️ Sin compases detectados. Omitido.")

    # 3. Crear nueva Part de salida
    #new_part = stream.Part()
    #new_part.id = original_part.id
    #new_part.insert(0, original_part.getInstrument(returnDefault=True))
    new_part = stream.Part()
    if original_part.id != id(original_part):
        new_part.id = original_part.id
    new_part.insert(0, original_part.getInstrument(returnDefault=True))


    # 4. Iterar por compases
    for measure in original_part.getElementsByClass(stream.Measure):

        new_measure = stream.Measure(number=measure.number)

        # Copiar atributos (clave, compás, armadura, etc.)
        for attr in measure.flatten():
            pass  # (no-op, seguridad)

        if measure.timeSignature:
            new_measure.insert(0, measure.timeSignature)
        if measure.keySignature:
            new_measure.insert(0, measure.keySignature)
        if measure.clef:
            new_measure.insert(0, measure.clef)

        voices = list(measure.getElementsByClass(stream.Voice))

        # Si no hay voces explícitas, copiamos el contenido tal cual
        if not voices:
            for el in measure.notesAndRests:
                new_measure.append(el)
            new_part.append(new_measure)
            continue

        # Asegurar orden Voice 1, 2, 3, 4...
        voices.sort(key=lambda v: v.id if v.id is not None else 0)

        def voice_has_music(v):
            return any(n.isNote or (n.isChord and n.notes) for n in v.notes)

        # Voice 1
        voice1 = voices[0]

        if voice_has_music(voice1):
            # Caso normal: Voice 1 tiene música
            for el in voice1.notesAndRests:
                new_measure.append(el)

        else:
            # Voice 1 solo silencios → buscar fallback
            fallback_voice = None
            for v in voices[1:]:
                if voice_has_music(v):
                    fallback_voice = v
                    break

            if fallback_voice is not None:
                for el in fallback_voice.notesAndRests:
                    new_measure.append(el)
            else:
                # Todas las voces son silencios → copiar Voice 1 tal cual
                for el in voice1.notesAndRests:
                    new_measure.append(el)

        new_part.append(new_measure)

    return new_part

def copy_key_signature(score, new_part):
    try:
        orig_key = score.recurse().getElementsByClass(key.KeySignature)[0]
        new_part.insert(0.0, key.KeySignature(orig_key.sharps))
        #raise Exception(f"🎯 Armadura copiada: {orig_key.sharps} alteraciones.")
    except IndexError:
        raise Exception("⚠️ Sin armadura detectada (se omitirá).")
    except Exception as e:
        raise Exception(f"⚠️ Error leyendo armadura (se omitirá): {e}")

def trim_score(orig_measures):
    if not orig_measures:
        raise Exception(f"⚠️ solo compases vacíos, omitido.")

    # --- Eliminar compases iniciales vacíos o de solo silencios ---
    while orig_measures:
        first_measure = orig_measures[0]
        has_note = any(isinstance(el, (note.Note, chord.Chord)) for el in first_measure.notesAndRests)
        if not has_note:
            orig_measures.pop(0)
        else:
            break

    # --- Eliminar compases finales vacíos o de solo silencios ---
    while orig_measures:
        last_measure = orig_measures[-1]
        has_note = any(isinstance(el, (note.Note, chord.Chord)) for el in last_measure.notesAndRests)
        if not has_note:
            orig_measures.pop(-1)
        else:
            break

def trim_score2(orig_measures):
    if not orig_measures:
        raise Exception(f"⚠️ solo compases vacíos, omitido.")

    # --- Eliminar compases iniciales vacíos o de solo silencios ---
    while orig_measures:
        first_measure = orig_measures[0]
        has_note = any(isinstance(el, (note.Note, chord.Chord)) for el in first_measure.notesAndRests)
        if not has_note:
            orig_measures.pop(0)
        else:
            break

    # --- Eliminar compases finales vacíos o de solo silencios ---
    while orig_measures:
        last_measure = orig_measures[-1]
        has_note = any(isinstance(el, (note.Note, chord.Chord)) for el in last_measure.notesAndRests)
        if not has_note:
            orig_measures.pop(-1)
        else:
            break
    return orig_measures
    # ============================================================
    # NUEVA FUNCIONALIDAD (corregida):
    # Si queda un "bloque musical" muy corto seguido de un bloque
    # largo de compases vacíos, eliminar ambos y repetir.
    # ============================================================

    MIN_EMPTY_BLOCK = 2          # "varios compases vacíos" = 2 o más
    MAX_SHORT_MEASURES = 2       # cuántos compases con notas consideramos "suelto"
    MAX_SHORT_NOTES = 4          # cuántas notas totales consideramos "suelto"

    def note_count(m):
        return sum(1 for el in m.notesAndRests if isinstance(el, (note.Note, chord.Chord)))

    def is_empty_measure(m):
        return note_count(m) == 0

    # Repetir por si hay más de un "arranque falso"
    while True:
        if not orig_measures:
            raise Exception(f"⚠️ solo compases vacíos, omitido.")

        # 1) Primer bloque musical (desde 0 hasta antes del primer bloque largo de silencios)
        i = 0
        short_measures = 0
        short_notes = 0

        # Consumir compases NO vacíos iniciales (bloque musical inicial)
        while i < len(orig_measures) and not is_empty_measure(orig_measures[i]):
            short_measures += 1
            short_notes += note_count(orig_measures[i])
            i += 1

        # Si no hay música al principio, no tiene sentido (ya debería estar trimmeado)
        if short_measures == 0:
            break

        # 2) Contar bloque de compases vacíos que viene justo después
        j = i
        empty_len = 0
        while j < len(orig_measures) and is_empty_measure(orig_measures[j]):
            empty_len += 1
            j += 1

        # 3) Regla: si el bloque musical es "muy corto" y va seguido de un silencio largo,
        # eliminar bloque musical + silencio, y volver a evaluar desde el nuevo inicio.
        if empty_len >= MIN_EMPTY_BLOCK and short_measures <= MAX_SHORT_MEASURES and short_notes <= MAX_SHORT_NOTES:
            # eliminamos [0 : j)
            orig_measures[:] = orig_measures[j:]

            # tras recortar, vuelve a limpiar silencios iniciales por si quedaron
            while orig_measures:
                first_measure = orig_measures[0]
                has_note = any(isinstance(el, (note.Note, chord.Chord)) for el in first_measure.notesAndRests)
                if not has_note:
                    orig_measures.pop(0)
                else:
                    break

            continue

        break

    return orig_measures

def clean_sparse_measures(measures, density_threshold=0.35):
    """
    Limpia una lista de compases eliminando compases con baja densidad de notas
    rodeados de silencios o compases vacíos.

    Parameters
    ----------
    measures : list[music21.stream.Measure]
    density_threshold : float

    Returns
    -------
    list[music21.stream.Measure]
    """

    # -----------------------------
    # FUNCIONES AUXILIARES
    # -----------------------------

    def measure_duration(m):
        if m.barDuration:
            return float(m.barDuration.quarterLength)
        return sum(el.quarterLength for el in m.notesAndRests)

    def note_duration(m):
        return sum(el.quarterLength for el in m.notes)

    def density(m):
        total = measure_duration(m)
        if total == 0:
            return 0
        return note_duration(m) / total

    def is_empty(m):
        return len(m.notesAndRests) == 0

    def only_rests(m):
        if len(m.notesAndRests) == 0:
            return False
        return all(isinstance(el, note.Rest) for el in m.notesAndRests)

    def has_notes(m):
        return len(m.notes) > 0

    def low_density(m):
        return density(m) < density_threshold

    # ---------------------------------
    # PASO 1–3 eliminación compases sparse
    # ---------------------------------

    cleaned = []

    for i, m in enumerate(measures):

        left = measures[i - 1] if i > 0 else None
        right = measures[i + 1] if i < len(measures) - 1 else None

        remove = False

        if low_density(m):

            # -------------------------
            # caso último compás
            # -------------------------
            if i == len(measures) - 1:
                if left and only_rests(left):
                    remove = True

            else:

                # condición derecha
                right_silent = right and (only_rests(right) or is_empty(right))

                # condición izquierda silenciosa
                left_silent = left and (only_rests(left) or is_empty(left))

                # condición izquierda con notas
                left_has_notes = left and has_notes(left)

                # regla 1
                if right_silent and not left_has_notes:
                    remove = True

                # regla 2
                if left_silent:
                    remove = True

        if not remove:
            cleaned.append(m)

    # ---------------------------------
    # PASO 4 eliminar compases vacíos
    # ---------------------------------

    cleaned = [m for m in cleaned if not is_empty(m)]

    # ---------------------------------
    # PASO 5 eliminar compases solo silencios
    # ---------------------------------

    cleaned = [m for m in cleaned if not only_rests(m)]

    return cleaned

def estimate_list_time_signatures(orig_measures):
    time_signatures = []
    for m in orig_measures:
        total = 0.0
        for el in m.notesAndRests:
            if isinstance(el, harmony.ChordSymbol):
                continue
            if is_grace(el):
                continue
            try:
                total += float(el.quarterLength)
            except Exception:
                pass
        if total > 0:
            time_signatures.append(calculate_time_signature(total))

    if not time_signatures:
        raise Exception(f"⚠️ sin contenido rítmico (tras ignorar graces). Omitido.")

    return time_signatures

def looks_like_grace(el) -> bool:
    """
    Heurística robusta: en music21, una grace suele tener duration.isGrace True o quarterLength 0
    (ojo: hay notas normales con ql=0 en casos raros, pero esto suele ser correcto para MusicXML).
    """
    try:
        if hasattr(el, "duration") and getattr(el.duration, "isGrace", False):
            return True
    except Exception:
        pass
    try:
        if hasattr(el, "quarterLength") and float(el.quarterLength) == 0.0:
            # Muchos MusicXML marcan grace como ql=0
            return True
    except Exception:
        pass
    return False

def is_grace(el, epsilon=1e-5):
    """
    Detecta si un elemento musical (Note o Chord) es grace note.

    Parámetros:
        el: objeto music21 (Note o Chord)
        epsilon: tolerancia para detectar duraciones casi cero

    Devuelve:
        True si se considera grace note, False en caso contrario
    """

    # Solo tiene sentido para notas o acordes
    if not isinstance(el, (note.Note, chord.Chord, note.Unpitched)):
        return False

    # -------------------------------------------------
    # 1. Método oficial de music21
    # -------------------------------------------------
    try:
        if el.duration.isGrace:
            return True
    except Exception:
        pass

    # -------------------------------------------------
    # 2. Duración exactamente cero
    # -------------------------------------------------
    try:
        if el.quarterLength == 0:
            return True
    except Exception:
        pass

    # -------------------------------------------------
    # 3. Duración casi cero (artefacto OMR)
    # -------------------------------------------------
    try:
        if abs(float(el.quarterLength)) < epsilon:
            return True
    except Exception:
        pass

    # -------------------------------------------------
    # 4. Tipo de duración extraño
    # -------------------------------------------------
    try:
        if el.duration.type == 'zero':
            return True
    except Exception:
        pass

    # -------------------------------------------------
    # 5. Duración no ligada al flujo métrico
    # -------------------------------------------------
    try:
        if hasattr(el.duration, "linked") and el.duration.linked is False:
            if el.quarterLength == 0:
                return True
    except Exception:
        pass

    # -------------------------------------------------
    # 6. Grace implícita detectada en XML
    # (music21 guarda flag en duration._components)
    # -------------------------------------------------
    try:
        if hasattr(el.duration, "_components"):
            for comp in el.duration._components:
                if hasattr(comp, "isGrace") and comp.isGrace:
                    return True
    except Exception:
        pass

    return False

def ql_to_frac(x: float) -> Fraction:
    return Fraction(x).limit_denominator(96)

def calculate_time_signature(measure_len: float):
    # Falta poder distinguir un 3/4de un 6/8

    candidates = [
        (1,4),(2,4),(3,4),(4,4),(5,4),(6,4),(7,4),(8,4),(9,4),(10,4),
        (11,4),(12,4),(13,4),(14,4),(15,4),(16,4),(17,4),(18,4),(19,4),(20,4),
        (1,8),(3,8),(5,8),(6,8),(7,8),(9,8),(11,8),(12,8),(13,8),
        (14,8),(15,8),(17,8),(19,8),(21,8),(23,8),(25,8),(27,8),(29,8),
        (9,16),(11,16),(13,16),(15,16),(17,16),(19,16),(21,16),(23,16),(25,16)
    ]

    try:
        measure_len = float(measure_len)

        def bar_len(n, d):
            return 4 * n / d

        num, den = min(
            candidates,
            key=lambda s: abs(measure_len - bar_len(*s))
        )

        return meter.TimeSignature(f"{num}/{den}")

    except Exception as e:
        print(f"Error al calcular el time signature {measure_len}: {e}")
        return None

def expected_len_from_ts(ts: meter.TimeSignature) -> Fraction:
        return ql_to_frac(ts.numerator * (4 / ts.denominator))

def list_musicxml_files(root: Path):
    return [p for p in root.rglob("*")
            if p.is_file() and p.suffix.lower() in (".xml", ".mxl", ".musicxml")]

def closest_allowed(frac_dur: Fraction, allowed_durations) -> Fraction:
    allowed_fracs = [ql_to_frac(d) for d in allowed_durations]
    return min(allowed_fracs, key=lambda a: abs(a - frac_dur))

def clamp_midi(midi_min, midi_max, midi_val: int) -> int:
    while midi_val < midi_min:
        midi_val += 12
    while midi_val > midi_max:
        midi_val -= 12
    return midi_val

def clamp_pitch_octave(p: m21pitch.Pitch, midi_min: int, midi_max: int) -> m21pitch.Pitch:
    """
    Devuelve un Pitch con el MISMO nombre (step + accidental),
    ajustando solo la octava para que su MIDI caiga en [midi_min, midi_max].
    """
    # new_p = p.clone()
    new_p = m21pitch.Pitch(p.nameWithOctave)

    while new_p.midi < midi_min:
        new_p.octave += 1

    while new_p.midi > midi_max:
        new_p.octave -= 1

    return new_p

def create_grace_note(el, midi_min, midi_max):
    midi_val=60
    if isinstance(el, note.Note):
        midi_val = clamp_pitch_octave(el.pitch, midi_min, midi_max)
    elif isinstance(el, chord.Chord):
        top_pitch = max(el.pitches, key=lambda p: p.midi)
        midi_val = clamp_midi(midi_min, midi_max, int(top_pitch.midi))
    elif isinstance(el, note.Unpitched):
        midi_val=60
        try:
            top_pitch = max(el.pitches, key=lambda p: p.midi)
            midi_val = clamp_midi(midi_min, midi_max, int(top_pitch.midi))
        except Exception:
            pass
        try:
            midi_val = el.displayName
        except Exception:
            pass
    gn = note.Note(midi_val).getGrace()
    tipo = '16th'  # Forzamos la duracion del grace a semicorcheas
    gn = note.Note(midi_val, type=tipo).getGrace()
    gn.duration.slash = True  # barra diagonal
    return gn

def create_note_or_rest(el, dur_q, midi_min, midi_max, respect_ties, dots, triplet, figure, figure_triplet):

    # Rest
    if isinstance(el, note.Rest):
        if triplet==3:
            n = note.Rest()
            n.duration.type = figure
            n.duration.dots = dots
            n.duration.appendTuplet(duration.Tuplet(3, 2, figure_triplet))
        else:
            n = note.Rest(quarterLength=dur_q)
        return n

    # Note
    elif isinstance(el, note.Note):
        # midi_val = clamp_midi(int(el.pitch.midi))
        p = clamp_pitch_octave(el.pitch, midi_min, midi_max)

        if triplet==3:
            n = note.Note(p)
            n.duration.type = figure
            n.duration.dots = dots
            n.duration.appendTuplet(duration.Tuplet(3, 2, figure_triplet))
        else:
            n = note.Note(p, quarterLength=dur_q)
        if respect_ties:
            n.tie=el.tie
        return n

    # Chord -> top pitch only
    elif isinstance(el, chord.Chord):
        top_pitch = max(el.pitches, key=lambda p: p.midi)
        midi_val = clamp_midi(midi_min, midi_max, int(top_pitch.midi))

        if triplet==3:
            n = note.Note(midi_val)
            n.duration.type = figure
            n.duration.dots = dots
            n.duration.appendTuplet(duration.Tuplet(3, 2, figure_triplet))
        else:
            n = note.Note(midi_val, quarterLength=dur_q)

        if respect_ties:
            n.tie=el.tie
        return n

    elif isinstance(el, note.Unpitched):
        midi_val = el.displayName
        if triplet==3:
            n = note.Note(midi_val)
            n.duration.type = figure
            n.duration.dots = dots
            n.duration.appendTuplet(duration.Tuplet(3, 2, figure_triplet))
        else:
            n = note.Note(midi_val, quarterLength=dur_q)
        if respect_ties:
            n.tie = el.tie
        return n

def sort_anacruse(elems):
    rests = [e for e in elems if isinstance(e, note.Rest)]
    notes = [e for e in elems if isinstance(e, note.Note)]

    if rests and notes:
        elems[:] = rests + notes
        return True
    else:
        return False

def fill_anacruse(elems, exp_len):
    rests = [e for e in elems if isinstance(e, note.Rest)]
    notes = [e for e in elems if isinstance(e, note.Note)]

    #Comprueba si a la anacrusa le faltan silencios
    suma = 0
    for rest in rests:
        suma = suma + rest.quarterLength
    for nota in notes:
        suma = suma + nota.quarterLength
    dif = exp_len-suma
    if dif>0:
        rests.insert(0, note.Rest(quarterLength=dif))
        print(f"🟢 c. Silencios añadidos a anacrusa.")


    if rests and notes:
        elems[:] = rests + notes
        print(f"🟢 c. Silencios reordenados en anacrusa.")
        return True
    else:
        return False

def sum_total_len_mesure(elems):
    total_len = Fraction(0, 1)
    for e in elems:
        if not is_grace(e):
            try:
                total_len += ql_to_frac(e.quarterLength)
            except Exception:
                pass

    return total_len

def remove_last_note_tie(events):
    """
    Elimina el tie de la última nota de una lista de notas/silencios.

    Parameters
    ----------
    events : list[music21.note.Note | music21.note.Rest]

    Returns
    -------
    list
        La misma lista con el tie eliminado si la última nota lo tenía.
    """

    last_note = None

    for el in reversed(events):
        if isinstance(el, note.Note):
            last_note = el
            break

    if last_note and last_note.tie is not None:
        last_note.tie = None

    return events

def clean_invalid_ties(measures):
    """
    Recorre una lista de music21.stream.Measure (monofónicos) y elimina ligaduras incorrectas.
    """
    modified = False

    # Recopilar elementos sin alterar el activeSite de los compases originales
    elements = [
        el
        for m in measures
        for el in m.recurse().getElementsByClass(note.GeneralNote)
    ]

    if not elements:
        return False

    for i, n in enumerate(elements):
        if not n.isNote or n.tie is None:
            continue

        prev_n = elements[i - 1] if i > 0 else None
        next_n = elements[i + 1] if i < len(elements) - 1 else None

        # Comprobar si la ligadura hacia delante es válida
        valid_forward = (
            next_n is not None
            and next_n.isNote
            and n.pitch == next_n.pitch
            and next_n.tie is not None
            and next_n.tie.type in ("stop", "continue")
        )

        # Comprobar si la ligadura hacia atrás es válida
        valid_backward = (
            prev_n is not None
            and prev_n.isNote
            and n.pitch == prev_n.pitch
            and prev_n.tie is not None
            and prev_n.tie.type in ("start", "continue")
        )

        if n.tie.type == "start" and not valid_forward:
            n.tie = None
            modified = True

        elif n.tie.type == "stop" and not valid_backward:
            n.tie = None
            modified = True

        elif n.tie.type == "continue":
            if not valid_backward and not valid_forward:
                n.tie = None
                modified = True
            elif not valid_forward:
                n.tie.type = "stop"
                modified = True
            elif not valid_backward:
                n.tie.type = "start"
                modified = True

    return modified

def fix_edge_time_signatures(measures):

    if not measures or len(measures) < 2:
        return measures

    # -----------------------------
    # Helpers
    # -----------------------------
    def get_ts(measure):
        ts_list = measure.flatten().getElementsByClass(meter.TimeSignature)

        # Caso sin TimeSignature explícita
        if len(ts_list) == 0:
            print("Compás sin TS!!!!!!!!!!!")
            ts = meter.TimeSignature("4/4")
            measure.timeSignature = ts
            return ts

        # Asegurar que coges la primera real por offset
        ts_list = sorted(ts_list, key=lambda x: x.offset)

        return ts_list[0]

    def measure_duration(measure):
        return sum(el.quarterLength for el in measure.notesAndRests)

    def measure_end_offset(measure):
        if not measure.notesAndRests:
            return 0.0
        return max(el.offset + el.quarterLength for el in measure.notesAndRests)

    def ts_duration(ts):
        return ts.barDuration.quarterLength

    def add_rest_left(measure, dur):
        if dur <= 0:
            return

        # desplazar contenido
        for el in measure.notesAndRests:
            el.offset += dur

        # insertar silencio al inicio
        r = note.Rest(quarterLength=dur)
        measure.insert(0.0, r)

    def add_rest_right(measure, dur):
        if dur <= 0:
            return

        # calcular final REAL del compás
        end = measure_end_offset(measure)

        # insertar justo al final
        r = note.Rest(quarterLength=dur)
        measure.insert(end, r)

    # -----------------------------
    # PRIMER COMPÁS
    # -----------------------------
    first = measures[0]
    second = measures[1]

    ts_first = get_ts(first)
    ts_second = get_ts(second)

    dur_first = ts_first.barDuration.quarterLength
    dur_second = ts_second.barDuration.quarterLength

    #if (dur_first < dur_second) and (dur_first in [1.0, 1.5]):
    if (dur_first < dur_second) and (measure_duration(first) < dur_second - 1e-6):
        first.timeSignature = meter.TimeSignature(ts_second.ratioString)

        target_dur = ts_duration(ts_second)
        current_dur = measure_duration(first)
        missing = target_dur - current_dur

        if missing > 1e-6:
            add_rest_left(first, missing)

    # -----------------------------
    # ÚLTIMO COMPÁS
    # -----------------------------
    last = measures[-1]
    penultimate = measures[-2]

    ts_last = get_ts(last)
    ts_prev = get_ts(penultimate)

    if ts_last.ratioString != ts_prev.ratioString:
        dur_last = ts_duration(ts_last)
        dur_prev = ts_duration(ts_prev)

        if dur_last < dur_prev:
            last.timeSignature = meter.TimeSignature(ts_prev.ratioString)
            ts_last = last.timeSignature

    # asegurar completitud SIEMPRE
    target_dur_last = ts_duration(ts_last)
    current_dur_last = measure_duration(last)

    missing_last = target_dur_last - current_dur_last

    if missing_last > 1e-6:
        add_rest_right(last, missing_last)

    return measures




def normalize_musicxml_corpus(
    data_dir,
    output_dir,
    allowed_durations,
    overwrite=False,
    delete_grace_notes=True,
    midi_min=57,
    midi_max=83,
    create_title=False,
    respect_time_signature_changes=False,
    respect_ties=True,
    verbose = False
):
    """
    Limpieza y normalización métrica y rítmica avanzada de corpus MusicXML.

    Fix importante:
    - Las grace notes NO se cuantizan, NO cuentan para el tiempo del compás y NO deben avanzar offsets.
      Si se preservan (delete_grace_notes=False), se insertan como objetos grace puros (duración métrica 0).
    """

    # -------------------------------------------------------------------------
    # Main
    # -------------------------------------------------------------------------
    data_dir = Path(data_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"🔤 DATA NORMALIZATION: {data_dir}")

    # Obtiene todas los xml del directorio
    files = list_musicxml_files(data_dir)
    print(f"🎼 Archivos detectados: {len(files)}")

    total_read = 0
    total_processed = 0
    total_ignored = 0
    total_errors = 0
    total_saved = 0

    summary = {
        "data_dir": str(data_dir),
        "output_dir": str(output_dir),
        "files_found": len(files),
        "files": [],
        "totals": {
            "read": 0,
            "processed": 0,
            "ignored": 0,
            "errors": 0,
            "saved": 0
        }
    }
    #counter = 0
    #for src in files:
        #counter += 1
        #print(f"──────────────────────────────────────────────")
        #print(f"Procesando ({counter}/{len(files)}): {src.name}")

    from tqdm import tqdm

    for src in tqdm(files, desc="Normalizando", unit="archivo"):
        file_summary = {
            "file": src.name,
            "status": None,
            "output": None,
            "messages": [],
            "modified": False
        }

        out_path = output_dir / src.name
        if out_path.exists() and not overwrite:
            if verbose: print(f"⏭️ Ya existe en salida y overwrite=False → omitido: {out_path.name}")
            total_ignored += 1
            file_summary["status"] = "ignored"
            file_summary["messages"].append(f"Ya existe en salida y overwrite=False: {out_path.name}")
            summary["files"].append(file_summary)
            continue

        try:
            score = converter.parse(src)
            total_read += 1
        except Exception as e:
            if verbose: print(f"⛔ Error al leer {src.name}: {e}")
            total_errors += 1
            file_summary["status"] = "error"
            file_summary["messages"].append(f"Error al leer: {e}")
            summary["files"].append(file_summary)
            continue

        # 1. Crea la partitura nueva
        new_score = stream.Score()
        new_part = stream.Part()
        measures = []

        # 2. Copia el Título = nombre del archivo
        if create_title:
            if new_score.metadata is None:
                new_score.insert(0, metadata.Metadata())
            new_score.metadata.title = src.stem

        # 3. Copiar armadura
        try:
            copy_key_signature(score, new_part)
        except Exception as e:
            if verbose: print(f"{e}")
            total_ignored += 1
            file_summary["status"] = "ignored"
            file_summary["messages"].append(f"{e}")
            summary["files"].append(file_summary)
            continue


        # 4. Obtener primera parte, revisando las voces 2, 3 y 4
        try:
            orig_part = get_part1_all_voices(score)
        except Exception as e:
            if verbose: print(f"⚠️ {src.name}: Error obteniendo parts ({e}). Omitido.")
            total_ignored += 1
            file_summary["status"] = "ignored"
            file_summary["messages"].append(f"Error obteniendo parts: {e}")
            summary["files"].append(file_summary)
            continue


        # 5.A.  Eliminar compases iniciales/finales vacíos o de solo silencios ---
        orig_measures=[]
        try:
            orig_measures = list(orig_part.getElementsByClass(stream.Measure))
            orig_measures = trim_score2(orig_measures)
        except Exception as e:
            if verbose: print(f"⚠️ {src.name}: Error eliminando compases vacios ({e}). Omitido.")
            total_ignored += 1
            file_summary["status"] = "ignored"
            file_summary["messages"].append(f"Error eliminando compases vacios: {e}")
            summary["files"].append(file_summary)
            continue

        # 5.A.  Eliminar compases con muy baja densidad de notas/notas sueltas ---
        try:
            orig_measures = clean_sparse_measures(orig_measures, density_threshold=0.35)
        except Exception as e:
            if verbose: print(f"⚠️ {src.name}: Error eliminando compases vacios ({e}). Omitido.")
            total_ignored += 1
            file_summary["status"] = "ignored"
            file_summary["messages"].append(f"Error eliminando compases con baja densidad: {e}")
            summary["files"].append(file_summary)
            continue




        # 6. Estimar TIME SIGNATURE global (ignorando grace notes para el cálculo de longitudes) ---
        ts_to_use = ""
        time_signatures = []
        try:
            # ts_to_use, exp_len = estimate_time_signature(score, orig_measures)
            time_signatures = estimate_list_time_signatures(orig_measures)
            # new_part.insert(0.0, meter.TimeSignature(ts_to_use.ratioString))
            # print(f"✅ Compás asignado: {ts_to_use.ratioString} (duración esperada {float(exp_len):.2f})")
        except Exception as e:
            if verbose: print(f"⚠️ {src.name}: Error estimando la lista global de TS ({e}). Omitido.")
            total_ignored += 1
            file_summary["status"] = "ignored"
            file_summary["messages"].append(f"Error estimando la lista global de TS: {e}")
            summary["files"].append(file_summary)
            continue


        modified = False

        # ---------------------------------------------------------------------
        # 7. Procesar todos los compases
        # ---------------------------------------------------------------------

        for mi, m in enumerate(orig_measures):
            new_measure = stream.Measure(number=mi+1)
            elems = []
            ts_mes=None

            #Detectamos cambios de Time signature
            try:
                if len(m.flatten().getElementsByClass("TimeSignature"))==0:
                    #Si el compás no tiene definida el time signature, asignamos el estimado
                    ts_mes=time_signatures[mi]
                    new_measure.insert(0.0, meter.TimeSignature(ts_mes.ratioString))
                else:
                    ts_mes = m.flatten().getElementsByClass("TimeSignature")[0]
                    if ts_mes.ratioString!=time_signatures[mi].ratioString:
                        ts_mes=time_signatures[mi]
                        if verbose: print(f"🔧 TS inconsistente. Asignamos: {ts_mes.ratioString}")
                        file_summary["messages"].append(
                            f"TS inconsistente en compás {m.number}. Asignamos: {ts_mes.ratioString}"
                        )
                    new_measure.insert(0.0, meter.TimeSignature(ts_mes.ratioString))

            except Exception as e:
                if verbose: print(f"Error al acceder a la time signature {e}")
                file_summary["messages"].append(f"Error al acceder a la time signature: {e}")
                pass
            exp_len = expected_len_from_ts(ts_mes)

            # 8. Metemos notas, silencios y si procede notas de paso
            buf_len = Fraction(0/1)
            for el in m.notesAndRests:
                if isinstance(el, harmony.ChordSymbol):
                    continue

                grace = is_grace(el)
                if grace:
                    # -------------------------
                    # GRACE NOTES (NO CUANTIZAR)
                    # -------------------------
                    if delete_grace_notes:
                        modified = True
                        file_summary["messages"].append(
                            f"Grace note eliminada en compás {m.number}"
                        )
                        continue
                    else:
                        gn = create_grace_note(el, midi_min, midi_max)
                        elems.append(gn)
                        continue
                else:
                    # -------------------------
                    # NOTAS Y SILENCIOS (cuantizar)
                    # -------------------------

                    #Chapuza para arreglar el problema de los triplets con puntillo
                    triplet = 0 #para evitar el fallo de triplets con puntillo
                    dots = el.duration.dots
                    figure=""
                    figureTriplet=""
                    if len(el.duration.tuplets)>0:
                        if el.duration.tuplets[0].numberNotesActual == 3:
                            triplet = 3
                            figure=el.duration.type
                            figureTriplet=el.duration.tuplets[0].durationActual.type

                    # Aproxima la duracion a las duraciones permitidas
                    dur_frac = ql_to_frac(float(el.quarterLength))
                    dur_q = closest_allowed(dur_frac, allowed_durations)
                    if abs(dur_q - dur_frac) > Fraction(1, 1000):
                        if verbose: print(f"🔧 c.{m.number}: dur {float(dur_frac):.6f} ajustada a {float(dur_q):.6f}")
                        modified = True
                        file_summary["messages"].append(
                            f"c.{m.number}: dur {float(dur_frac):.6f} ajustada a {float(dur_q):.6f}"
                        )
                    if buf_len<exp_len:
                        if el.duration.type!="inexpressible" and el.style.hideObjectOnPrint==False:

                            elems.append(create_note_or_rest(el, dur_q, midi_min, midi_max, respect_ties, dots, triplet, figure, figureTriplet))
                            buf_len = buf_len + dur_q
                        else:
                            if verbose: print(f"⚠️ c.{m.number}: elemento no visible excluído.")
                    else:
                        if verbose: print(f"⚠️ c.{m.number} lleno: dur {float(dur_q):.6f} excluída.")


            # =====================================================
            # 9. PRIMER COMPÁS: reordenar ANACRUSA
            # =====================================================
            if mi == 0 and len(elems) > 0:
                if sort_anacruse(elems):
                    modified = True
                    if verbose: print(f"🟢 c. Silencios reordenados en anacrusa.")
                    file_summary["messages"].append("Primer compás: anacrusa reordenada")


            # 10. Calcular la Longitud total del compas (sin contar graces) ---
            total_len = sum_total_len_mesure(elems)

            # =====================================================
            # 11 ULTIMO COMPÁS: revisar ties
            # =====================================================
            if mi == len(orig_measures) and len(elems) > 1:
                elems= remove_last_note_tie(elems)
                file_summary["messages"].append("Último compás: revisión de ties aplicada")



            for e in elems:
                new_measure.append(e)

            measures.append(new_measure)





        # =====================================================
        # 12 COMPROBAR LIGADURAS INCONEXAS
        # =====================================================
        clean_invalid_ties(measures)
        # --- Guardar ---

        # =====================================================
        # 13 Detectar y corregir todas las anacrusas, inicio, fin
        # =====================================================
        measures = fix_edge_time_signatures(measures)


        new_part.append(measures)

        new_score.append(new_part)
        try:
            new_score.write('musicxml', fp=str(out_path).replace(".mxl",".xml"))
            if verbose: print(f"💾 Guardado → {out_path.name}")
            total_saved += 1
            total_processed += 1

            file_summary["status"] = "saved"
            file_summary["output"] = str(out_path).replace(".mxl",".xml")
            file_summary["modified"] = modified
            summary["files"].append(file_summary)
        except Exception as e:
            if verbose: print(f"❌ Error guardando {out_path.name}: {e}")
            total_errors += 1
            file_summary["status"] = "error"
            file_summary["messages"].append(f"Error guardando {out_path.name}: {e}")
            summary["files"].append(file_summary)

    # --- Informe final ---
    print("\n═══════════════════════════════════════════════")
    print("📊 INFORME FINAL")
    print(f" Archivos encontrados:   {len(files)}")
    print(f" Leídos correctamente:   {total_read}")
    print(f" Procesados y guardados: {total_processed}")
    print(f" Ignorados:              {total_ignored}")
    print(f" Errores:                {total_errors}")
    print(f" Archivos escritos:      {total_saved}")
    print("═══════════════════════════════════════════════")
    print("✅ Limpieza de corpus completada.")

    summary["totals"]["read"] = total_read
    summary["totals"]["processed"] = total_processed
    summary["totals"]["ignored"] = total_ignored
    summary["totals"]["errors"] = total_errors
    summary["totals"]["saved"] = total_saved

    return summary

