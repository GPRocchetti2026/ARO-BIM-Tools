# -*- coding: utf-8 -*-
"""Detecta número y nombre de hoja en cada página de un PDF de asesor.

Casos contemplados:
  1. El rótulo tiene campo de nombre de hoja -> se usa ese texto.
  2. El rótulo no tiene nombre -> se usa el título del dibujo principal
     (el título más grande de la hoja).
  3. Varios títulos de igual tamaño -> nombre general por disciplina y tipo
     (PLUMBING DETAILS, ELECTRICAL RISERS...), marcado para revisar.
"""
from __future__ import unicode_literals

import re

import pdftext

# M-101, SA.0, SED.1, SCV, S0, S.01, S02-M, S.01-S, A1.01A...
NUMBER_RX = re.compile(r'^[A-Z]{1,4}[-. ]?\d{0,4}(?:[.-][A-Z0-9]{1,4})*[A-Z]?$')

DISCIPLINES = [
    ('FP', 'FIRE PROTECTION'), ('FA', 'FIRE ALARM'), ('LS', 'LIFE SAFETY'),
    ('M', 'MECHANICAL'), ('E', 'ELECTRICAL'), ('P', 'PLUMBING'),
    ('S', 'STRUCTURAL'), ('C', 'CIVIL'), ('L', 'LANDSCAPE'),
    ('A', 'ARCHITECTURAL'), ('I', 'INTERIORS'), ('T', 'TELECOM'),
    ('G', 'GENERAL'), ('K', 'KITCHEN'),
]


class Sheet(object):
    def __init__(self, page, number, name, source, note=''):
        self.page = page        # 1, 2, 3...
        self.number = number
        self.name = name
        self.source = source    # 'rótulo' | 'título' | 'varios títulos' | '-'
        self.note = note        # motivo para revisar, vacío si está OK

    def __repr__(self):
        return '<Sheet p%d %s | %s | %s %s>' % (self.page, self.number, self.name, self.source, self.note)


def _letters(text):
    return len(re.findall(r'[A-Za-z]', text))


def _clean(text):
    return re.sub(r'\s+', ' ', text).strip(' .:-')


def _boilerplate(pages):
    """Textos que se repiten en la misma posición en casi todas las hojas (rótulo fijo)."""
    if len(pages) < 3:
        return set()
    count = {}
    for _, items in pages:
        seen = set()
        for it in items:
            key = (it['text'], round(it['x'], 2), round(it['y'], 2))
            if key not in seen:
                seen.add(key)
                count[key] = count.get(key, 0) + 1
    limit = max(3, int(len(pages) * 0.8 + 0.5))
    return set(k for k, c in count.items() if c >= limit)


def _key(it):
    return (it['text'], round(it['x'], 2), round(it['y'], 2))


def _in_corner(it):
    return it['x'] > 0.6 and it['y'] < 0.35


def _signature(number):
    """Forma del número sin los dígitos: S1-M y S2-M -> S0-M."""
    return re.sub(r'\d+', '0', number.strip())


def _pick_by_family(items, sigs, used):
    """Hoja sin rótulo: elige el código con el mismo formato que los números de las otras hojas."""
    cands = [it for it in items
             if not it['rot'] and NUMBER_RX.match(it['text'].strip())
             and re.search(r'\d', it['text'])
             and _signature(it['text']) in sigs and it['text'].strip() not in used]
    return max(cands, key=lambda it: it['size']) if cands else None


def _find_number(items, label):
    """(texto del número, aviso). Aviso vacío si salió del rótulo."""
    cands = [it for it in items
             if not it['rot'] and NUMBER_RX.match(it['text'].strip())
             and re.search(r'[A-Z]', it['text'])]
    # Códigos con dígitos primero; solo letras (ej. SCV) solo si no hay otro
    with_digit = [it for it in cands if re.search(r'\d', it['text'])]
    corner_digit = [it for it in with_digit if _in_corner(it)]
    corner_any = [it for it in cands if _in_corner(it)]
    pool = corner_digit or corner_any
    note = ''
    if not pool:
        pool = with_digit or cands
        note = 'Sin rótulo: número tomado del dibujo'
    if not pool:
        return None, ''
    # El número de hoja es el texto "tipo código" más grande
    best = max(pool, key=lambda it: it['size'])
    # Si la etiqueta de página termina con un código que también está en la hoja, se prioriza ese
    tail = re.search(r'([A-Z]{1,4}[-. ]?\d{0,4}(?:[.-][A-Z0-9]{1,4})*[A-Z]?)\s*$', label or '')
    if tail:
        same = [it for it in pool if it['text'].strip() == tail.group(1)
                and it['size'] >= best['size'] * 0.9]
        if same:
            best = same[0]
    return best, note


def _titleblock_name(items, num, boiler):
    """Nombre de hoja escrito en el rótulo, cerca del número."""
    cands = []
    for it in items:
        if it is num or it['rot'] or _key(it) in boiler:
            continue
        if _letters(it['text']) < 3 or it['text'].strip().endswith(':'):
            continue
        dx = abs(it['x'] - num['x'])
        dy = it['y'] - num['y']
        if dx < 0.06 and -0.01 < dy < 0.09 and num['size'] * 0.2 < it['size'] < num['size'] * 0.9:
            cands.append(it)
    if not cands:
        return None
    top = max(c['size'] for c in cands)
    lines = [c for c in cands if c['size'] >= top * 0.9]
    lines.sort(key=lambda c: -c['y'])
    return _clean(' '.join(c['text'] for c in lines))


def _drawing_titles(items, num, boiler):
    cands = []
    for it in items:
        if it is num or it['rot'] or _key(it) in boiler:
            continue
        t = it['text'].strip()
        if _letters(t) < 4 or len(t) > 60 or t.endswith(':') or t.startswith('('):
            continue
        if re.search(r'\d+\s*/\s*\d+"|SCALE', t, re.I):
            continue
        # Sello de ploteo de AutoCAD ("10/30/2026 11:32:19 AM, DWG To PDF.pc3") y rutas de archivo
        if re.search(r'\d{1,2}:\d{2}|\.pc3|\.dwg|[A-Z]:\\', t, re.I):
            continue
        cands.append(it)
    if not cands:
        return []
    top = max(c['size'] for c in cands)
    titles = [c for c in cands if c['size'] >= top * 0.95]
    titles.sort(key=lambda c: (-c['y'], c['x']))
    out = []
    for c in titles:
        t = _clean(c['text'])
        if t not in out:
            out.append(t)
    return out


def discipline(number):
    head = re.match(r'[A-Z]+', number or '')
    head = head.group(0) if head else ''
    for prefix, name in DISCIPLINES:
        if head.startswith(prefix):
            return name
    return ''


def _generic_name(titles, number):
    disc = discipline(number)
    up = [t.upper() for t in titles]
    if all('RISER' in t for t in up):
        return (disc + ' RISERS').strip()
    if all('DIAGRAM' in t for t in up):
        return (disc + ' DIAGRAMS').strip()
    if all('SCHEDULE' in t for t in up):
        return (disc + ' SCHEDULES').strip()
    plans = [t for t in titles if re.search(r'\bPLAN\b', t, re.I)]
    if len(plans) == 1:
        return plans[0]
    if len(titles) >= 3 or any('DETAIL' in t for t in up):
        return (disc + ' DETAILS').strip()
    return ' & '.join(titles)


def detect(path):
    """Lista de Sheet, una por página del PDF."""
    pages = pdftext.read_pages(path)
    boiler = _boilerplate(pages)
    found = [_find_number(items, label) for label, items in pages]
    # Posición típica del número en el rótulo; si una hoja lo tiene en otro lado, no tiene rótulo
    ok = [n for n, note in found if n and not note]
    if len(ok) >= 3:
        mx = sorted(n['x'] for n in ok)[len(ok) // 2]
        my = sorted(n['y'] for n in ok)[len(ok) // 2]
        for i, (n, note) in enumerate(found):
            if n and not note and (abs(n['x'] - mx) > 0.03 or abs(n['y'] - my) > 0.03):
                found[i] = (n, 'Sin rótulo: número tomado del dibujo')
    sigs = set(_signature(n['text']) for n, note in found if n and not note)
    used = set(n['text'].strip() for n, note in found if n and not note)
    sheets = []
    for i, (label, items) in enumerate(pages):
        num, num_note = found[i]
        if num_note:
            fam = _pick_by_family(items, sigs, used)
            if fam:
                num = fam
        if not num:
            sheets.append(Sheet(i + 1, '', '', '-', 'No encontré número de hoja'))
            continue
        number = num['text'].strip()
        name = _titleblock_name(items, num, boiler) if not num_note else None
        if name:
            sheets.append(Sheet(i + 1, number, name.upper(), 'rótulo'))
            continue
        titles = _drawing_titles(items, num, boiler)
        if not titles:
            sheet = Sheet(i + 1, number, '', '-', 'No encontré nombre')
        elif len(titles) == 1:
            sheet = Sheet(i + 1, number, titles[0].upper(), 'título')
        else:
            sheet = Sheet(i + 1, number, _generic_name(titles, number).upper(),
                          'varios títulos', ' | '.join(titles))
        if num_note:
            sheet.note = (num_note + '. ' + sheet.note).strip(' .')
        sheets.append(sheet)
    # Números repetidos dentro del mismo PDF
    seen = {}
    for s in sheets:
        if s.number:
            seen.setdefault(s.number, []).append(s)
    for num, group in seen.items():
        if len(group) > 1:
            for s in group:
                s.note = ('Número repetido en el PDF. ' + s.note).strip()
    return sheets
