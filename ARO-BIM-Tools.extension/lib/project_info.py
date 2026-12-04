# -*- coding: utf-8 -*-
"""Busqueda de datos del proyecto a partir de la direccion y lectura /
escritura del bloque de textos "PROJECT INFORMATION" en Revit.

Fuentes de zonificacion y codigos: project_info_fuentes.json (misma carpeta).
"""

import os
import json

import clr
# Revit 2025+ (.NET 8): WebClient vive en su propio ensamblado.
# Revit 2024 o anterior (.NET Framework): esta en "System" y hay que forzar TLS 1.2.
try:
    clr.AddReference("System.Net.WebClient")
except Exception:
    clr.AddReference("System")
    from System.Net import ServicePointManager, SecurityProtocolType
    ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12

from System import Uri
from System.Net import WebClient
from System.Text import Encoding

from pyrevit import DB

_FUENTES = os.path.join(os.path.dirname(__file__), "project_info_fuentes.json")

# Campos del bloque, en orden: (clave, texto que identifica la etiqueta).
# OCCUPANCY COUNT va antes que OCCUPANCY para que no se confundan.
CAMPOS = [
    ("area", "AREA OF PROJECT"),
    ("jurisdiccion", "JURISDICTION"),
    ("zoning", "ZONING"),
    ("codigos", "APPLICABLE CODE"),
    ("ocupacion_cant", "OCCUPANCY COUNT"),
    ("ocupacion", "OCCUPANCY"),
    ("construccion", "CONSTRUCTION TYPE"),
    ("alteracion", "ALTERATION"),
]


def fuentes():
    with open(_FUENTES) as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# WEB

def _get_json(url):
    wc = WebClient()
    wc.Encoding = Encoding.UTF8
    wc.Headers.Add("User-Agent", "pyRevit-MisHerramientas")
    return json.loads(wc.DownloadString(url))


def _jurisdiccion(lugar, condado):
    if not lugar:
        return "UNINCORPORATED {}".format(condado).upper()
    base = lugar["BASENAME"]
    tipo = lugar["NAME"][len(base):].strip()     # "city", "town", "village"
    if tipo:
        return "{} OF {}".format(tipo, base).upper()
    return base.upper()


def geocodificar(direccion):
    """Devuelve dict con direccion, jurisdiccion, ciudad, condado, estado,
    lon, lat. None si el Census no encuentra la direccion."""
    url = ("https://geocoding.geo.census.gov/geocoder/geographies/"
           "onelineaddress?address={}&benchmark=Public_AR_Current"
           "&vintage=Current_Current&layers=Incorporated+Places,Counties"
           "&format=json").format(Uri.EscapeDataString(direccion))
    matches = _get_json(url)["result"]["addressMatches"]
    if not matches:
        return None
    m = matches[0]
    geo = m["geographies"]
    lugares = geo.get("Incorporated Places") or []
    condados = geo.get("Counties") or []
    lugar = lugares[0] if lugares else None
    condado = condados[0]["NAME"] if condados else ""
    return {
        "direccion": m["matchedAddress"],
        "jurisdiccion": _jurisdiccion(lugar, condado),
        "ciudad": lugar["BASENAME"] if lugar else "",
        "condado": condado,
        "estado": m["addressComponents"]["state"],
        "lon": m["coordinates"]["x"],
        "lat": m["coordinates"]["y"],
    }


def zonificacion(ubic):
    """Devuelve (zona, nombre_fuente) o (None, None)."""
    for f in fuentes()["zonificacion"]:
        if f.get("condado") and f["condado"] != ubic["condado"]:
            continue
        if f.get("ciudad") and f["ciudad"] != ubic["ciudad"]:
            continue
        url = ("{}/query?geometry={},{}&geometryType=esriGeometryPoint"
               "&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields={}"
               "&returnGeometry=false&f=json").format(
                   f["url"], ubic["lon"], ubic["lat"], f["campo"])
        try:
            feats = _get_json(url).get("features") or []
        except Exception:
            continue
        for feat in feats:
            zona = (feat["attributes"].get(f["campo"]) or "").strip()
            for q in f.get("quitar", []):
                zona = zona.replace(q, "")
            if zona:
                return zona.upper(), f["nombre"]
    return None, None


def codigos(estado):
    return fuentes()["codigos"].get(estado, [])


# ---------------------------------------------------------------------------
# REVIT: bloque de texto
#
# El bloque es UN TextNote con una linea por campo, separados por una linea
# en blanco:
#     ETIQUETA:<tabs>VALOR
# Los codigos ocupan varias lineas, cortadas a mano:
#     APPLICABLE CODE<tabs>CODIGO 1 (primera parte)
#     REFERENCES:<tabs>CODIGO 1 (segunda parte)
#
#     <tabs>CODIGO 2 ...

import re

ETIQUETA_2_CODIGOS = "REFERENCES:"
MIN_CAMPOS = 5          # campos reconocidos para considerar que es el bloque


def _clave(linea):
    """Clave del campo si la linea empieza con una etiqueta conocida."""
    if not linea or linea[0] in "\t ":
        return None
    etiqueta = linea.split("\t")[0].upper()
    for clave, patron in CAMPOS:
        if patron in etiqueta:
            return clave
    return None


def _prefijo(linea):
    """Etiqueta + tabulaciones que preceden al valor."""
    m = re.match(r"^([^\t]*\t+)", linea)
    if m:
        return m.group(1)
    i = linea.find(":")
    return linea[:i + 1] + " " if i >= 0 else ""


def _limpiar(texto):
    texto = texto.replace(ETIQUETA_2_CODIGOS, " ")
    return " ".join(texto.split())


def _blancos_finales(lineas):
    n = 0
    for l in reversed(lineas):
        if l.strip():
            break
        n += 1
    return [""] * n


def _cortar(texto, ancho):
    """Corta el texto en lineas de hasta 'ancho' caracteres, por palabras."""
    lineas, actual = [], ""
    for palabra in texto.split():
        if actual and len(actual) + 1 + len(palabra) > ancho:
            lineas.append(actual)
            actual = palabra
        else:
            actual = (actual + " " + palabra) if actual else palabra
    if actual:
        lineas.append(actual)
    return lineas


class Bloque(object):
    """Bloque PROJECT INFORMATION: un TextNote con etiquetas y valores."""

    def __init__(self, nota):
        self.nota = nota
        texto = nota.Text
        cuerpo = texto.rstrip("\r")
        self.final = texto[len(cuerpo):]
        self.orden = []         # claves en el orden del texto
        self.lineas = {}        # clave -> lineas originales del campo
        self.antes = []         # lineas antes del primer campo
        clave = None
        for linea in cuerpo.split("\r"):
            k = _clave(linea)
            if k and k not in self.lineas:
                clave = k
                self.orden.append(k)
                self.lineas[k] = []
            if clave is None:
                self.antes.append(linea)
            else:
                self.lineas[clave].append(linea)

    # -- lectura -------------------------------------------------------------
    def _valores_linea(self, clave):
        """Valor limpio de cada linea del campo ('' para lineas en blanco)."""
        lineas = self.lineas[clave]
        res = [_limpiar(lineas[0][len(_prefijo(lineas[0])):])]
        res.extend(_limpiar(l) for l in lineas[1:])
        return res

    def actuales(self):
        res = {}
        for clave in self.orden:
            valores = self._valores_linea(clave)
            if clave != "codigos":
                res[clave] = [" ".join(v for v in valores if v)]
                continue
            items, actual = [], []
            for v in valores + [""]:
                if v:
                    actual.append(v)
                elif actual:
                    items.append(" ".join(actual))
                    actual = []
            res[clave] = items
        return res

    # -- escritura -----------------------------------------------------------
    def _lineas_codigos(self, items):
        orig = self.lineas["codigos"]
        p1 = _prefijo(orig[0])
        m = re.search(re.escape(ETIQUETA_2_CODIGOS) + r"\t*", "\r".join(orig))
        p2 = m.group(0) if m else None

        sangrias, ancho = [], 0
        for l in orig[1:]:
            if not l.strip():
                continue
            if l.startswith("\t"):
                sangrias.append(len(l) - len(l.lstrip("\t")))
            partes = [_limpiar(p) for p in l.split("\t")]
            ancho = max([ancho] + [len(p) for p in partes])
        sangria = "\t" * (max(set(sangrias), key=sangrias.count)
                          if sangrias else 5)
        ancho = ancho or 33

        valores = []
        for i, item in enumerate(items):
            if i:
                valores.append("")
            valores.extend(_cortar(item, ancho))

        res = []
        for i, v in enumerate(valores):
            if i == 0:
                res.append(p1 + v)
            elif i == 1 and p2:
                res.append(p2 + v if v else p2.rstrip("\t"))
            else:
                res.append(sangria + v if v else "")
        if p2 and len(valores) == 1:
            res.append(p2.rstrip("\t"))
        return res + _blancos_finales(orig)

    def escribir(self, nuevos):
        """nuevos: clave -> lista de valores. Devuelve True si cambio algo."""
        previos = self.actuales()
        for clave, valores in nuevos.items():
            if clave not in self.lineas or not valores \
                    or valores == previos.get(clave):
                continue
            orig = self.lineas[clave]
            if clave == "codigos":
                self.lineas[clave] = self._lineas_codigos(valores)
            else:
                self.lineas[clave] = ([_prefijo(orig[0]) + " ".join(valores)]
                                      + _blancos_finales(orig))

        # de paso corrige la errata de la etiqueta (mismo largo, no desalinea)
        if "alteracion" in self.lineas:
            l = self.lineas["alteracion"]
            l[0] = l[0].replace("LEVAL OF", "LEVEL OF")

        lineas = list(self.antes)
        for clave in self.orden:
            lineas.extend(self.lineas[clave])
        texto = "\r".join(lineas) + self.final
        if texto != self.nota.Text:
            self.nota.Text = texto
            return True
        return False


def buscar_bloques(doc):
    res = []
    for nota in DB.FilteredElementCollector(doc).OfClass(DB.TextNote):
        bloque = Bloque(nota)
        if len(bloque.orden) >= MIN_CAMPOS:
            res.append(bloque)
    return res


# ---------------------------------------------------------------------------
# REVIT: county en las notas ("... ALL BROWARD COUNTY BUILDING DEPARTMENT ...")

CONDADOS_FL = [
    "Alachua", "Baker", "Bay", "Bradford", "Brevard", "Broward", "Calhoun",
    "Charlotte", "Citrus", "Clay", "Collier", "Columbia", "DeSoto", "Dixie",
    "Duval", "Escambia", "Flagler", "Franklin", "Gadsden", "Gilchrist",
    "Glades", "Gulf", "Hamilton", "Hardee", "Hendry", "Hernando", "Highlands",
    "Hillsborough", "Holmes", "Indian River", "Jackson", "Jefferson",
    "Lafayette", "Lake", "Lee", "Leon", "Levy", "Liberty", "Madison",
    "Manatee", "Marion", "Martin", "Miami-Dade", "Monroe", "Nassau",
    "Okaloosa", "Okeechobee", "Orange", "Osceola", "Palm Beach", "Pasco",
    "Pinellas", "Polk", "Putnam", "Santa Rosa", "Sarasota", "Seminole",
    "St. Johns", "St. Lucie", "Sumter", "Suwannee", "Taylor", "Union",
    "Volusia", "Wakulla", "Walton", "Washington",
]


def _patron_condados():
    nombres = sorted(CONDADOS_FL, key=len, reverse=True)
    alternativas = []
    for n in nombres:
        p = n.replace("St. ", "(?:ST\\.?|SAINT) ")      # ST LUCIE, SAINT JOHNS
        p = p.replace("-", "[- ]?")                     # MIAMI DADE
        p = p.replace(" ", "\\s+")
        alternativas.append(p)
    return re.compile(r"\b(?:{})\s+COUNTY\b".format("|".join(alternativas)),
                      re.IGNORECASE)


def reemplazar_condado(doc, condado):
    """Cambia '<condado de FL> COUNTY' por el condado nuevo en todos los
    textos del modelo, conservando negrita / cursiva / subrayado.
    condado: 'Broward County'. Devuelve la cantidad de reemplazos."""
    patron = _patron_condados()
    nuevo_norm = " ".join(condado.upper().split())
    total = 0
    for nota in DB.FilteredElementCollector(doc).OfClass(DB.TextNote):
        ft = nota.GetFormattedText()
        plano = ft.GetPlainText()
        hallados = [m for m in patron.finditer(plano)
                    if " ".join(m.group(0).upper().split()) != nuevo_norm]
        if not hallados:
            continue
        for m in reversed(hallados):
            viejo = m.group(0)
            nuevo = condado.upper() if viejo.isupper() else condado
            r = DB.TextRange(m.start(), len(viejo))
            formato = [(ft.GetBoldStatus(r), ft.SetBoldStatus),
                       (ft.GetItalicStatus(r), ft.SetItalicStatus),
                       (ft.GetUnderlineStatus(r), ft.SetUnderlineStatus)]
            ft.SetPlainText(r, nuevo)
            r_nuevo = DB.TextRange(m.start(), len(nuevo))
            for estado, aplicar in formato:
                if estado == DB.FormatStatus.All:
                    aplicar(r_nuevo, True)
                elif estado == getattr(DB.FormatStatus, "None"):
                    aplicar(r_nuevo, False)
            total += 1
        nota.SetFormattedText(ft)
    return total
