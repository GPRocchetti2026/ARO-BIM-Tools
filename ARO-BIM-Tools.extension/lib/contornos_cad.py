# -*- coding: utf-8 -*-
"""Búsqueda de contornos cerrados en un conjunto de líneas y arcos 2D (estilo
"pick internal point" del sombreado de AutoCAD).

Python puro (sin Revit) para poder probarlo con el CPython de pyRevit.

Segmentos de entrada:
    ('L', (x0, y0), (x1, y1))
    ('A', (cx, cy), r, a0, barrido)   arco antihorario desde el ángulo a0 (rad)

Uso:
    g = Grafo(segmentos, tol)
    cara = g.cara_en_punto((x, y))         # None si el punto no está encerrado
    huecos = g.islas_en(cara, (x, y))      # contornos interiores sueltos
    for he in cara.aristas: he.inicio, he.fin, he.medio, he.es_arco
"""

import math

DOS_PI = 2.0 * math.pi


# --- Utilidades 2D ----------------------------------------------------------
def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _norm_ang(a):
    a = math.fmod(a, DOS_PI)
    return a + DOS_PI if a < 0 else a


def _en_arco(ang, a0, barrido, eps):
    """Parámetro relativo (0..barrido) si el ángulo cae dentro del arco, si no None."""
    d = _norm_ang(ang - a0)
    if d <= barrido + eps:
        return d
    if d >= DOS_PI - eps:  # justo antes de a0
        return 0.0
    return None


def area_poligono(pts):
    s = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return 0.5 * s


def punto_en_poligono(p, pts):
    x, y = p
    dentro = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if (yi > y) != (yj > y):
            xc = xi + (y - yi) * (xj - xi) / (yj - yi)
            if x < xc:
                dentro = not dentro
        j = i
    return dentro


# --- Segmentos --------------------------------------------------------------
class _Seg(object):
    __slots__ = ("arco", "p0", "p1", "c", "r", "a0", "barrido")

    def __init__(self, s):
        if s[0] == 'L':
            self.arco = False
            self.p0, self.p1 = tuple(s[1]), tuple(s[2])
        else:
            self.arco = True
            self.c, self.r = tuple(s[1]), float(s[2])
            self.a0, self.barrido = _norm_ang(s[3]), float(s[4])
            self.p0 = self.punto_arco(0.0)
            self.p1 = self.punto_arco(self.barrido)

    def punto_arco(self, t):
        a = self.a0 + t
        return (self.c[0] + self.r * math.cos(a), self.c[1] + self.r * math.sin(a))

    def largo(self):
        return self.r * self.barrido if self.arco else _dist(self.p0, self.p1)

    def bbox(self):
        if not self.arco:
            return (min(self.p0[0], self.p1[0]), min(self.p0[1], self.p1[1]),
                    max(self.p0[0], self.p1[0]), max(self.p0[1], self.p1[1]))
        pts = [self.p0, self.p1]
        for k in range(4):
            if _en_arco(k * math.pi / 2, self.a0, self.barrido, 0.0) is not None:
                pts.append((self.c[0] + self.r * math.cos(k * math.pi / 2),
                            self.c[1] + self.r * math.sin(k * math.pi / 2)))
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))

    def param(self, p, tol):
        """Parámetro (largo recorrido desde p0) si p está sobre el segmento, si no None."""
        if not self.arco:
            dx, dy = self.p1[0] - self.p0[0], self.p1[1] - self.p0[1]
            L2 = dx * dx + dy * dy
            if L2 == 0:
                return None
            t = ((p[0] - self.p0[0]) * dx + (p[1] - self.p0[1]) * dy) / L2
            L = math.sqrt(L2)
            if t * L < -tol or t * L > L + tol:
                return None
            q = (self.p0[0] + t * dx, self.p0[1] + t * dy)
            return t * L if _dist(p, q) <= tol else None
        if abs(_dist(p, self.c) - self.r) > tol:
            return None
        ang = math.atan2(p[1] - self.c[1], p[0] - self.c[0])
        d = _en_arco(ang, self.a0, self.barrido, tol / self.r)
        return None if d is None else d * self.r

    def intersecciones(self, o):
        if not self.arco and not o.arco:
            return _int_ll(self.p0, self.p1, o.p0, o.p1)
        if self.arco and o.arco:
            pts = _int_cc(self.c, self.r, o.c, o.r)
        elif self.arco:
            pts = _int_lc(o.p0, o.p1, self.c, self.r)
        else:
            pts = _int_lc(self.p0, self.p1, o.c, o.r)
        return pts

    def partir(self, params, tol):
        """Divide el segmento en los parámetros dados (largo desde p0)."""
        L = self.largo()
        cortes = sorted(set([0.0, L] + [t for t in params if tol < t < L - tol]))
        res = []
        for a, b in zip(cortes, cortes[1:]):
            if b - a <= tol:
                continue
            if self.arco:
                res.append(('A', a / self.r, b / self.r, self))
            else:
                fa, fb = a / L, b / L
                pa = (self.p0[0] + fa * (self.p1[0] - self.p0[0]),
                      self.p0[1] + fa * (self.p1[1] - self.p0[1]))
                pb = (self.p0[0] + fb * (self.p1[0] - self.p0[0]),
                      self.p0[1] + fb * (self.p1[1] - self.p0[1]))
                res.append(('L', pa, pb, self))
        return res


def _int_ll(a, b, c, d):
    r = (b[0] - a[0], b[1] - a[1])
    s = (d[0] - c[0], d[1] - c[1])
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-12:
        return []  # paralelas: los solapes se resuelven con los extremos
    t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den
    return [(a[0] + t * r[0], a[1] + t * r[1])]


def _int_lc(a, b, c, r):
    dx, dy = b[0] - a[0], b[1] - a[1]
    fx, fy = a[0] - c[0], a[1] - c[1]
    A = dx * dx + dy * dy
    if A == 0:
        return []
    B = 2 * (fx * dx + fy * dy)
    C = fx * fx + fy * fy - r * r
    disc = B * B - 4 * A * C
    if disc < 0:
        # tangente con error numérico: punto más cercano
        if disc > -1e-9 * A * r * r:
            disc = 0.0
        else:
            return []
    sq = math.sqrt(disc)
    return [(a[0] + t * dx, a[1] + t * dy) for t in ((-B - sq) / (2 * A), (-B + sq) / (2 * A))]


def _int_cc(c0, r0, c1, r1):
    d = _dist(c0, c1)
    if d < 1e-12 or d > r0 + r1 + 1e-9 or d < abs(r0 - r1) - 1e-9:
        return []
    a = (r0 * r0 - r1 * r1 + d * d) / (2 * d)
    h = math.sqrt(max(r0 * r0 - a * a, 0.0))
    xm = c0[0] + a * (c1[0] - c0[0]) / d
    ym = c0[1] + a * (c1[1] - c0[1]) / d
    ox, oy = h * (c1[1] - c0[1]) / d, -h * (c1[0] - c0[0]) / d
    return [(xm + ox, ym + oy), (xm - ox, ym - oy)]


class _Rejilla(object):
    """Índice espacial simple por celdas para cajas."""

    def __init__(self, tam):
        self.tam = tam
        self.celdas = {}

    def _rango(self, bb):
        t = self.tam
        return (int(math.floor(bb[0] / t)), int(math.floor(bb[1] / t)),
                int(math.floor(bb[2] / t)), int(math.floor(bb[3] / t)))

    def agregar(self, i, bb):
        x0, y0, x1, y1 = self._rango(bb)
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                self.celdas.setdefault((x, y), []).append(i)

    def buscar(self, bb):
        x0, y0, x1, y1 = self._rango(bb)
        res = set()
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                res.update(self.celdas.get((x, y), ()))
        return res


# --- Grafo planar -----------------------------------------------------------
class SemiArista(object):
    """Arista recorrida en un sentido. inicio/fin/medio son puntos 2D."""
    __slots__ = ("arista", "invertida", "cara", "angulo")

    def __init__(self, arista, invertida):
        self.arista = arista
        self.invertida = invertida
        self.cara = None
        self.angulo = arista.angulo_salida(invertida)

    @property
    def es_arco(self):
        return self.arista.arco is not None

    @property
    def n_inicio(self):
        return self.arista.n1 if self.invertida else self.arista.n0

    @property
    def n_fin(self):
        return self.arista.n0 if self.invertida else self.arista.n1

    @property
    def gemela(self):
        return self.arista.semi[0 if self.invertida else 1]

    def muestras(self, grafo):
        """Puntos desde el inicio (sin incluir el fin), para áreas y pertenencia."""
        pts = self.arista.muestras(grafo)
        return list(reversed(pts[1:])) if self.invertida else pts[:-1]

    def puntos(self, grafo):
        """(inicio, fin, medio) — medio es None para líneas."""
        p0, p1 = grafo.nodos[self.n_inicio], grafo.nodos[self.n_fin]
        return p0, p1, self.arista.punto_medio()


class _Arista(object):
    __slots__ = ("n0", "n1", "arco", "semi", "viva", "_g")

    def __init__(self, n0, n1, arco, grafo):
        self.n0, self.n1 = n0, n1
        self.arco = arco  # (cx, cy, r, a0, barrido) o None
        self._g = grafo
        self.viva = True
        self.semi = (SemiArista(self, False), SemiArista(self, True))

    def angulo_salida(self, invertida):
        g = self._g
        if self.arco is None:
            a, b = g.nodos[self.n0], g.nodos[self.n1]
            if invertida:
                a, b = b, a
            return math.atan2(b[1] - a[1], b[0] - a[0])
        cx, cy, r, a0, barr = self.arco
        if invertida:  # sale del final hacia atrás (horario)
            a = a0 + barr
            return math.atan2(-math.cos(a), math.sin(a))
        return math.atan2(math.cos(a0), -math.sin(a0))

    def punto_medio(self):
        if self.arco is None:
            return None
        cx, cy, r, a0, barr = self.arco
        a = a0 + barr / 2.0
        return (cx + r * math.cos(a), cy + r * math.sin(a))

    def muestras(self, g):
        p0, p1 = g.nodos[self.n0], g.nodos[self.n1]
        if self.arco is None:
            return [p0, p1]
        cx, cy, r, a0, barr = self.arco
        n = max(2, int(math.ceil(barr / (math.pi / 16))))
        pts = [p0]
        for k in range(1, n):
            a = a0 + barr * k / n
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
        pts.append(p1)
        return pts


class Cara(object):
    def __init__(self, aristas, grafo):
        self.aristas = aristas
        pts = []
        for he in aristas:
            pts.extend(he.muestras(grafo))
        self.poligono = pts
        self.area = area_poligono(pts)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self.bbox = (min(xs), min(ys), max(xs), max(ys))
        self.componente = None

    @property
    def acotada(self):
        return self.area > 0

    def contiene(self, p):
        b = self.bbox
        if p[0] < b[0] or p[0] > b[2] or p[1] < b[1] or p[1] > b[3]:
            return False
        return punto_en_poligono(p, self.poligono)

    def dentro_de(self, otra):
        """True si esta cara (su primer vértice) está dentro de otra."""
        b, o = self.bbox, otra.bbox
        if b[0] < o[0] or b[1] < o[1] or b[2] > o[2] or b[3] > o[3]:
            return False
        return punto_en_poligono(self.poligono[0], otra.poligono)


class Grafo(object):
    def __init__(self, segmentos, tol=0.01):
        self.tol = tol
        self.nodos = []
        self._rej_nodos = _Rejilla(max(tol * 4, 1e-6))
        segs = []
        for s in segmentos:
            if s[0] == 'A' and s[4] > math.pi:
                # círculos y arcos grandes en dos mitades (si no, inicio == fin)
                m = s[4] / 2.0
                segs.append(_Seg(('A', s[1], s[2], s[3], m)))
                segs.append(_Seg(('A', s[1], s[2], s[3] + m, m)))
            else:
                segs.append(_Seg(s))
        segs = [s for s in segs if s.largo() > tol]
        piezas = self._partir(segs)
        self.aristas = self._crear_aristas(piezas)
        self._podar()
        self._calcular_caras()

    # -- nodos con tolerancia --
    def _nodo(self, p):
        t = self.tol
        for i in self._rej_nodos.buscar((p[0] - t, p[1] - t, p[0] + t, p[1] + t)):
            if _dist(self.nodos[i], p) <= t:
                return i
        self.nodos.append(p)
        i = len(self.nodos) - 1
        self._rej_nodos.agregar(i, (p[0], p[1], p[0], p[1]))
        return i

    # -- intersecciones --
    def _partir(self, segs):
        tol = self.tol
        bbs = [s.bbox() for s in segs]
        if not segs:
            return []
        largo_medio = sum(s.largo() for s in segs) / len(segs)
        rej = _Rejilla(max(largo_medio, tol * 10))
        for i, bb in enumerate(bbs):
            rej.agregar(i, bb)
        params = [[] for _ in segs]
        for i, s in enumerate(segs):
            bb = bbs[i]
            bbt = (bb[0] - tol, bb[1] - tol, bb[2] + tol, bb[3] + tol)
            for j in rej.buscar(bbt):
                if j <= i:
                    continue
                o = segs[j]
                ob = bbs[j]
                if ob[0] > bbt[2] or ob[2] < bbt[0] or ob[1] > bbt[3] or ob[3] < bbt[1]:
                    continue
                cand = list(s.intersecciones(o)) + [o.p0, o.p1, s.p0, s.p1]
                for p in cand:
                    ti = s.param(p, tol)
                    if ti is None:
                        continue
                    tj = o.param(p, tol)
                    if tj is None:
                        continue
                    params[i].append(ti)
                    params[j].append(tj)
        piezas = []
        for s, ps in zip(segs, params):
            piezas.extend(s.partir(ps, tol))
        return piezas

    def _crear_aristas(self, piezas):
        aristas = []
        vistos = set()
        for pz in piezas:
            if pz[0] == 'L':
                _, pa, pb, _s = pz
                arco = None
            else:
                _, ta, tb, s = pz
                pa, pb = s.punto_arco(ta), s.punto_arco(tb)
                arco = (s.c[0], s.c[1], s.r, s.a0 + ta, tb - ta)
            n0, n1 = self._nodo(pa), self._nodo(pb)
            if n0 == n1:
                continue
            # duplicados (líneas superpuestas en el CAD)
            if arco is None:
                clave = ('L', min(n0, n1), max(n0, n1))
            else:
                cx, cy, r, a0, barr = arco
                am = a0 + barr / 2
                m = (cx + r * math.cos(am), cy + r * math.sin(am))
                clave = ('A', min(n0, n1), max(n0, n1),
                         int(round(m[0] / self.tol)), int(round(m[1] / self.tol)))
            if clave in vistos:
                continue
            vistos.add(clave)
            aristas.append(_Arista(n0, n1, arco, self))
        return aristas

    def _vivas(self):
        return [a for a in self.aristas if a.viva]

    def _podar(self):
        """Elimina iterativamente las aristas colgantes (nodos de grado 1)."""
        grado = {}
        por_nodo = {}
        for a in self._vivas():
            for n in (a.n0, a.n1):
                grado[n] = grado.get(n, 0) + 1
                por_nodo.setdefault(n, []).append(a)
        pila = [n for n, g in grado.items() if g == 1]
        while pila:
            n = pila.pop()
            if grado.get(n) != 1:
                continue
            for a in por_nodo[n]:
                if a.viva:
                    a.viva = False
                    for m in (a.n0, a.n1):
                        grado[m] -= 1
                        if grado[m] == 1:
                            pila.append(m)
                    break

    def _trazar(self):
        salientes = {}
        for a in self._vivas():
            for he in a.semi:
                he.cara = None
                salientes.setdefault(he.n_inicio, []).append(he)
        for n in salientes:
            salientes[n].sort(key=lambda h: h.angulo)
        indice = {}
        for n, lst in salientes.items():
            for k, he in enumerate(lst):
                indice[id(he)] = k
        caras = []
        for a in self._vivas():
            for he in a.semi:
                if he.cara is not None:
                    continue
                ciclo = []
                h = he
                while h.cara is None:
                    h.cara = len(caras)
                    ciclo.append(h)
                    # siguiente: la saliente inmediatamente horaria a la gemela
                    g = h.gemela
                    lst = salientes[g.n_inicio]
                    h = lst[(indice[id(g)] - 1) % len(lst)]
                caras.append(ciclo)
        return caras

    def _calcular_caras(self):
        # Las aristas puente tienen la misma cara a ambos lados: se quitan y se repite.
        while True:
            ciclos = self._trazar()
            puentes = [a for a in self._vivas() if a.semi[0].cara == a.semi[1].cara]
            if not puentes:
                break
            for a in puentes:
                a.viva = False
            self._podar()
        self.caras = [Cara(c, self) for c in ciclos]
        # componentes conexas (union-find por nodos)
        padre = {}

        def raiz(x):
            while padre.setdefault(x, x) != x:
                padre[x] = padre[padre[x]]
                x = padre[x]
            return x
        for a in self._vivas():
            ra, rb = raiz(a.n0), raiz(a.n1)
            if ra != rb:
                padre[ra] = rb
        for c in self.caras:
            c.componente = raiz(c.aristas[0].n_inicio)
        self.acotadas = [c for c in self.caras if c.acotada]
        self.exteriores = {}
        for c in self.caras:
            if not c.acotada:
                prev = self.exteriores.get(c.componente)
                if prev is None or abs(c.area) > abs(prev.area):
                    self.exteriores[c.componente] = c

    # -- consultas --
    def cara_en_punto(self, p):
        mejor = None
        for c in self.acotadas:
            if (mejor is None or c.area < mejor.area) and c.contiene(p):
                mejor = c
        return mejor

    def islas_en(self, cara, p):
        """Contornos exteriores de otras componentes que caen dentro de la cara
        (solo el primer nivel, y nunca uno que contenga el punto)."""
        cand = []
        for comp, ext in self.exteriores.items():
            if comp == cara.componente:
                continue
            if ext.dentro_de(cara) and not ext.contiene(p):
                cand.append(ext)
        return [c for c in cand
                if not any(o is not c and c.dentro_de(o) for o in cand)]
