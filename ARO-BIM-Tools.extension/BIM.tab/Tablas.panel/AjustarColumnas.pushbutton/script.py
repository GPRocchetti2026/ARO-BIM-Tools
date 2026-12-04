# -*- coding: utf-8 -*-
"""Ensancha cada columna de las tablas de planificacion al ancho del texto
mas largo de esa columna, para que todas las filas queden en una sola linea.

Se aplica a: la tabla activa, o las tablas seleccionadas en un plano,
o (si no hay ninguna) a las que elijas de una lista."""

__title__ = "Ajustar\nColumnas"

import clr
clr.AddReference("System.Drawing")
from System.Drawing import Bitmap, Graphics, Font, FontStyle, GraphicsUnit, PointF, StringFormat

from pyrevit import revit, DB, forms, script

doc = revit.doc
output = script.get_output()

# ---------------------------------------------------------------------------
# CONFIGURACION
# ---------------------------------------------------------------------------
MARGEN_MM = 3.0       # holgura total por columna (izquierda + derecha), en mm de papel
ANCHO_MIN_MM = 8.0    # ancho minimo de columna
ANCHO_MAX_MM = None   # ancho maximo (None = sin limite)
# En Revit el "Tamano de texto" equivale a la altura de las mayusculas; la
# fuente se mide por su "em". Ratio altura-mayuscula/em (~0.716 en Arial).
# Si las columnas salen anchas de mas, sube este valor; si se cortan, bajalo.
RATIO_MAYUSCULA = 0.716

MM_A_PIES = 1.0 / 304.8
EM_MEDIDA = 100.0     # tamano en px con el que se mide la fuente


# ---------------------------------------------------------------------------
# Medicion de texto
# ---------------------------------------------------------------------------
_graphics = Graphics.FromImage(Bitmap(1, 1))
_formato = StringFormat.GenericTypographic
_fuentes = {}
_estilos = {}


def estilo_de_texto(text_type_id):
    """(fuente, tamano_pies, factor_ancho, negrita, cursiva) de un TextNoteType."""
    clave = text_type_id.ToString()
    if clave in _estilos:
        return _estilos[clave]
    tt = doc.GetElement(text_type_id)
    estilo = ("Arial", 2.5 * MM_A_PIES, 1.0, False, False)
    if tt is not None:
        def p(bip):
            return tt.get_Parameter(bip)
        estilo = (
            p(DB.BuiltInParameter.TEXT_FONT).AsString() or "Arial",
            p(DB.BuiltInParameter.TEXT_SIZE).AsDouble(),
            p(DB.BuiltInParameter.TEXT_WIDTH_SCALE).AsDouble() or 1.0,
            p(DB.BuiltInParameter.TEXT_STYLE_BOLD).AsInteger() == 1,
            p(DB.BuiltInParameter.TEXT_STYLE_ITALIC).AsInteger() == 1,
        )
    _estilos[clave] = estilo
    return estilo


def ancho_texto_pies(texto, estilo):
    nombre, tamano, factor, negrita, cursiva = estilo
    clave = (nombre, negrita, cursiva)
    fuente = _fuentes.get(clave)
    if fuente is None:
        fs = FontStyle.Regular
        if negrita:
            fs = fs | FontStyle.Bold
        if cursiva:
            fs = fs | FontStyle.Italic
        fuente = Font(nombre, EM_MEDIDA, fs, GraphicsUnit.Pixel)
        _fuentes[clave] = fuente
    ancho_px = max(_graphics.MeasureString(linea, fuente, PointF(0, 0), _formato).Width
                   for linea in texto.splitlines() or [""])
    em_pies = tamano / RATIO_MAYUSCULA
    return ancho_px / EM_MEDIDA * em_pies * factor


# ---------------------------------------------------------------------------
# Ajuste de una tabla
# ---------------------------------------------------------------------------
def encabezados(vs):
    defn = vs.Definition
    res = set()
    for i in range(defn.GetFieldCount()):
        f = defn.GetField(i)
        if not f.IsHidden:
            res.add(f.ColumnHeading)
    return res


def ajustar_tabla(vs):
    seccion = vs.GetTableData().GetSectionData(DB.SectionType.Body)
    est_cuerpo = estilo_de_texto(vs.BodyTextTypeId)
    est_encab = estilo_de_texto(vs.HeaderTextTypeId)
    titulos = encabezados(vs)
    n_filas = seccion.NumberOfRows
    n_cols = seccion.NumberOfColumns
    primera_fila = seccion.FirstRowNumber
    primera_col = seccion.FirstColumnNumber

    cambios = 0
    for c in range(primera_col, primera_col + n_cols):
        maximo = 0.0
        for r in range(primera_fila, primera_fila + n_filas):
            # Ignorar celdas combinadas (encabezados agrupados)
            try:
                m = seccion.GetMergedCell(r, c)
                if m.Left != m.Right:
                    continue
            except Exception:
                pass
            try:
                texto = vs.GetCellText(DB.SectionType.Body, r, c)
            except Exception:
                continue
            if not texto:
                continue
            # Las filas de encabezado de columna usan el estilo de encabezado
            es_encab = r < primera_fila + 5 and texto in titulos
            ancho = ancho_texto_pies(texto, est_encab if es_encab else est_cuerpo)
            maximo = max(maximo, ancho)

        nuevo = maximo + MARGEN_MM * MM_A_PIES
        nuevo = max(nuevo, ANCHO_MIN_MM * MM_A_PIES)
        if ANCHO_MAX_MM:
            nuevo = min(nuevo, ANCHO_MAX_MM * MM_A_PIES)
        if abs(seccion.GetColumnWidth(c) - nuevo) > 1e-6:
            seccion.SetColumnWidth(c, nuevo)
            cambios += 1
    return cambios


# ---------------------------------------------------------------------------
# Elegir tablas
# ---------------------------------------------------------------------------
def es_tabla_valida(v):
    return (isinstance(v, DB.ViewSchedule) and not v.IsTemplate
            and not v.IsTitleblockRevisionSchedule)


tablas = []
if es_tabla_valida(doc.ActiveView):
    tablas = [doc.ActiveView]
else:
    for el in revit.get_selection():
        if isinstance(el, DB.ScheduleSheetInstance):
            vs = doc.GetElement(el.ScheduleId)
            if es_tabla_valida(vs) and vs.Id not in [t.Id for t in tablas]:
                tablas.append(vs)

if not tablas:
    todas = sorted((v for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewSchedule)
                    if es_tabla_valida(v)), key=lambda v: v.Name)
    if not todas:
        forms.alert("No hay tablas de planificacion en el modelo.", exitscript=True)
    tablas = forms.SelectFromList.show(
        todas, name_attr="Name", multiselect=True,
        title="Tablas a ajustar", button_name="Ajustar columnas")
    if not tablas:
        script.exit()

# ---------------------------------------------------------------------------
# Ejecutar
# ---------------------------------------------------------------------------
with revit.Transaction("Ajustar ancho de columnas"):
    resultados = [(vs, ajustar_tabla(vs)) for vs in tablas]

if len(resultados) > 1 or not es_tabla_valida(doc.ActiveView):
    output.print_md("## Columnas ajustadas")
    for vs, n in resultados:
        output.print_md("- **{}**: {} columna(s) modificadas".format(vs.Name, n))
