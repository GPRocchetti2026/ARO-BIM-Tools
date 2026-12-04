# -*- coding: utf-8 -*-
"""Reemplaza familias (p. ej. luminarias hosteadas en cielorraso) por otro
tipo de familia con distinto tipo de host (basada en cara, basada en nivel,
u hosteada en otro elemento), conservando ubicación, rotación y parámetros.

Las nuevas instancias se crean, se alinean a la original y recién entonces se
borra la original. Todo queda en un único paso de Deshacer (Ctrl+Z)."""


import math
from pyrevit import revit, DB, forms, script
from System.Collections.Generic import List

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()

# ---------------------------------------------------------------- constantes
RAY_OFFSET = 0.15        # pies: desde dónde se lanza el rayo (aprox. 4.5 cm)
MAX_DIST_FACE = 16.0     # pies: distancia máx. al cielorraso (rayo) ~5 m
MAX_DIST_HOST = 10.0     # pies: distancia máx. al host para familias hosteadas
TOL = 1e-6

HOST_CATS = [
    DB.BuiltInCategory.OST_Ceilings,
    DB.BuiltInCategory.OST_Floors,
    DB.BuiltInCategory.OST_Roofs,
    DB.BuiltInCategory.OST_Walls,
    DB.BuiltInCategory.OST_StructuralFraming,
]

# parámetros "de sistema" que sí vale la pena copiar
BIP_COPY = [
    DB.BuiltInParameter.ALL_MODEL_MARK,
    DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS,
    DB.BuiltInParameter.PHASE_CREATED,
    DB.BuiltInParameter.PHASE_DEMOLISHED,
    DB.BuiltInParameter.ELEM_PARTITION_PARAM,   # subproyecto / workset
]

PT = DB.FamilyPlacementType
NON_STRUCT = DB.Structure.StructuralType.NonStructural


# ------------------------------------------------------------------ helpers
def eid_int(eid):
    try:
        return eid.Value            # Revit 2024+
    except AttributeError:
        return eid.IntegerValue


def elem_name(e):
    try:
        return DB.Element.Name.GetValue(e)
    except Exception:
        return e.Name


def type_label(sym):
    cat = sym.Category.Name if sym.Category else "?"
    return u"{} | {} : {}".format(cat, sym.FamilyName, elem_name(sym))


def project_on_plane(v, normal):
    return v - normal.Multiply(v.DotProduct(normal))


class WarningSwallower(DB.IFailuresPreprocessor):
    """Descarta advertencias (no errores) para que no frenen el proceso."""
    def PreprocessFailures(self, fa):
        for f in fa.GetFailureMessages():
            if f.GetSeverity() == DB.FailureSeverity.Warning:
                fa.DeleteWarning(f)
        return DB.FailureProcessingResult.Continue


def get_level(inst, pt):
    if getattr(inst, "level", None) is not None:   # Snapshot
        return inst.level
    lid = inst.LevelId
    if lid and lid != DB.ElementId.InvalidElementId:
        lvl = doc.GetElement(lid)
        if isinstance(lvl, DB.Level):
            return lvl
    for name in ("INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM", "FAMILY_LEVEL_PARAM",
                 "INSTANCE_REFERENCE_LEVEL_PARAM", "SCHEDULE_LEVEL_PARAM"):
        bip = getattr(DB.BuiltInParameter, name, None)
        if bip is None:
            continue
        p = inst.get_Parameter(bip)
        if p and p.StorageType == DB.StorageType.ElementId:
            lvl = doc.GetElement(p.AsElementId())
            if isinstance(lvl, DB.Level):
                return lvl
    host = inst.Host
    if host is not None and host.LevelId != DB.ElementId.InvalidElementId:
        lvl = doc.GetElement(host.LevelId)
        if isinstance(lvl, DB.Level):
            return lvl
    # nivel más alto por debajo del punto
    levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level),
                    key=lambda l: l.ProjectElevation)
    below = [l for l in levels if l.ProjectElevation <= pt.Z + 0.01]
    return below[-1] if below else levels[0]


def make_temp_3d_view():
    vft = None
    for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType):
        if v.ViewFamily == DB.ViewFamily.ThreeDimensional:
            vft = v
            break
    view = DB.View3D.CreateIsometric(doc, vft.Id)
    try:
        view.ViewTemplateId = DB.ElementId.InvalidElementId
    except Exception:
        pass
    try:
        view.IsSectionBoxActive = False
    except Exception:
        pass
    doc.Regenerate()
    return view


def raycast_hits(pt, view3d, target, links, cats=None):
    """Devuelve [(distancia_al_punto, Reference)] buscando hacia arriba y abajo."""
    flt = DB.ElementMulticategoryFilter(List[DB.BuiltInCategory](cats or HOST_CATS))
    if links:
        # en vínculos el filtro se aplica a la instancia del vínculo
        flt = DB.LogicalOrFilter(flt, DB.ElementClassFilter(DB.RevitLinkInstance))
    ri = DB.ReferenceIntersector(flt, target, view3d)
    ri.FindReferencesInRevitLinks = links
    up = DB.XYZ.BasisZ
    hits = []
    for origin, direction in ((pt - up.Multiply(RAY_OFFSET), up),
                              (pt + up.Multiply(RAY_OFFSET), up.Negate())):
        for rwc in ri.Find(origin, direction):
            hits.append((abs(rwc.Proximity - RAY_OFFSET), rwc.GetReference()))
    hits.sort(key=lambda h: h[0])
    return hits


def vertical_hit(face, pt):
    """Punto de la cara justo arriba/abajo de pt (ignora la diferencia en Z)."""
    if isinstance(face, DB.PlanarFace):
        n = face.FaceNormal
        if abs(n.Z) < 1e-3:
            return None
        t = (face.Origin - pt).DotProduct(n) / n.Z
        res = face.Project(pt + DB.XYZ(0, 0, t))
        if res is not None and res.Distance < 0.01:
            return res.XYZPoint
        return None
    res = face.Project(pt)
    if res is None:
        return None
    p = res.XYZPoint
    if abs(p.X - pt.X) < 0.01 and abs(p.Y - pt.Y) < 0.01:
        return p
    return None


def host_desc(orig):
    h = orig.Host
    if h is None:
        return u"sin host: el cielorraso original ya no existe"
    if isinstance(h, DB.RevitLinkInstance):
        return u"host en un vínculo"
    cat = h.Category.Name if h.Category else type(h).__name__
    return u"host: {} {}".format(cat, eid_int(h.Id))


def visual_ref_point(orig):
    """Punto donde SE VE el artefacto: centro en planta y cara superior de su
    geometría (≈ cara inferior del cielorraso). No usa el host registrado,
    que puede ser otro cielorraso (p. ej. el del piso de arriba)."""
    bb = orig.get_BoundingBox(None)
    if bb is None:
        return orig.Location.Point
    return DB.XYZ((bb.Min.X + bb.Max.X) / 2, (bb.Min.Y + bb.Max.Y) / 2,
                  bb.Max.Z)


MAX_DZ = 2.0   # pies (~60 cm): diferencia máx. entre artefacto y cielorraso
LAST_DBG = u""  # diagnóstico de la última búsqueda de cara (para el reporte)


def hit_info(ref):
    """(elemento, es_vinculo) de una Reference devuelta por un rayo."""
    e = doc.GetElement(ref.ElementId)
    if isinstance(e, DB.RevitLinkInstance):
        ldoc = e.GetLinkDocument()
        le = ldoc.GetElement(ref.LinkedElementId) if ldoc else None
        return le, True
    return e, False


FACE_HOST_CATS = [DB.BuiltInCategory.OST_Ceilings,
                  DB.BuiltInCategory.OST_Floors,
                  DB.BuiltInCategory.OST_Roofs]
FACE_HOST_IDS = set(int(c) for c in FACE_HOST_CATS)


def is_face_host(e):
    return (e is not None and e.Category is not None and
            eid_int(e.Category.Id) in FACE_HOST_IDS)


RAY_BELOW = 3.0   # pies (~90 cm): el rayo arranca esto por debajo del artefacto


def fixture_z_range(orig):
    """(z_min, z_max) de la geometría del artefacto original."""
    bb = orig.get_BoundingBox(None)
    if bb is None:
        z = orig.Location.Point.Z
        return z, z
    return bb.Min.Z, bb.Max.Z


def ray_up(orig, view3d, flt, links):
    """Rayo vertical hacia arriba que arranca bastante por debajo del
    artefacto, para cruzar el cielorraso aunque el artefacto esté por
    encima de él (metido en el entretecho)."""
    bb = orig.get_BoundingBox(None)
    if bb is None:
        p = orig.Location.Point
        origin = DB.XYZ(p.X, p.Y, p.Z - RAY_BELOW)
    else:
        origin = DB.XYZ((bb.Min.X + bb.Max.X) / 2, (bb.Min.Y + bb.Max.Y) / 2,
                        bb.Min.Z - RAY_BELOW)
    ri = DB.ReferenceIntersector(flt, DB.FindReferenceTarget.Face, view3d)
    ri.FindReferencesInRevitLinks = links
    hits = list(ri.Find(origin, DB.XYZ.BasisZ))
    hits.sort(key=lambda r: r.Proximity)
    return hits


def diagnose_above(orig, view3d, top_z):
    """Qué hay arriba del artefacto (cualquier categoría), para el reporte."""
    try:
        hits = ray_up(orig, view3d, DB.ElementIsElementTypeFilter(True), True)
    except Exception:
        return u"no se pudo analizar"
    out, seen = [], set()
    for rwc in hits:
        e, linked = hit_info(rwc.GetReference())
        if e is None or e.Id == orig.Id:
            continue
        key = (eid_int(e.Id), linked)
        if key in seen:
            continue
        seen.add(key)
        cat = e.Category.Name if e.Category else u"?"
        dz = (rwc.GetReference().GlobalPoint.Z - top_z) * 30.48
        out.append(u"{}{} {} a {:+.0f} cm".format(
            u"[vínculo] " if linked else u"", cat, eid_int(e.Id), dz))
        if len(out) >= 4:
            break
    return (u"; ".join(out) + u" (respecto de la parte superior del artefacto)"
            if out else u"nada visible en la vista 3D")


def face_normal(face):
    if isinstance(face, DB.PlanarFace):
        return face.FaceNormal
    try:
        bb = face.GetBoundingBox()
        uv = DB.UV((bb.Min.U + bb.Max.U) / 2, (bb.Min.V + bb.Max.V) / 2)
        return face.ComputeNormal(uv)
    except Exception:
        return None


def downward_faces(e):
    """Caras del elemento cuya normal apunta hacia abajo (las que miran al
    local). Se obtienen de la geometría para no depender de
    HostObjectUtils.GetBottomFaces, que en cielorrasos puede devolver la
    cara superior."""
    opts = DB.Options()
    opts.ComputeReferences = True
    opts.IncludeNonVisibleObjects = False
    geom = e.get_Geometry(opts)
    if geom is None:
        return []
    out = []
    for g in geom:
        if not isinstance(g, DB.Solid) or g.Faces.Size == 0:
            continue
        for f in g.Faces:
            if f.Reference is None:
                continue
            n = face_normal(f)
            if n is not None and n.Z < -0.9:
                out.append(f)
    return out


HOLE_TOL = 0.66   # pies (~20 cm)


def nearest_on_face(face, pt, max_dist):
    """Punto de la cara más cercano a la vertical de pt (solo caras planas),
    si está a menos de max_dist en planta."""
    if not isinstance(face, DB.PlanarFace):
        return None
    n = face.FaceNormal
    if abs(n.Z) < 1e-3:
        return None
    t = (face.Origin - pt).DotProduct(n) / n.Z
    q = pt + DB.XYZ(0, 0, t)
    best = None
    # punto más cercano sobre las aristas de la cara
    for loop in face.EdgeLoops:
        for edge in loop:
            try:
                c = edge.AsCurve()
                r = c.Project(q)
            except Exception:
                continue
            if r is None:
                continue
            if best is None or r.Distance < best[1]:
                best = (r.XYZPoint, r.Distance)
    if best is None or best[1] > max_dist:
        return None
    # correrse 3 cm hacia adentro de la cara (no apoyar justo en la arista)
    edge_pt = best[0]
    v = edge_pt - q
    if v.GetLength() > TOL:
        inside = edge_pt + v.Normalize().Multiply(0.1)
        r = face.Project(inside)
        if r is not None and r.Distance < 0.01:
            return r.XYZPoint
    return edge_pt


def miss_detail(face, pt):
    """Por qué la vertical de pt no cruza la cara (para el diagnóstico)."""
    try:
        if isinstance(face, DB.PlanarFace):
            n = face.FaceNormal
            t = (face.Origin - pt).DotProduct(n) / n.Z
            q = pt + DB.XYZ(0, 0, t)
            res = face.Project(q)
            if res is None:
                return u"proyección nula, plano a {:+.0f} cm".format(
                    (q.Z - pt.Z) * 30.48)
            return u"cara a {:.0f} cm en planta".format(res.Distance * 30.48)
        return u"cara no plana"
    except Exception as ex:
        return u"error {}".format(ex)


def find_face(orig, view3d):
    """Cara inferior del cielorraso (o, si no hay, de la losa/techo) que está
    a la altura del artefacto original, del modelo o de un vínculo. Ignora el
    host registrado en Revit, que puede ser el cielorraso de otro piso."""
    z_min, z_max = fixture_z_range(orig)
    c = geom_center(orig) or orig.Location.Point
    xy = DB.XYZ(c.X, c.Y, (z_min + z_max) / 2)

    def z_dist(z):
        """distancia en altura entre la cara y el artefacto (0 si lo cruza)"""
        if z < z_min:
            return z_min - z
        if z > z_max:
            return z - z_max
        return 0.0

    def prio(e):
        # prioridad: cielorraso antes que losa/techo
        return 0 if eid_int(e.Category.Id) == int(
            DB.BuiltInCategory.OST_Ceilings) else 1

    candidates = []
    dbg = []
    cm = lambda ft: ft * 30.48
    dbg.append(u"artefacto entre {:+.0f} y {:+.0f} cm s/nivel".format(
        cm(z_min - get_level(orig, xy).ProjectElevation),
        cm(z_max - get_level(orig, xy).ProjectElevation)))

    # 1) elementos del modelo, por geometría (no depende de ninguna vista)
    tol = 0.05
    outline = DB.Outline(DB.XYZ(xy.X - tol, xy.Y - tol, z_min - MAX_DZ),
                         DB.XYZ(xy.X + tol, xy.Y + tol, z_max + MAX_DZ))
    near = list(DB.FilteredElementCollector(doc)
                .WherePasses(DB.ElementMulticategoryFilter(
                    List[DB.BuiltInCategory](FACE_HOST_CATS)))
                .WhereElementIsNotElementType()
                .WherePasses(DB.BoundingBoxIntersectsFilter(outline)))
    for e in near:
        tag = u"{} {}".format(e.Category.Name if e.Category else u"?",
                              eid_int(e.Id))
        if not isinstance(e, DB.HostObject):
            dbg.append(tag + u": no es HostObject")
            continue
        try:
            faces = downward_faces(e)
        except Exception as ex:
            dbg.append(tag + u": error geometría ({})".format(ex))
            continue
        if not faces:
            dbg.append(tag + u": sin caras hacia abajo")
            continue
        res = []
        for face in faces:
            p = vertical_hit(face, xy)
            note = u""
            if p is None:
                # la vertical cae en un agujero o justo fuera del borde:
                # si el borde está a menos de 20 cm, se usa igual esa cara
                # (después la luminaria se mueve al punto exacto)
                p = nearest_on_face(face, xy, HOLE_TOL)
                note = u" (borde de agujero)"
            if p is None and prio(e) == 0:
                # cielorraso en la vertical, a la altura correcta, pero su
                # cara no cubre el punto: se apoya en su plano y después se
                # mueve en planta (sigue hosteada en el cielorraso)
                p = nearest_on_face(face, xy, 1e9)
                note = u" (fuera del contorno de la cara: {})".format(
                    miss_detail(face, xy))
            if p is None:
                res.append(u"no cruza ({})".format(miss_detail(face, xy)))
                continue
            d = z_dist(p.Z)
            res.append(u"a {:+.0f} cm{}{}".format(
                cm(p.Z - z_max), u"" if d <= MAX_DZ else u" (lejos)", note))
            if d <= MAX_DZ:
                candidates.append((prio(e), d, face.Reference, p))
        dbg.append(u"{}: {} cara(s)↓ {}".format(tag, len(faces),
                                                 u", ".join(res)))
    global LAST_DBG
    # otras luminarias en el mismo punto (copias de corridas anteriores)
    dup_out = DB.Outline(DB.XYZ(xy.X - 0.33, xy.Y - 0.33, z_min - MAX_DZ),
                         DB.XYZ(xy.X + 0.33, xy.Y + 0.33, z_max + MAX_DZ))
    dups = []
    for x in (DB.FilteredElementCollector(doc)
              .OfCategory(DB.BuiltInCategory.OST_LightingFixtures)
              .WhereElementIsNotElementType()
              .WherePasses(DB.BoundingBoxIntersectsFilter(dup_out))):
        if x.Id == orig.Id:
            continue
        xc = geom_center(x)
        # el centro real tiene que coincidir (5 cm): las cajas de algunas
        # familias son enormes y se superponen con las vecinas
        if xc is not None and DB.XYZ(xc.X - xy.X, xc.Y - xy.Y, 0) \
                .GetLength() <= 0.16:
            dups.append(x)
    if dups:
        dbg.append(u"⚠ OTRAS LUMINARIAS EN EL MISMO PUNTO: {}".format(
            u", ".join(u"{} ({})".format(eid_int(x.Id),
                                         elem_name(x.Symbol) if
                                         isinstance(x, DB.FamilyInstance)
                                         else u"?") for x in dups)))
    # cielorrasos que contienen el punto en planta pero quedaron fuera del
    # rango de altura (o del filtro): para entender por qué no se usan
    listed = set(eid_int(e.Id) for e in near)
    for e in (DB.FilteredElementCollector(doc)
              .OfCategory(DB.BuiltInCategory.OST_Ceilings)
              .WhereElementIsNotElementType()):
        if eid_int(e.Id) in listed:
            continue
        bb = e.get_BoundingBox(None)
        if bb is None:
            continue
        if bb.Min.X <= xy.X <= bb.Max.X and bb.Min.Y <= xy.Y <= bb.Max.Y:
            dbg.append(u"(fuera de rango) Ceilings {}: entre {:+.0f} y {:+.0f} "
                       u"cm respecto de la parte superior del artefacto".format(
                           eid_int(e.Id), cm(bb.Min.Z - z_max),
                           cm(bb.Max.Z - z_max)))
    # ojo: no usar "|" (rompe las tablas markdown del reporte)
    LAST_DBG = u" ;; ".join(dbg)

    # 2) cielorrasos/losas en vínculos (rayo en la vista 3D temporal)
    if view3d is not None:
        cats = DB.ElementMulticategoryFilter(
            List[DB.BuiltInCategory](FACE_HOST_CATS))
        flt = DB.LogicalOrFilter(cats,
                                 DB.ElementClassFilter(DB.RevitLinkInstance))
        seen = set()
        try:
            hits = ray_up(orig, view3d, flt, True)
        except Exception:
            hits = []
        for rwc in hits:
            ref = rwc.GetReference()
            e, linked = hit_info(ref)
            if not linked or not is_face_host(e):
                continue
            if eid_int(e.Id) in seen:
                continue      # solo la primera cara (la inferior) de cada uno
            seen.add(eid_int(e.Id))
            p = ref.GlobalPoint
            d = z_dist(p.Z)
            if d <= MAX_DZ:
                candidates.append((prio(e), d, ref, p))

    if candidates:
        candidates.sort(key=lambda c: (c[0], c[1]))
        return candidates[0][2], candidates[0][3]
    raise Exception(u"No hay cielorraso ni losa a la altura del artefacto "
                    u"(±60 cm). Candidatos: {}".format(LAST_DBG))


def place_hosted(orig, pt, target, level, view3d):
    """Familia hosteada (no basada en cara): prueba hosts cercanos."""
    tried = set()
    last_err = None
    for dist, ref in raycast_hits(pt, view3d, DB.FindReferenceTarget.Element, False):
        if dist > MAX_DIST_HOST:
            break
        host = doc.GetElement(ref.ElementId)
        if host is None or eid_int(host.Id) in tried:
            continue
        tried.add(eid_int(host.Id))
        try:
            return doc.Create.NewFamilyInstance(ref.GlobalPoint, target, host,
                                                level, NON_STRUCT)
        except Exception as ex:
            last_err = ex
    raise Exception(u"No se encontró un host válido cerca ({})".format(last_err))


def geom_center(e):
    """Centro de la geometría 3D del elemento (independiente de su origen)."""
    bb = e.get_BoundingBox(None)
    if bb is None:
        return None
    return (bb.Min + bb.Max).Multiply(0.5)


def align(new, pt, hand, keep_on_plane, center=None):
    """Rota y mueve la nueva instancia para que coincida con la original.
    Si se conoce el centro geométrico de la original, se alinean los centros;
    si no, los puntos de inserción."""
    doc.Regenerate()
    axis = new.GetTransform().BasisZ
    a = project_on_plane(hand, axis)
    b = project_on_plane(new.HandOrientation, axis)
    if a.GetLength() > TOL and b.GetLength() > TOL:
        ang = b.Normalize().AngleOnPlaneTo(a.Normalize(), axis)
        if TOL < ang < 2 * math.pi - TOL:
            p = new.Location.Point
            line = DB.Line.CreateBound(p, p + axis)
            DB.ElementTransformUtils.RotateElement(doc, new.Id, line, ang)
            doc.Regenerate()
    new_center = geom_center(new) if center is not None else None
    if center is not None and new_center is not None:
        delta = center - new_center
        if keep_on_plane:
            if abs(axis.Z) > 0.999:
                # cara horizontal: mover solo en planta, nunca en altura
                delta = DB.XYZ(delta.X, delta.Y, 0)
            else:
                delta = project_on_plane(delta, axis)
        else:
            delta = DB.XYZ(delta.X, delta.Y, (pt - new.Location.Point).Z)
    else:
        delta = pt - new.Location.Point
        if keep_on_plane:
            delta = project_on_plane(delta, axis)
    if delta.GetLength() > TOL:
        DB.ElementTransformUtils.MoveElement(doc, new.Id, delta)
        doc.Regenerate()


def copy_parameters(src, dst):
    for p in src.Parameters:
        try:
            if not p.HasValue:
                continue
            d = p.Definition
            bip = getattr(d, "BuiltInParameter", DB.BuiltInParameter.INVALID)
            if bip != DB.BuiltInParameter.INVALID:
                if bip not in BIP_COPY:
                    continue
                tp = dst.get_Parameter(bip)
            elif p.IsShared:
                tp = dst.get_Parameter(p.GUID)
            else:
                tp = dst.LookupParameter(d.Name)
            if tp is None or tp.IsReadOnly or tp.StorageType != p.StorageType:
                continue
            st = p.StorageType
            if st == DB.StorageType.Double:
                tp.Set(p.AsDouble())
            elif st == DB.StorageType.Integer:
                tp.Set(p.AsInteger())
            elif st == DB.StorageType.String:
                tp.Set(p.AsString() or "")
            elif st == DB.StorageType.ElementId:
                tp.Set(p.AsElementId())
        except Exception:
            pass


class _Loc(object):
    def __init__(self, p):
        self.Point = p


class Snapshot(object):
    """Copia de los datos de la luminaria original, para poder borrarla
    ANTES de colocar la nueva (si la original le corta un agujero al
    cielorraso, mientras exista no hay cara justo en su centro)."""
    def __init__(self, e):
        self.Id = e.Id
        self.Location = _Loc(e.Location.Point)
        self.HandOrientation = e.HandOrientation
        self.level = None
        self.level = get_level(e, e.Location.Point)
        self.host_txt = host_desc(e)
        bb = e.get_BoundingBox(None)
        if bb is not None:
            self._bb = DB.BoundingBoxXYZ()
            self._bb.Min = bb.Min
            self._bb.Max = bb.Max
        else:
            self._bb = None
        self.params = []
        for p in e.Parameters:
            try:
                if not p.HasValue:
                    continue
                d = p.Definition
                bip = getattr(d, "BuiltInParameter",
                              DB.BuiltInParameter.INVALID)
                if bip != DB.BuiltInParameter.INVALID and bip not in BIP_COPY:
                    continue
                st = p.StorageType
                if st == DB.StorageType.Double:
                    v = p.AsDouble()
                elif st == DB.StorageType.Integer:
                    v = p.AsInteger()
                elif st == DB.StorageType.String:
                    v = p.AsString() or ""
                elif st == DB.StorageType.ElementId:
                    v = p.AsElementId()
                else:
                    continue
                guid = p.GUID if (bip == DB.BuiltInParameter.INVALID
                                  and p.IsShared) else None
                self.params.append((bip, guid, d.Name, st, v))
            except Exception:
                pass

    def get_BoundingBox(self, view):
        return self._bb


def apply_parameters(snap, dst):
    for bip, guid, name, st, v in snap.params:
        try:
            if bip != DB.BuiltInParameter.INVALID:
                tp = dst.get_Parameter(bip)
            elif guid is not None:
                tp = dst.get_Parameter(guid)
            else:
                tp = dst.LookupParameter(name)
            if tp is None or tp.IsReadOnly or tp.StorageType != st:
                continue
            tp.Set(v)
        except Exception:
            pass


def replace_one(orig, target, ptype, view3d, copy_params):
    pt = orig.Location.Point
    hand = orig.HandOrientation
    level = get_level(orig, pt)
    center = geom_center(orig)

    hit = None
    if ptype == PT.OneLevelBased:
        new = doc.Create.NewFamilyInstance(pt, target, level, NON_STRUCT)
        keep_on_plane = False
    elif ptype == PT.WorkPlaneBased:
        ref, hit = find_face(orig, view3d)
        if ref is None:
            raise Exception(u"No se encontró cielorraso/losa ({})".format(
                getattr(orig, "host_txt", u"")))
        refdir = project_on_plane(hand, DB.XYZ.BasisZ)
        if refdir.GetLength() < TOL:
            refdir = DB.XYZ.BasisX
        new = doc.Create.NewFamilyInstance(ref, hit, refdir.Normalize(), target)
        keep_on_plane = True
    elif ptype == PT.OneLevelBasedHosted:
        new = place_hosted(orig, pt, target, level, view3d)
        keep_on_plane = True
    else:
        raise Exception(u"Tipo de colocación no soportado: {}".format(ptype))

    align(new, pt, hand, keep_on_plane, center)
    if copy_params:
        if isinstance(orig, Snapshot):
            apply_parameters(orig, new)
        else:
            copy_parameters(orig, new)
    return new


# --------------------------------------------------------------------- UI
all_inst = [i for i in DB.FilteredElementCollector(doc)
            .OfClass(DB.FamilyInstance).WhereElementIsNotElementType()
            if i.Category is not None and i.SuperComponent is None
            and isinstance(i.Location, DB.LocationPoint)]

# alcance: selección actual o todo el proyecto
sel_ids = set(eid_int(x) for x in uidoc.Selection.GetElementIds())
sel_inst = [i for i in all_inst if eid_int(i.Id) in sel_ids]
scope_inst = all_inst
if sel_inst:
    choice = forms.CommandSwitchWindow.show(
        [u"Solo la selección actual ({})".format(len(sel_inst)),
         u"Todo el proyecto"],
        message=u"¿Qué elementos querés reemplazar?")
    if not choice:
        script.exit()
    if choice.startswith(u"Solo"):
        scope_inst = sel_inst

by_type = {}
for i in scope_inst:
    by_type.setdefault(eid_int(i.Symbol.Id), []).append(i)

src_labels = {}
for tid, insts in by_type.items():
    sym = insts[0].Symbol
    src_labels[u"{}   ({} u.)".format(type_label(sym), len(insts))] = tid

picked = forms.SelectFromList.show(
    sorted(src_labels.keys()), title=u"1/2 - Tipos a REEMPLAZAR (origen)",
    multiselect=True, button_name=u"Siguiente")
if not picked:
    script.exit()
src_tids = [src_labels[l] for l in picked]
src_cats = set(eid_int(by_type[t][0].Symbol.Category.Id) for t in src_tids)

symbols = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)
           if s.Category is not None and eid_int(s.Id) not in src_tids]
same_cat = [s for s in symbols if eid_int(s.Category.Id) in src_cats]
tgt_labels = dict((type_label(s), s) for s in (same_cat or symbols))

tgt_pick = forms.SelectFromList.show(
    sorted(tgt_labels.keys()), title=u"2/2 - Tipo NUEVO (destino)",
    multiselect=False, button_name=u"Siguiente")
if not tgt_pick:
    script.exit()
target = tgt_labels[tgt_pick]
ptype = target.Family.FamilyPlacementType

if ptype not in (PT.OneLevelBased, PT.WorkPlaneBased, PT.OneLevelBasedHosted):
    forms.alert(u"La familia destino es de tipo '{}', que este script no "
                u"soporta.".format(ptype), exitscript=True)

to_process = []
skipped_group = []
for t in src_tids:
    for i in by_type[t]:
        if i.GroupId != DB.ElementId.InvalidElementId:
            skipped_group.append(i.Id)
        else:
            to_process.append(i)

ptype_txt = {PT.OneLevelBased: u"basada en nivel (sin host)",
             PT.WorkPlaneBased: u"basada en cara / plano de trabajo",
             PT.OneLevelBasedHosted: u"hosteada en otro elemento"}[ptype]

res = forms.CommandSwitchWindow.show(
    [u"Reemplazar", u"Cancelar"],
    switches={u"Copiar parámetros de instancia": True,
              u"Eliminar las originales": True},
    message=u"Se reemplazarán {} instancias por:\n{}\n(Familia {})".format(
        len(to_process), tgt_pick, ptype_txt))
if not res or res[0] != u"Reemplazar":
    script.exit()
copy_params = res[1][u"Copiar parámetros de instancia"]
delete_orig = res[1][u"Eliminar las originales"]

# ---------------------------------------------------------------- proceso
ok, failed = [], []
tg = DB.TransactionGroup(doc, u"Reemplazar luminarias")
tg.Start()
t = DB.Transaction(doc, u"Reemplazar luminarias")
t.Start()
fho = t.GetFailureHandlingOptions()
fho.SetFailuresPreprocessor(WarningSwallower())
t.SetFailureHandlingOptions(fho)
try:
    if not target.IsActive:
        target.Activate()
        doc.Regenerate()

    view3d = None
    if ptype in (PT.WorkPlaneBased, PT.OneLevelBasedHosted):
        view3d = make_temp_3d_view()

    n = len(to_process)
    with forms.ProgressBar(title=u"Reemplazando {value} de {max_value}",
                           cancellable=True) as pb:
        for idx, orig in enumerate(to_process):
            if pb.cancelled:
                break
            oid = orig.Id
            st = DB.SubTransaction(doc)
            st.Start()
            try:
                snap = Snapshot(orig)
                lvl = snap.level
                c0 = geom_center(snap)
                z0 = visual_ref_point(snap).Z
                if delete_orig:
                    # borrar primero: si la original le corta un agujero al
                    # cielorraso, al borrarla el cielorraso queda entero
                    doc.Delete(oid)
                    doc.Regenerate()
                new = replace_one(snap, target, ptype, view3d, copy_params)
                doc.Regenerate()
                h = new.Location.Point.Z - lvl.ProjectElevation
                c1 = geom_center(new)
                if c0 is not None and c1 is not None:
                    dev = DB.XYZ(c1.X - c0.X, c1.Y - c0.Y, 0).GetLength()
                else:
                    dev = None
                # altura del apoyo de la nueva vs. cara superior de la original
                dz = new.Location.Point.Z - z0
                nh = new.Host
                if nh is None:
                    hkind, htxt = 2, u"⚠ SIN HOST"
                elif isinstance(nh, DB.RevitLinkInstance):
                    hkind, htxt = 1, u"Vínculo: {}".format(elem_name(nh))
                elif isinstance(nh, DB.Ceiling):
                    hkind, htxt = 0, u"Cielorraso {}".format(eid_int(nh.Id))
                elif is_face_host(nh):
                    hkind, htxt = 0, u"{} {}".format(nh.Category.Name,
                                                     eid_int(nh.Id))
                else:
                    cat = nh.Category.Name if nh.Category else u"?"
                    hkind, htxt = 2, u"⚠ {} {}".format(cat, eid_int(nh.Id))
                st.Commit()
                ok.append((new.Id, h, elem_name(lvl), hkind, htxt, dev, dz,
                           LAST_DBG))
            except Exception as ex:
                st.RollBack()
                failed.append((oid, u"{}".format(ex)))
            pb.update_progress(idx + 1, n)

    if view3d is not None:
        doc.Delete(view3d.Id)
    t.Commit()
    tg.Assimilate()
except Exception as ex:
    if t.HasStarted() and not t.HasEnded():
        t.RollBack()
    tg.RollBack()
    forms.alert(u"Error general, no se modificó nada:\n{}".format(ex),
                exitscript=True)

# ---------------------------------------------------------------- reporte
output.print_md(u"## Reemplazo de luminarias")
output.print_md(u"**Destino:** {}  \n**Reemplazadas:** {}  \n**Fallidas:** {}"
                u"  \n**Omitidas (dentro de grupos):** {}".format(
                    tgt_pick, len(ok), len(failed), len(skipped_group)))
if ok:
    hs = [x[1] * 0.3048 for x in ok]
    n_ceil = len([x for x in ok if x[3] == 0])
    n_link = len([x for x in ok if x[3] == 1])
    n_bad = len([x for x in ok if x[3] == 2])
    output.print_md(u"### Control de las nuevas")
    output.print_md(
        u"**Host:** {} en cielorraso/losa del modelo · {} en un vínculo · "
        u"**{} sin host o en otro elemento**  \n"
        u"**Altura sobre su nivel:** mínima {:.2f} m, máxima {:.2f} m "
        u"(debería ser la altura del cielorraso; si ves valores cercanos a "
        u"0 m, avisá y hacé Ctrl+Z).".format(n_ceil, n_link, n_bad,
                                             min(hs), max(hs)))
    devs = [x[5] for x in ok if x[5] is not None]
    n_off = len([d for d in devs if d * 30.48 > 1.0])
    if devs:
        output.print_md(u"**Posición:** desvío máximo entre centros {:.1f} cm · "
                        u"**{} corridas más de 1 cm**".format(
                            max(devs) * 30.48, n_off))

    def dev_txt(d):
        if d is None:
            return u"?"
        cm = d * 30.48
        return (u"⚠ " if cm > 1.0 else u"") + u"{:.1f} cm".format(cm)

    dzs = [abs(x[6]) * 30.48 for x in ok]
    n_dz = len([d for d in dzs if d > 30])
    output.print_md(u"**Altura vs. original:** diferencia máxima {:.0f} cm · "
                    u"**{} con más de 30 cm** (pueden haber quedado en otro "
                    u"cielorraso)".format(max(dzs), n_dz))

    def dz_txt(dz):
        cm = dz * 30.48
        return (u"⚠ " if abs(cm) > 30 else u"") + u"{:+.0f} cm".format(cm)

    # primero las que tienen problemas, después por altura
    rows = sorted(ok, key=lambda x: (-x[3], -abs(x[6]), -(x[5] or 0), x[1]))
    def cand_txt(r):
        # detalle solo si algo no está claro; si no, "OK"
        problem = (r[3] != 0 or abs(r[6] * 30.48) > 30
                   or (r[5] is not None and r[5] * 30.48 > 1.0)
                   or not r[4].startswith(u"Cielorraso")
                   or u"OTRAS LUMINARIAS" in r[7])
        return r[7] if problem else u"OK"

    output.print_table([[output.linkify(r[0]), r[2],
                         u"{:.2f} m".format(r[1] * 0.3048), r[4], dev_txt(r[5]),
                         dz_txt(r[6]), cand_txt(r)]
                        for r in rows],
                       columns=[u"Nueva", u"Nivel", u"Altura", u"Host",
                                u"Desvío", u"Δ altura", u"Candidatos"])
if failed:
    output.print_md(u"### Fallidas (las originales quedaron intactas)")
    output.print_table([[output.linkify(i), msg] for i, msg in failed],
                       columns=[u"Elemento", u"Motivo"])
if skipped_group:
    output.print_md(u"### Omitidas por estar en un grupo")
    output.print_md(u" ".join(output.linkify(i) for i in skipped_group))
output.print_md(u"> Nota: las luminarias nuevas **no** heredan los circuitos "
                u"eléctricos de las originales. Todo el proceso se deshace "
                u"con un solo Ctrl+Z.")
