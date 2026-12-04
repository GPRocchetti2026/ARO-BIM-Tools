# -*- coding: utf-8 -*-
"""Configura las líneas del Underlay en todas las plantas que lo tengan:
patrón Overhead / Dash / Dashed, grosor 1 y gris 50% (RGB 128).

El diálogo global "Halftone/Underlay" de Revit no está en la API, así que se
aplican Overrides gráficos (Override Graphics in View > By Element) a los
elementos que aparecen en cada vista solo gracias al underlay.

Shift+clic: quita esos overrides de líneas en las mismas vistas.
Si cambias el underlay de una vista, vuelve a pulsar el botón.
"""

from Autodesk.Revit.DB import (
    CategoryType,
    Color,
    ElementId,
    FilteredElementCollector,
    GraphicsStyleType,
    Level,
    LinePatternElement,
    OverrideGraphicSettings,
    PlanViewPlane,
    PlanViewRange,
    Transaction,
    ViewPlan,
)
from Autodesk.Revit.UI import TaskDialog

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
PATRONES = ["Overhead", "Dash", "Dashed"]   # se usa el primero que exista
GROSOR = 1
COLOR = Color(128, 128, 128)                # negro al 50%
TOL = 0.01                                  # pies

uidoc = __revit__.ActiveUIDocument
doc = uidoc.Document
QUITAR = __shiftclick__  # noqa: F821  (variable que define pyRevit)
TITULO = u"Líneas Underlay"


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def id_valor(eid):
    return eid.Value if hasattr(eid, "Value") else eid.IntegerValue


def buscar_patron():
    """Devuelve (id, nombre) del patrón de línea a usar, o (None, None)."""
    patrones = {}
    for p in FilteredElementCollector(doc).OfClass(LinePatternElement):
        patrones[p.Name.strip().lower()] = p
    for nombre in PATRONES:
        p = patrones.get(nombre.lower())
        if p:
            return p.Id, p.Name
    # Plan B: un estilo de línea (Lines) llamado "Overhead" con su patrón
    lineas = doc.Settings.Categories.get_Item("Lines")
    if lineas:
        for sub in lineas.SubCategories:
            if sub.Name.strip().lower() == "overhead":
                pid = sub.GetLinePatternId(GraphicsStyleType.Projection)
                if pid and pid != ElementId.InvalidElementId:
                    return pid, u"estilo Overhead"
    return None, None


def niveles_ordenados():
    niveles = list(FilteredElementCollector(doc).OfClass(Level))
    return sorted(niveles, key=lambda l: l.ProjectElevation)


NIVELES = niveles_ordenados()


def nivel_contiguo(nivel, paso):
    """Nivel inmediatamente abajo (paso=-1) o arriba (paso=+1)."""
    ids = [id_valor(l.Id) for l in NIVELES]
    try:
        i = ids.index(id_valor(nivel.Id)) + paso
    except ValueError:
        return None
    if 0 <= i < len(NIVELES):
        return NIVELES[i]
    return None


def vistas_con_underlay():
    vistas = []
    for v in FilteredElementCollector(doc).OfClass(ViewPlan):
        if v.IsTemplate:
            continue
        try:
            base = v.GetUnderlayBaseLevel()
        except Exception:
            continue
        if base and base != ElementId.InvalidElementId:
            vistas.append(v)
    return sorted(vistas, key=lambda v: v.Name)


def ids_visibles(vista):
    ids = set()
    for e in FilteredElementCollector(doc, vista.Id).WhereElementIsNotElementType():
        cat = e.Category
        if cat is not None and cat.CategoryType == CategoryType.Model:
            ids.add(id_valor(e.Id))
    return ids


def ids_sin_underlay(vista):
    """Elementos visibles con el underlay apagado (cambio temporal, se deshace)."""
    t = Transaction(doc, "temp underlay")
    t.Start()
    try:
        vista.SetUnderlayBaseLevel(ElementId.InvalidElementId)
        doc.Regenerate()
        return ids_visibles(vista)
    finally:
        t.RollBack()


def fondo_vista(vista):
    """Cota (interna) del fondo de la profundidad de vista."""
    vr = vista.GetViewRange()
    plano = PlanViewPlane.ViewDepthPlane
    lid = vr.GetLevelId(plano)
    if lid == PlanViewRange.Unlimited:
        return None
    if lid == PlanViewRange.Current:
        nivel = vista.GenLevel
    elif lid == PlanViewRange.LevelBelow:
        nivel = nivel_contiguo(vista.GenLevel, -1)
    elif lid == PlanViewRange.LevelAbove:
        nivel = nivel_contiguo(vista.GenLevel, +1)
    else:
        nivel = doc.GetElement(lid)
    if nivel is None:
        return None
    return nivel.ProjectElevation + vr.GetOffset(plano)


def ids_por_geometria(vista):
    """Plan B: elementos dentro del rango del underlay y por debajo de la
    profundidad de vista (que no sean del nivel de la propia vista)."""
    fondo = fondo_vista(vista)
    if fondo is None:
        return set()
    base = doc.GetElement(vista.GetUnderlayBaseLevel())
    tope_id = vista.GetUnderlayTopLevel()
    tope = doc.GetElement(tope_id) if tope_id != ElementId.InvalidElementId else None
    if tope is None:
        tope = nivel_contiguo(base, +1)
    z_min = base.ProjectElevation
    z_max = tope.ProjectElevation if tope else float("inf")
    nivel_vista = id_valor(vista.GenLevel.Id) if vista.GenLevel else None

    ids = set()
    for e in FilteredElementCollector(doc).WhereElementIsNotElementType():
        cat = e.Category
        if cat is None or cat.CategoryType != CategoryType.Model or e.ViewSpecific:
            continue
        bb = e.get_BoundingBox(None)
        if bb is None:
            continue
        if bb.Max.Z < z_min - TOL or bb.Min.Z > z_max + TOL:
            continue
        if bb.Max.Z > fondo + TOL:
            continue
        lid = getattr(e, "LevelId", None)
        if lid is not None and nivel_vista is not None and id_valor(lid) == nivel_vista:
            continue
        ids.add(id_valor(e.Id))
    return ids


def elementos_underlay(vista):
    con = ids_visibles(vista)
    sin = ids_sin_underlay(vista)
    ids = con - sin
    metodo = "visibilidad"
    if not ids:
        ids = ids_por_geometria(vista)
        metodo = "geometría"
    return ids, metodo


def aplicar(vista, ids, patron_id):
    for v in ids:
        eid = ElementId(v)
        ogs = vista.GetElementOverrides(eid)
        if QUITAR:
            ogs.SetProjectionLinePatternId(ElementId.InvalidElementId)
            ogs.SetProjectionLineWeight(OverrideGraphicSettings.InvalidPenNumber)
            ogs.SetProjectionLineColor(Color.InvalidColorValue)
        else:
            ogs.SetProjectionLinePatternId(patron_id)
            ogs.SetProjectionLineWeight(GROSOR)
            ogs.SetProjectionLineColor(COLOR)
        vista.SetElementOverrides(eid, ogs)


# ---------------------------------------------------------------------------
# Programa principal
# ---------------------------------------------------------------------------
def main():
    vistas = vistas_con_underlay()
    if not vistas:
        TaskDialog.Show(TITULO, u"No hay plantas con Underlay en este proyecto.")
        return

    patron_id, patron_nombre = None, None
    if not QUITAR:
        patron_id, patron_nombre = buscar_patron()
        if patron_id is None:
            TaskDialog.Show(TITULO, u"No encontré ningún patrón de línea llamado {}.\n"
                            u"Créalo en Manage > Additional Settings > Line Patterns."
                            .format(" / ".join(PATRONES)))
            return

    # Primero se calculan los elementos de cada vista (con transacciones
    # temporales que se deshacen) y después se aplica todo de una vez.
    trabajo, informe, errores = [], [], []
    for v in vistas:
        try:
            ids, metodo = elementos_underlay(v)
            trabajo.append((v, ids))
            informe.append(u"{}: {} elementos ({})".format(v.Name, len(ids), metodo))
        except Exception as e:
            errores.append(u"{}: {}".format(v.Name, e))

    t = Transaction(doc, u"Quitar líneas Underlay" if QUITAR else u"Líneas Underlay")
    t.Start()
    try:
        for v, ids in trabajo:
            aplicar(v, ids, patron_id)
        t.Commit()
    except Exception as e:
        t.RollBack()
        TaskDialog.Show(TITULO, u"Error, no se ha cambiado nada:\n\n{}".format(e))
        return

    if QUITAR:
        cabecera = u"Overrides quitados en {} vista(s):".format(len(trabajo))
    else:
        cabecera = u"Patrón: {}  ·  grosor {}  ·  gris RGB 128\n{} vista(s):".format(
            patron_nombre, GROSOR, len(trabajo))
    msg = cabecera + u"\n" + u"\n".join(informe)
    if errores:
        msg += u"\n\nCon errores:\n" + u"\n".join(errores)
    TaskDialog.Show(TITULO, msg)


main()
