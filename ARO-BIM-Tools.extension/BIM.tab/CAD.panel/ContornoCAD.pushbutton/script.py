# -*- coding: utf-8 -*-
"""Crea pisos, techos o regiones rellenas a partir de las líneas de un CAD
importado o vinculado, haciendo clic dentro de cada área cerrada (como el
"pick internal point" del sombreado de AutoCAD).

1. Elegir el CAD (si hay uno solo en la vista se toma directo).
2. Elegir las capas que forman los contornos.
3. Elegir qué crear (piso, techo o región rellena) y su tipo.
4. Clic dentro de cada área; Esc para terminar.

Las islas interiores (columnas, ductos, etc.) se restan como huecos si se elige.
"""

import math

from Autodesk.Revit.DB import (
    Arc, BuiltInParameter, Ceiling, CeilingType, CurveLoop, ElementId,
    FilledRegion, FilledRegionType, FilteredElementCollector, Floor, FloorType,
    GeometryInstance, ImportInstance, Line, Options, PolyLine, SketchPlane,
    SpecTypeId, Transform, UnitFormatUtils, ViewDrafting, ViewPlan, XYZ
)
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectSnapTypes, ObjectType
from System.Collections.Generic import List
from pyrevit import revit, forms, script

from contornos_cad import Grafo

doc = revit.doc
uidoc = revit.uidoc
view = doc.ActiveView
output = script.get_output()

TOL = 0.01  # pies (~3 mm): huecos menores entre líneas del CAD se consideran cerrados

PISO = "Piso (Floor)"
TECHO = "Techo (Ceiling)"
REGION = "Región rellena (Filled Region)"


# --- Utilidades -------------------------------------------------------------
class FiltroCAD(ISelectionFilter):
    def AllowElement(self, elem):
        return isinstance(elem, ImportInstance)

    def AllowReference(self, ref, pt):
        return False


def nombre_tipo(tipo):
    return tipo.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM).AsString()


def obtener_cad():
    sel = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
    sel = [e for e in sel if isinstance(e, ImportInstance)]
    if sel:
        return sel[0]
    en_vista = list(FilteredElementCollector(doc, view.Id).OfClass(ImportInstance))
    if len(en_vista) == 1:
        return en_vista[0]
    if not en_vista:
        forms.alert("No hay ningún CAD importado o vinculado en esta vista.", exitscript=True)
    try:
        ref = uidoc.Selection.PickObject(ObjectType.Element, FiltroCAD(),
                                         "Selecciona el CAD importado")
    except OperationCanceledException:
        script.exit()
    return doc.GetElement(ref)


def nombre_capa(obj):
    try:
        gs = doc.GetElement(obj.GraphicsStyleId)
        return gs.GraphicsStyleCategory.Name
    except Exception:
        return "(sin capa)"


def xy(p):
    return (p.X, p.Y)


def a_segmentos(curva):
    """Convierte una curva Revit (ya en coordenadas del modelo) en segmentos 2D."""
    if isinstance(curva, Line):
        return [('L', xy(curva.GetEndPoint(0)), xy(curva.GetEndPoint(1)))]
    if isinstance(curva, Arc) and abs(abs(curva.Normal.Z) - 1.0) < 1e-6:
        if not curva.IsBound:
            return [('A', xy(curva.Center), curva.Radius, 0.0, 2 * math.pi)]
        c = curva.Center
        p0, p1 = curva.GetEndPoint(0), curva.GetEndPoint(1)
        pm = curva.Evaluate(0.5, True)
        ang = lambda p: math.atan2(p.Y - c.Y, p.X - c.X)  # noqa: E731
        a0, a1, am = ang(p0), ang(p1), ang(pm)
        barrido = (a1 - a0) % (2 * math.pi)
        if (am - a0) % (2 * math.pi) < barrido:  # antihorario de p0 a p1
            return [('A', xy(c), curva.Radius, a0, barrido)]
        return [('A', xy(c), curva.Radius, a1, (a0 - a1) % (2 * math.pi))]
    # elipses, splines, arcos no horizontales: polilínea
    pts = list(curva.Tessellate())
    return [('L', xy(a), xy(b)) for a, b in zip(pts, pts[1:])]


def leer_capas(cad):
    """{capa: [segmentos]} con la geometría visible del CAD en la vista activa."""
    opt = Options()
    opt.View = view
    capas = {}

    def recorrer(geo, tr):
        for obj in geo:
            if isinstance(obj, GeometryInstance):
                recorrer(obj.GetSymbolGeometry(), tr.Multiply(obj.Transform))
            elif isinstance(obj, PolyLine):
                pts = list(obj.GetTransformed(tr).GetCoordinates())
                segs = [('L', xy(a), xy(b)) for a, b in zip(pts, pts[1:])]
                capas.setdefault(nombre_capa(obj), []).extend(segs)
            elif hasattr(obj, "CreateTransformed"):  # Curve
                try:
                    segs = a_segmentos(obj.CreateTransformed(tr))
                except Exception:
                    continue
                capas.setdefault(nombre_capa(obj), []).extend(segs)

    recorrer(cad.get_Geometry(opt), Transform.Identity)
    return capas


def lazo_revit(semiaristas, grafo, z):
    lazo = CurveLoop()
    for he in semiaristas:
        p0, p1, pm = he.puntos(grafo)
        a, b = XYZ(p0[0], p0[1], z), XYZ(p1[0], p1[1], z)
        if pm is None:
            lazo.Append(Line.CreateBound(a, b))
        else:
            lazo.Append(Arc.Create(a, b, XYZ(pm[0], pm[1], z)))
    return lazo


# --- Vista ------------------------------------------------------------------
es_planta = isinstance(view, ViewPlan)
if not (es_planta or isinstance(view, ViewDrafting)):
    forms.alert("Abre una vista de planta, de techo o de dibujo (drafting).", exitscript=True)

# --- CAD y capas ------------------------------------------------------------
cad = obtener_cad()
capas = leer_capas(cad)
capas = dict((k, v) for k, v in capas.items() if v)
if not capas:
    forms.alert("El CAD no tiene líneas visibles en esta vista.", exitscript=True)

if len(capas) == 1:
    elegidas = list(capas)
else:
    etiquetas = dict(("{}  ({} líneas)".format(k, len(v)), k) for k, v in capas.items())
    res = forms.SelectFromList.show(
        sorted(etiquetas), title="Capas que forman los contornos",
        multiselect=True, button_name="Usar estas capas")
    if not res:
        script.exit()
    elegidas = [etiquetas[r] for r in res]

segmentos = []
for k in elegidas:
    segmentos.extend(capas[k])

# --- Qué crear --------------------------------------------------------------
opciones = [REGION] + ([PISO, TECHO] if es_planta else [])
modo = forms.CommandSwitchWindow.show(opciones, message="¿Qué querés crear?")
if not modo:
    script.exit()

clase_tipo = {PISO: FloorType, TECHO: CeilingType, REGION: FilledRegionType}[modo]
tipos = [t for t in FilteredElementCollector(doc).OfClass(clase_tipo)
         if not (modo == PISO and t.IsFoundationSlab)]
if not tipos:
    forms.alert("No hay tipos de {} en el proyecto.".format(modo), exitscript=True)
por_nombre = dict((nombre_tipo(t), t) for t in tipos)
nombre = forms.SelectFromList.show(sorted(por_nombre), title="Tipo de {}".format(modo),
                                   multiselect=False, button_name="Usar este tipo")
if not nombre:
    script.exit()
tipo = por_nombre[nombre]

nivel = view.GenLevel if es_planta else None
if modo in (PISO, TECHO) and nivel is None:
    forms.alert("La vista no tiene nivel asociado.", exitscript=True)

altura_techo = None
if modo == TECHO:
    unidades = doc.GetUnits()
    txt = forms.ask_for_string(
        default=UnitFormatUtils.Format(unidades, SpecTypeId.Length, 8.0, False),
        prompt="Altura del techo sobre el nivel '{}':".format(nivel.Name),
        title="Altura del techo")
    if txt is None:
        script.exit()
    ok, altura_techo = UnitFormatUtils.TryParse(unidades, SpecTypeId.Length, txt)
    if not ok:
        forms.alert("No se entiende la altura '{}'.".format(txt), exitscript=True)

restar_islas = forms.alert(
    "¿Restar como huecos las islas cerradas que queden dentro de cada área "
    "(columnas, ductos, etc.)?", yes=True, no=True)

# --- Grafo de contornos -----------------------------------------------------
with forms.ProgressBar(title="Analizando {} líneas del CAD...".format(len(segmentos)),
                       indeterminate=True):
    grafo = Grafo(segmentos, TOL)
if not grafo.acotadas:
    forms.alert("Las capas elegidas no forman ningún contorno cerrado "
                "(tolerancia {:.0f} mm).".format(TOL * 304.8), exitscript=True)

z = nivel.Elevation if nivel else 0.0


def crear(cara, huecos):
    lazos = List[CurveLoop]()
    lazos.Add(lazo_revit(cara.aristas, grafo, z))
    for h in huecos:
        lazos.Add(lazo_revit(h.aristas, grafo, z))
    if modo == PISO:
        return Floor.Create(doc, lazos, tipo.Id, nivel.Id)
    if modo == TECHO:
        el = Ceiling.Create(doc, lazos, tipo.Id, nivel.Id)
        p = el.get_Parameter(BuiltInParameter.CEILING_HEIGHTABOVELEVEL_PARAM)
        if p and not p.IsReadOnly:
            p.Set(altura_techo)
        return el
    return FilledRegion.Create(doc, tipo.Id, view.Id, lazos)


# --- Clics ------------------------------------------------------------------
if view.SketchPlane is None:
    with revit.Transaction("Plano de trabajo"):
        if nivel:
            view.SketchPlane = SketchPlane.Create(doc, nivel.Id)
        else:
            from Autodesk.Revit.DB import Plane
            view.SketchPlane = SketchPlane.Create(
                doc, Plane.CreateByNormalAndOrigin(XYZ.BasisZ, XYZ.Zero))

creados = []
errores = []
while True:
    try:
        pt = uidoc.Selection.PickPoint(
            getattr(ObjectSnapTypes, "None"),   # "None" es palabra reservada en Python
            "Clic dentro de un área cerrada ({} creados). Esc para terminar".format(len(creados)))
    except OperationCanceledException:
        break
    p = (pt.X, pt.Y)
    cara = grafo.cara_en_punto(p)
    if cara is None:
        forms.toast("No hay un contorno cerrado alrededor de ese punto.", title="Contorno CAD")
        continue
    huecos = grafo.islas_en(cara, p) if restar_islas else []
    try:
        with revit.Transaction("Contorno desde CAD"):
            el = crear(cara, huecos)
        creados.append(el.Id)
    except Exception as ex:
        errores.append((p, str(ex)))
        forms.toast("No se pudo crear: {}".format(ex), title="Contorno CAD")
    uidoc.RefreshActiveView()

# --- Resultado --------------------------------------------------------------
if creados:
    uidoc.Selection.SetElementIds(List[ElementId](creados))
if errores:
    output.print_md("## Contorno desde CAD — {} creados, {} con error".format(
        len(creados), len(errores)))
    for p, msg in errores:
        print("Punto ({:.2f}, {:.2f}): {}".format(p[0], p[1], msg))
elif creados:
    forms.toast("{} elemento(s) creados: {} '{}'.".format(len(creados), modo, nombre),
                title="Contorno CAD")
