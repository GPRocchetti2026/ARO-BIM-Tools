# -*- coding: utf-8 -*-
"""Lector mínimo de texto de PDF, sin dependencias externas.

Funciona en IronPython 2.7 (pyRevit) y CPython 3. Pensado para PDFs de planos
(AutoCAD, Revit, Bluebeam): devuelve, por página, cada texto con su posición
y tamaño relativos a la hoja, más las etiquetas de página.
"""
from __future__ import unicode_literals

import io
import math
import re
import zlib

try:
    unichr
except NameError:
    unichr = chr

_OBJ_RX = re.compile(r'(?<![0-9])(\d+)\s+(\d+)\s+obj\b')
_REF_RX = re.compile(r'(\d+)\s+\d+\s+R\b')
_NUM = r'[-+]?(?:\d+\.?\d*|\.\d+)'
_STR = r'\((?:[^()\\]|\\.|\((?:[^()\\]|\\.)*\))*\)|<[0-9A-Fa-f\s]*>'
_CONTENT_RX = re.compile(
    r'/([^\s/\[\]()<>{}%]+)\s+(' + _NUM + r')\s+Tf'
    r'|((?:' + _NUM + r'\s+){6})(Tm|cm)\b'
    r'|(' + _NUM + r')\s+(' + _NUM + r')\s+(Td|TD)\b'
    r'|(?<![\w*])(T\*|BT|q|Q)(?![\w*])'
    r'|(' + _STR + r')\s*(Tj|\')'
    r'|\[((?:' + _STR + r'|[^\]()<>])*)\]\s*TJ'
    r'|/([^\s/\[\]()<>{}%]+)\s+Do\b',
    re.S)
_TJ_ITEM_RX = re.compile(r'(' + _STR + r')|(' + _NUM + r')', re.S)


def _to_bytes(s):
    return s.encode('latin-1')


def _from_bytes(b):
    if isinstance(b, bytearray):
        b = bytes(b)
    try:
        return b.decode('latin-1')
    except AttributeError:
        return b


def _mul(m, n):
    """Producto de matrices PDF [a b c d e f]: m x n."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D,
            c * A + d * C, c * B + d * D,
            e * A + f * C + E, e * B + f * D + F)


class Pdf(object):

    def __init__(self, path):
        with io.open(path, 'rb') as fh:
            self.raw = _from_bytes(fh.read())
        self.offsets = {}
        for m in _OBJ_RX.finditer(self.raw):
            self.offsets[int(m.group(1))] = m.end()
        self._objstm = {}
        self._stream_cache = {}
        self._load_object_streams()

    # --- objetos -------------------------------------------------------------
    def _load_object_streams(self):
        for num in list(self.offsets):
            head = self.raw[self.offsets[num]:self.offsets[num] + 400]
            if '/ObjStm' not in head.split('stream')[0]:
                continue
            try:
                d = self.obj(num)
                data = self.stream(num)
                n = int(re.search(r'/N\s+(\d+)', d).group(1))
                first = int(re.search(r'/First\s+(\d+)', d).group(1))
                nums = [int(x) for x in data[:first].split()]
                for i in range(n):
                    onum, off = nums[2 * i], nums[2 * i + 1]
                    end = nums[2 * i + 3] if i + 1 < n else len(data) - first
                    self._objstm[onum] = data[first + off:first + end]
            except Exception:
                pass

    def obj(self, num):
        """Texto del objeto (diccionario), sin el contenido del stream."""
        if num in self._objstm and num not in self.offsets:
            return self._objstm[num]
        start = self.offsets.get(num)
        if start is None:
            return self._objstm.get(num, '')
        end = self.raw.find('endobj', start)
        s = self.raw.find('stream', start, end if end > 0 else None)
        if s > 0 and not self.raw[s - 3:s] == 'end':
            return self.raw[start:s]
        return self.raw[start:end]

    def resolve(self, value):
        """Si value es una referencia 'N 0 R', devuelve el texto de ese objeto."""
        m = re.match(r'\s*(\d+)\s+\d+\s+R', value or '')
        return self.obj(int(m.group(1))) if m else (value or '')

    def stream(self, num):
        if num in self._stream_cache:
            return self._stream_cache[num]
        start = self.offsets.get(num)
        if start is None:
            return ''
        d = self.obj(num)
        s = self.raw.find('stream', start) + 6
        if self.raw[s:s + 2] == '\r\n':
            s += 2
        elif self.raw[s:s + 1] in ('\n', '\r'):
            s += 1
        length = None
        m = re.search(r'/Length\s+(\d+)(\s+\d+\s+R)?', d)
        if m:
            if m.group(2):
                try:
                    length = int(self.obj(int(m.group(1))).strip().split()[0])
                except Exception:
                    length = None
            else:
                length = int(m.group(1))
        if length is None or self.raw[s + length:s + length + 20].find('endstream') < 0:
            length = self.raw.find('endstream', s) - s
        data = self.raw[s:s + length]
        filt = re.search(r'/Filter\s*(\[[^\]]*\]|/\w+)', d)
        filters = re.findall(r'/(\w+)', filt.group(1)) if filt else []
        if filters and filters[0] in ('FlateDecode', 'Fl'):
            try:
                # decompressobj tolera streams truncados o con basura al final
                data = _from_bytes(zlib.decompressobj().decompress(_to_bytes(data)))
            except Exception:
                try:
                    data = _from_bytes(zlib.decompressobj(-15).decompress(_to_bytes(data)[2:]))
                except Exception:
                    data = ''
            filters = filters[1:]
        if filters:
            data = ''  # imágenes u otros filtros: no contienen texto
        self._stream_cache[num] = data
        return data

    def entry(self, d, key):
        """Valor crudo de /key en un diccionario (referencia, número, nombre o sub-diccionario)."""
        m = re.search(r'/' + key + r'(?![A-Za-z])\s*', d)
        if not m:
            return None
        i = m.end()
        if d.startswith('<<', i):
            depth, j = 0, i
            while j < len(d):
                if d.startswith('<<', j):
                    depth += 1
                    j += 2
                elif d.startswith('>>', j):
                    depth -= 1
                    j += 2
                    if depth == 0:
                        return d[i:j]
                else:
                    j += 1
            return d[i:]
        if d.startswith('[', i):
            return d[i:d.find(']', i) + 1]
        r = re.match(r'\d+\s+\d+\s+R|/[^\s/\[\]<>()]+|' + _NUM + r'|\([^)]*\)|<[^>]*>', d[i:])
        return r.group(0) if r else None

    def subdict(self, d, key):
        v = self.entry(d, key)
        return self.resolve(v) if v else ''

    # --- páginas ---------------------------------------------------------------
    def pages(self):
        root = None
        for m in re.finditer(r'/Root\s+(\d+)\s+\d+\s+R', self.raw):
            root = int(m.group(1))
        out = []
        if root is not None:
            pages_ref = self.entry(self.obj(root), 'Pages')
            m = _REF_RX.match(pages_ref or '')
            if m:
                self._walk(int(m.group(1)), out, set())
        if not out:  # respaldo: todas las /Type /Page en orden de aparición
            for num in sorted(self.offsets, key=lambda n: self.offsets[n]):
                if re.search(r'/Type\s*/Page(?![s\w])', self.obj(num)):
                    out.append(num)
        return out

    def _walk(self, num, out, seen):
        if num in seen:
            return
        seen.add(num)
        d = self.obj(num)
        if re.search(r'/Type\s*/Pages', d):
            for m in _REF_RX.finditer(self.entry(d, 'Kids') or ''):
                self._walk(int(m.group(1)), out, seen)
        else:
            out.append(num)

    def inherited(self, page, key):
        d, guard = self.obj(page), 0
        while guard < 20:
            v = self.entry(d, key)
            if v:
                return v
            parent = _REF_RX.match(self.entry(d, 'Parent') or '')
            if not parent:
                return None
            d = self.obj(int(parent.group(1)))
            guard += 1
        return None

    def page_labels(self, count):
        cat = None
        for m in re.finditer(r'/Root\s+(\d+)\s+\d+\s+R', self.raw):
            cat = self.obj(int(m.group(1)))
        labels = [''] * count
        if not cat:
            return labels
        pl = self.subdict(cat, 'PageLabels')
        nums = self.entry(pl, 'Nums') if pl else None
        if not nums:
            return labels
        nums = self.resolve(nums) if nums.strip()[0].isdigit() and nums.strip().endswith('R') else nums
        items = re.finditer(r'(\d+)\s*(<<.*?>>|\d+\s+\d+\s+R)', nums, re.S)
        starts = []
        for m in items:
            d = self.resolve(m.group(2)) if m.group(2).endswith('R') else m.group(2)
            prefix = decode_text_string(self.entry(d, 'P') or '')
            style = self.entry(d, 'S')
            starts.append((int(m.group(1)), prefix, style))
        for k, (st, prefix, style) in enumerate(starts):
            end = starts[k + 1][0] if k + 1 < len(starts) else count
            for i in range(st, min(end, count)):
                labels[i] = prefix + (str(i - st + 1) if style else '')
        return labels

    # --- fuentes ---------------------------------------------------------------
    def font(self, ref):
        m = _REF_RX.match(ref or '')
        key = int(m.group(1)) if m else ref
        cache = self.__dict__.setdefault('_fonts', {})
        if key in cache:
            return cache[key]
        d = self.resolve(ref) if m else ref
        two_byte = '/Type0' in d or 'Identity-H' in d
        cmap = {}
        tu = self.entry(d, 'ToUnicode')
        tm = _REF_RX.match(tu or '')
        if tm:
            cmap = parse_cmap(self.stream(int(tm.group(1))))
        cache[key] = (two_byte, cmap)
        return cache[key]

    # --- texto -----------------------------------------------------------------
    def page_text(self, page):
        """Lista de dicts {x, y, size, text, rot} con x, y y size relativos (0-1) a la hoja."""
        mb = self.inherited(page, 'MediaBox') or '[0 0 612 792]'
        box = [float(v) for v in re.findall(_NUM, mb)][:4]
        w, h = (box[2] - box[0]) or 1.0, (box[3] - box[1]) or 1.0
        # /Rotate: la hoja se muestra girada; las posiciones se pasan a como se ve en pantalla
        rotate = int(float(self.inherited(page, 'Rotate') or 0)) % 360
        turned = rotate in (90, 270)

        def to_view(x, y):
            if rotate == 90:
                return y, 1 - x
            if rotate == 180:
                return 1 - x, 1 - y
            if rotate == 270:
                return 1 - y, x
            return x, y

        short = min(w, h)
        res = self.resolve(self.inherited(page, 'Resources') or '')
        items = []
        contents = self.entry(self.obj(page), 'Contents') or ''
        if not contents.strip().startswith('['):
            target = self.resolve(contents).strip()
            if target.startswith('['):  # referencia a un array de streams
                contents = target
        data = ''.join(self.stream(int(m.group(1))) + '\n' for m in _REF_RX.finditer(contents))
        self._run(data, res, (1, 0, 0, 1, -box[0], -box[1]), items, 0)
        out = []
        for x, y, size, text, rot in items:
            text = text.strip()
            if text:
                vx, vy = to_view(x / w, y / h)
                out.append({'x': vx, 'y': vy, 'size': size / short, 'text': text,
                            'rot': rot != turned})
        for x0, y0, x1, y1, text in self._annot_text(page, box):
            ax, ay = to_view(x0 / w, y0 / h)
            bx, by = to_view(x1 / w, y1 / h)
            bw, bh = abs(bx - ax) * (h if turned else w), abs(by - ay) * (w if turned else h)
            rot = bh > bw * 1.5 and len(text) > 2
            size = (bw / max(len(text), 1) * 1.4) if rot else bh
            out.append({'x': min(ax, bx), 'y': min(ay, by), 'size': size / short,
                        'text': text, 'rot': bool(rot)})
        return out

    def _annot_text(self, page, box):
        """Texto SHX de AutoCAD guardado como anotaciones invisibles: (x0, y0, x1, y1, texto)."""
        out = []
        annots = self.entry(self.obj(page), 'Annots') or ''
        if annots.strip().endswith('R') and not annots.strip().startswith('['):
            annots = self.resolve(annots)
        for m in _REF_RX.finditer(annots):
            d = self.obj(int(m.group(1)))
            if 'SHX' not in d:
                continue
            rect = [float(v) for v in re.findall(_NUM, self.entry(d, 'Rect') or '')]
            text = decode_text_string(self.entry(d, 'Contents') or '').strip()
            if len(rect) < 4 or not text:
                continue
            out.append((min(rect[0], rect[2]) - box[0], min(rect[1], rect[3]) - box[1],
                        max(rect[0], rect[2]) - box[0], max(rect[1], rect[3]) - box[1], text))
        return out

    def _run(self, data, res, ctm, items, depth):
        fonts_d = self.subdict(res, 'Font')
        xobj_d = self.subdict(res, 'XObject')
        stack = []
        tm = (1, 0, 0, 1, 0, 0)
        font, fsize = (False, {}), 0.0
        for m in _CONTENT_RX.finditer(data):
            g = m.groups()
            if g[0] is not None:  # Tf
                font = self.font(self.entry(fonts_d, re.escape(g[0])) or '')
                fsize = float(g[1])
            elif g[3] is not None:  # Tm / cm
                vals = tuple(float(v) for v in g[2].split())
                if g[3] == 'Tm':
                    tm = vals
                else:
                    ctm = _mul(vals, ctm)
            elif g[6] is not None:  # Td / TD
                tx, ty = float(g[4]), float(g[5])
                a, b, c, d, e, f = tm
                tm = (a, b, c, d, e + tx * a + ty * c, f + tx * b + ty * d)
            elif g[7] is not None:
                op = g[7]
                if op == 'BT':
                    tm = (1, 0, 0, 1, 0, 0)
                elif op == 'q':
                    stack.append(ctm)
                elif op == 'Q' and stack:
                    ctm = stack.pop()
            elif g[8] is not None:  # Tj / '
                self._emit(items, decode_string(g[8], font), tm, ctm, fsize)
            elif g[10] is not None:  # TJ
                parts = []
                for it in _TJ_ITEM_RX.finditer(g[10]):
                    if it.group(1):
                        parts.append(decode_string(it.group(1), font))
                    elif float(it.group(2)) < -250:
                        parts.append(' ')
                self._emit(items, ''.join(parts), tm, ctm, fsize)
            elif g[11] is not None and depth < 3:  # Do (form XObject)
                ref = _REF_RX.match(self.entry(xobj_d, re.escape(g[11])) or '')
                if not ref:
                    continue
                num = int(ref.group(1))
                xd = self.obj(num)
                if '/Form' not in xd:
                    continue
                mat = self.entry(xd, 'Matrix')
                fm = tuple(float(v) for v in re.findall(_NUM, mat or ''))[:6] if mat else (1, 0, 0, 1, 0, 0)
                xres = self.subdict(xd, 'Resources') or res
                self._run(self.stream(num), xres, _mul(fm, ctm), items, depth + 1)

    def _emit(self, items, text, tm, ctm, fsize):
        if not text.strip():
            return
        m = _mul(tm, ctm)
        size = abs(fsize) * math.hypot(m[2], m[3])
        rot = abs(m[1]) > abs(m[0])
        items.append((m[4], m[5], size, text, rot))


# --- decodificación de strings ------------------------------------------------
_ESC = {'n': '\n', 'r': '\r', 't': '\t', 'b': '\b', 'f': '\f', '(': '(', ')': ')', '\\': '\\'}


def _literal_bytes(s):
    out, i = [], 1
    end = len(s) - 1
    while i < end:
        ch = s[i]
        if ch == '\\' and i + 1 < end + 1:
            nx = s[i + 1]
            if nx in _ESC:
                out.append(ord(_ESC[nx]))
                i += 2
                continue
            oct_m = re.match(r'[0-7]{1,3}', s[i + 1:i + 4])
            if oct_m:
                out.append(int(oct_m.group(0), 8) & 0xFF)
                i += 1 + len(oct_m.group(0))
                continue
            if nx in '\r\n':
                i += 2
                continue
            i += 1
            continue
        out.append(ord(ch) & 0xFF)
        i += 1
    return out


def _raw_codes(s):
    if s.startswith('<'):
        h = re.sub(r'\s', '', s[1:-1])
        if len(h) % 2:
            h += '0'
        return [int(h[i:i + 2], 16) for i in range(0, len(h), 2)]
    return _literal_bytes(s)


def decode_string(s, font):
    two_byte, cmap = font
    codes = _raw_codes(s)
    if two_byte:
        codes = [codes[i] * 256 + (codes[i + 1] if i + 1 < len(codes) else 0)
                 for i in range(0, len(codes), 2)]
    out = []
    for c in codes:
        if c in cmap:
            out.append(cmap[c])
        elif two_byte:
            # Sin ToUnicode: fuentes TrueType de AutoCAD usan el orden de glifos estándar
            out.append(unichr(c + 29) if 3 <= c <= 97 else '')
        else:
            out.append(unichr(c))
    return ''.join(out)


def decode_text_string(v):
    """Strings de metadatos (anotaciones, etiquetas): UTF-16 con BOM o PDFDocEncoding."""
    v = v.strip()
    if not v or v[0] not in '(<':
        return ''
    b = _raw_codes(v)
    if len(b) >= 2 and b[0] == 0xFE and b[1] == 0xFF:
        return ''.join(unichr(b[i] * 256 + b[i + 1]) for i in range(2, len(b) - 1, 2))
    return ''.join(unichr(c) for c in b)


def _hex_to_text(h):
    h = re.sub(r'\s', '', h)
    chars = []
    for i in range(0, len(h) - 3, 4):
        try:
            chars.append(unichr(int(h[i:i + 4], 16)))
        except ValueError:
            pass
    if len(h) == 2:
        chars.append(unichr(int(h, 16)))
    return ''.join(chars)


def parse_cmap(data):
    cmap = {}
    for block in re.findall(r'beginbfchar(.*?)endbfchar', data, re.S):
        for src, dst in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>', block):
            cmap[int(src, 16)] = _hex_to_text(dst)
    for block in re.findall(r'beginbfrange(.*?)endbfrange', data, re.S):
        for a, b, rest in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[[^\]]*\])', block):
            lo, hi = int(a, 16), int(b, 16)
            if rest.startswith('['):
                for k, dst in enumerate(re.findall(r'<([0-9A-Fa-f]*)>', rest)):
                    cmap[lo + k] = _hex_to_text(dst)
            else:
                base = int(rest[1:-1] or '0', 16)
                for k in range(min(hi - lo + 1, 65536)):
                    try:
                        cmap[lo + k] = unichr(base + k)
                    except ValueError:
                        cmap[lo + k] = ''
    return cmap


def read_pages(path):
    """[(etiqueta_de_página, [textos])] en orden de página."""
    pdf = Pdf(path)
    pages = pdf.pages()
    labels = pdf.page_labels(len(pages))
    return [(labels[i], pdf.page_text(p)) for i, p in enumerate(pages)]
