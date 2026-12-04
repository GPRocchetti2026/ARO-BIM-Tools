# -*- coding: utf-8 -*-
"""Acota la longitud de los muros seleccionados en la planta activa.

Uso:
  1. Abre una vista de planta.
  2. Selecciona muros (antes o después de pulsar el botón).
  3. Indica la separación de la cota respecto a la cara exterior del muro
     y si quieres acotar también los huecos (puertas / ventanas).

Compatible con Revit 2025+ (pyRevit, IronPython 2.7 o CPython).
"""

from pyrevit import revit, DB, forms, script
from Autodesk.Revit.UI.Selection import ObjectType, ISelectionFilter
from Autodesk.Revit.Exceptions import OperationCanceledException

doc = revit.doc
uidoc = revit.uidoc
view = doc.ActiveView
output = script.get_output()

TOL = 1e-6


# ---------------------------------------------------------------------------
# Selección
# ---------------------------------------------------------------------------
class WallFilter(ISelectionFilter):
    def AllowElement(self, element):
        return isinstance(element, DB.Wall)

    def AllowReference(self, reference, point):
        return False


def get_walls():
    walls = [doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds()]
    walls = [w for w in walls if isinstance(w, DB.Wall)]
    if walls:
        return walls
    try:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element, WallFilter(),
            "Selecciona los muros a acotar y pulsa Finalizar")
    except OperationCanceledException:
        return []
    return [doc.GetElement(r) for r in refs]


# ---------------------------------------------------------------------------
# Geometría
# ---------------------------------------------------------------------------
def iter_solids(geom_elem):
    for obj in geom_elem:
        if isinstance(obj, DB.Solid) and obj.Faces.Size > 0:
            yield obj
        elif isinstance(obj, DB.GeometryInstance):
            for sub in iter_solids(obj.GetInstanceGeometry()):
                yield sub


def wall_end_references(wall, direction):
    """Devuelve (ref_inicio, ref_fin) de las caras extremas del muro.

    Busca caras planas cuya normal sea paralela al eje del muro y se queda con
    las dos más alejadas entre sí a lo largo de ese eje.
    """
    opts = DB.Options()
    opts.ComputeReferences = True
    opts.IncludeNonVisibleObjects = False
    opts.View = view

    geom = wall.get_Geometry(opts)
    if geom is None:
        return None

    candidates = []  # (posición a lo largo del eje, referencia)
    for solid in iter_solids(geom):
        for face in solid.Faces:
            if not isinstance(face, DB.PlanarFace) or face.Reference is None:
                continue
            if abs(abs(face.FaceNormal.DotProduct(direction)) - 1.0) > 1e-3:
                continue
            candidates.append((face.Origin.DotProduct(direction), face.Reference))

    if len(candidates) < 2:
        return None
    candidates.sort(key=lambda c: c[0])
    start, end = candidates[0], candidates[-1]
    if abs(end[0] - start[0]) < TOL:
        return None
    return start[1], end[1]


def opening_references(wall):
    """Referencias izquierda/derecha de puertas y ventanas alojadas en el muro."""
    refs = []
    for eid in wall.FindInserts(True, False, False, False):
        inst = doc.GetElement(eid)
        if not isinstance(inst, DB.FamilyInstance):
            continue
        for ref_type in (DB.FamilyInstanceReferenceType.Left,
                         DB.FamilyInstanceReferenceType.Right):
            found = list(inst.GetReferences(ref_type))
            if found:
                refs.append(found[0])
    return refs


def dimension_line(wall, offset):
    """Línea paralela al muro desplazada hacia su cara exterior."""
    curve = wall.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    shift = wall.Orientation.Multiply(wall.Width / 2.0 + offset)
    return DB.Line.CreateBound(p0.Add(shift), p1.Add(shift))


def make_ref_array(refs):
    arr = DB.ReferenceArray()
    for r in refs:
        arr.Append(r)
    return arr


# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------
def main():
    if not isinstance(view, DB.ViewPlan):
        forms.alert("Abre una vista de planta antes de ejecutar el script.",
                    exitscript=True)

    walls = get_walls()
    if not walls:
        script.exit()

    offset_txt = forms.ask_for_string(
        default="50",
        prompt="Separación de la cota respecto a la cara exterior del muro (cm):",
        title="Acotar muros")
    if offset_txt is None:
        script.exit()
    try:
        offset_cm = float(offset_txt.replace(",", "."))
    except ValueError:
        forms.alert("Valor no válido: {}".format(offset_txt), exitscript=True)
    offset = DB.UnitUtils.ConvertToInternalUnits(offset_cm, DB.UnitTypeId.Centimeters)

    mode = forms.CommandSwitchWindow.show(
        ["Solo longitud total", "Huecos en cadena + longitud total"],
        message="¿Qué quieres acotar?")
    if not mode:
        script.exit()
    with_openings = mode.startswith("Huecos")

    created = 0
    skipped = []

    with revit.Transaction("Acotar muros"):
        for wall in walls:
            curve = wall.Location.Curve if isinstance(wall.Location, DB.LocationCurve) else None
            if not isinstance(curve, DB.Line):
                skipped.append((wall, "muro curvo o sin línea de ubicación"))
                continue

            direction = curve.Direction.Normalize()
            ends = wall_end_references(wall, direction)
            if ends is None:
                skipped.append((wall, "no se encontraron caras extremas (¿uniones en inglete?)"))
                continue

            line = dimension_line(wall, offset)

            try:
                if with_openings:
                    open_refs = opening_references(wall)
                    if open_refs:
                        chain = [ends[0]] + open_refs + [ends[1]]
                        doc.Create.NewDimension(view, line, make_ref_array(chain))
                        created += 1
                        # La cota total se coloca un escalón más afuera.
                        line = dimension_line(wall, offset * 2)

                doc.Create.NewDimension(view, line, make_ref_array(ends))
                created += 1
            except Exception as ex:
                skipped.append((wall, str(ex)))

    output.print_md("### Acotar muros")
    output.print_md("**{}** cotas creadas en **{}** muros.".format(created, len(walls)))
    if skipped:
        output.print_md("**Muros omitidos:**")
        for wall, reason in skipped:
            output.print_md("- {} → {}".format(output.linkify(wall.Id), reason))


main()
