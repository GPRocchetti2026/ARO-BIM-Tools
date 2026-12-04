# -*- coding: utf-8 -*-
"""Cotas interiores libres: de cara acabada a cara acabada de muro.

Desde un punto dentro de cada espacio se lanzan rayos en horizontal y en
vertical (según la orientación de la vista) hasta la cara de muro más cercana
en cada sentido, y se crea una cota entre esas dos caras.

Origen de los puntos:
  - Habitaciones seleccionadas (su punto de ubicación), o
  - Todas las habitaciones visibles en la vista, o
  - Puntos que marques con clics dentro de cada espacio (Esc para terminar).

Compatible con Revit 2025+ (pyRevit, IronPython 2.7 o CPython).
"""

from pyrevit import revit, DB, forms, script
from Autodesk.Revit.UI.Selection import ObjectSnapTypes
from Autodesk.Revit.Exceptions import OperationCanceledException

doc = revit.doc
uidoc = revit.uidoc
view = doc.ActiveView
output = script.get_output()

TOL = 1e-4
PARALLEL_TOL = 1e-3

MODE_VIEW = "Todas las habitaciones de la vista"
MODE_PICK = "Marcar puntos dentro de los espacios"


# ---------------------------------------------------------------------------
# Caras de muro
# ---------------------------------------------------------------------------
class WallFace(object):
    """Cara vertical plana de un muro, con sus datos en planta precalculados."""

    def __init__(self, face, normal):
        self.reference = face.Reference
        self.normal = normal                                  # horizontal, unitaria
        self.origin = face.Origin
        self.tangent = DB.XYZ(-normal.Y, normal.X, 0)         # dirección en planta

        pts = []
        for loop in face.EdgeLoops:
            for edge in loop:
                pts.extend(edge.Tessellate())
        us = [p.DotProduct(self.tangent) for p in pts]
        zs = [p.Z for p in pts]
        self.umin, self.umax = min(us), max(us)
        self.zmin, self.zmax = min(zs), max(zs)

    def hit(self, p, d):
        """Distancia desde p hasta la cara siguiendo d, o None si no la toca."""
        denom = self.normal.DotProduct(d)
        if abs(denom) < PARALLEL_TOL:
            return None
        t = self.normal.DotProduct(self.origin.Subtract(p)) / denom
        if t <= TOL:
            return None
        if not (self.zmin - TOL <= p.Z <= self.zmax + TOL):
            return None
        u = p.Add(d.Multiply(t)).DotProduct(self.tangent)
        if not (self.umin - TOL <= u <= self.umax + TOL):
            return None
        return t


def iter_solids(geom_elem):
    for obj in geom_elem:
        if isinstance(obj, DB.Solid) and obj.Faces.Size > 0:
            yield obj
        elif isinstance(obj, DB.GeometryInstance):
            for sub in iter_solids(obj.GetInstanceGeometry()):
                yield sub


def collect_wall_faces():
    opts = DB.Options()
    opts.ComputeReferences = True
    opts.View = view

    faces = []
    walls = DB.FilteredElementCollector(doc, view.Id).OfClass(DB.Wall)
    for wall in walls:
        geom = wall.get_Geometry(opts)
        if geom is None:
            continue
        for solid in iter_solids(geom):
            for face in solid.Faces:
                if not isinstance(face, DB.PlanarFace) or face.Reference is None:
                    continue
                n = face.FaceNormal
                if abs(n.Z) > PARALLEL_TOL:          # solo caras verticales
                    continue
                faces.append(WallFace(face, DB.XYZ(n.X, n.Y, 0).Normalize()))
    return faces


def nearest_face(faces, p, d):
    best, best_t = None, None
    for f in faces:
        t = f.hit(p, d)
        if t is not None and (best_t is None or t < best_t):
            best, best_t = f, t
    return best, best_t


# ---------------------------------------------------------------------------
# Puntos de partida
# ---------------------------------------------------------------------------
def cut_plane_elevation():
    vr = view.GetViewRange()
    level = doc.GetElement(vr.GetLevelId(DB.PlanViewPlane.CutPlane))
    base = level.ProjectElevation if level else view.GenLevel.ProjectElevation
    return base + vr.GetOffset(DB.PlanViewPlane.CutPlane)


def room_points(rooms):
    pts = []
    for room in rooms:
        if room.Area <= 0 or room.Location is None:
            continue
        pts.append(room.Location.Point)
    return pts


def selected_rooms():
    elems = [doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds()]
    return [e for e in elems
            if e.Category and e.Category.BuiltInCategory == DB.BuiltInCategory.OST_Rooms]


def rooms_in_view():
    return list(DB.FilteredElementCollector(doc, view.Id)
                .OfCategory(DB.BuiltInCategory.OST_Rooms)
                .WhereElementIsNotElementType())




# ---------------------------------------------------------------------------
# Acotado
# ---------------------------------------------------------------------------
def flat(v):
    return DB.XYZ(v.X, v.Y, 0).Normalize()


class Dimensioner(object):
    """Acota puntos de uno en uno y acumula el resumen."""

    def __init__(self, faces):
        self.faces = faces
        self.z = cut_plane_elevation()
        self.directions = [("horizontal", flat(view.RightDirection)),
                           ("vertical", flat(view.UpDirection))]
        self.points = 0
        self.created = 0
        self.skipped = []

    def dimension_point(self, pt):
        """Crea las cotas de un punto. Debe llamarse dentro de una transacción."""
        self.points += 1
        i = self.points
        p = DB.XYZ(pt.X, pt.Y, self.z)
        base = DB.XYZ(pt.X, pt.Y, pt.Z)
        for label, d in self.directions:
            fa, ta = nearest_face(self.faces, p, d)
            fb, tb = nearest_face(self.faces, p, d.Negate())
            if fa is None or fb is None:
                self.skipped.append((i, label, "no hay muro en ambos sentidos"))
                continue
            if (abs(abs(fa.normal.DotProduct(d)) - 1) > PARALLEL_TOL or
                    abs(abs(fb.normal.DotProduct(d)) - 1) > PARALLEL_TOL):
                self.skipped.append((i, label, "el muro encontrado no es perpendicular"))
                continue

            refs = DB.ReferenceArray()
            refs.Append(fb.reference)
            refs.Append(fa.reference)
            line = DB.Line.CreateBound(base.Subtract(d.Multiply(tb)),
                                       base.Add(d.Multiply(ta)))
            try:
                doc.Create.NewDimension(view, line, refs)
                self.created += 1
            except Exception as ex:
                self.skipped.append((i, label, str(ex)))

    def report(self):
        output.print_md("### Acotar espacios")
        output.print_md("**{}** cotas creadas desde **{}** puntos.".format(
            self.created, self.points))
        if self.skipped:
            output.print_md("**Cotas no creadas:**")
            for i, label, reason in self.skipped:
                output.print_md("- Punto {} ({}) → {}".format(i, label, reason))


def pick_and_dimension(dim):
    """Cada clic crea sus cotas al momento, en su propia transacción."""
    if view.SketchPlane is None:
        with revit.Transaction("Plano de trabajo para acotar"):
            view.SketchPlane = DB.SketchPlane.Create(doc, view.GenLevel.Id)

    while True:
        try:
            pt = uidoc.Selection.PickPoint(
                getattr(ObjectSnapTypes, "None"),   # "None" es palabra reservada en Python
                "Haz clic dentro de un espacio ({} cotas creadas). Esc para terminar".format(
                    dim.created))
        except OperationCanceledException:
            break
        with revit.Transaction("Acotar espacio interior"):
            dim.dimension_point(pt)
        uidoc.RefreshActiveView()


# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------
def main():
    if not isinstance(view, DB.ViewPlan):
        forms.alert("Abre una vista de planta antes de ejecutar el script.",
                    exitscript=True)

    rooms = selected_rooms()
    mode = None
    if not rooms:
        mode = forms.CommandSwitchWindow.show(
            [MODE_VIEW, MODE_PICK], message="¿Desde dónde acotar los espacios?")
        if not mode:
            script.exit()
        if mode == MODE_VIEW:
            rooms = rooms_in_view()
            if not rooms:
                forms.alert("No hay habitaciones colocadas en esta vista.\n"
                            "Usa la opción de marcar puntos.", exitscript=True)

    faces = collect_wall_faces()
    if not faces:
        forms.alert("No hay muros visibles en la vista.", exitscript=True)

    dim = Dimensioner(faces)
    if mode == MODE_PICK:
        pick_and_dimension(dim)
    else:
        with revit.Transaction("Acotar espacios interiores"):
            for pt in room_points(rooms):
                dim.dimension_point(pt)

    if dim.points:
        dim.report()


main()