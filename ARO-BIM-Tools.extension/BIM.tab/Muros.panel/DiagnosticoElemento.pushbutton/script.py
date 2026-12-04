# -*- coding: utf-8 -*-
"""Diagnóstico de elemento: lista todo lo que modifica la apariencia
y la geometría de un elemento respecto de su tipo.

- Selecciona 1 elemento  -> informe completo.
- Selecciona 2 elementos -> informe + tabla de DIFERENCIAS
  (ideal para comparar el original con el creado con 'Create Similar').
"""
__title__ = "Diagnóstico\nElemento"
__author__ = "pyRevit script"

from collections import OrderedDict

from pyrevit import revit, DB, forms, script
from Autodesk.Revit.UI.Selection import ObjectType
from Autodesk.Revit.Exceptions import OperationCanceledException

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()

try:
    text = unicode  # IronPython
except NameError:
    text = str      # CPython


# ----------------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------------
def eid_int(eid):
    try:
        return eid.Value          # Revit 2024+
    except AttributeError:
        return eid.IntegerValue


def is_valid(eid):
    return eid is not None and eid_int(eid) > 0


def safe_name(e):
    if e is None:
        return u"-"
    try:
        n = e.Name
    except Exception:
        try:
            n = DB.Element.Name.GetValue(e)
        except Exception:
            return u"(sin nombre)"
    # nombres como "<Solid fill>" se pierden en la salida HTML
    return (n or u"").replace(u"<", u"‹").replace(u">", u"›")


def elname(eid):
    if not is_valid(eid):
        return u"(ninguno)"
    e = doc.GetElement(eid)
    return safe_name(e) if e else text(eid_int(eid))


def fmt_val(v):
    if v is None:
        return u"-"
    if isinstance(v, DB.Color):
        try:
            if not v.IsValid:
                return u"(sin color)"
            return u"RGB({},{},{})".format(v.Red, v.Green, v.Blue)
        except Exception:
            return u"(sin color)"
    if isinstance(v, DB.ElementId):
        return elname(v)
    return text(v)


def fmt_unit(val, kind):
    """kind = 'Length' | 'Area'"""
    units = doc.GetUnits()
    try:
        return DB.UnitFormatUtils.Format(units, getattr(DB.SpecTypeId, kind), val, False)
    except Exception:
        pass
    try:
        return DB.UnitFormatUtils.Format(units, getattr(DB.UnitType, "UT_" + kind), val, False, False)
    except Exception:
        return u"{:.4f}".format(val)


def mat_name(mid):
    if not is_valid(mid):
        return u"(Por categoría)"
    return elname(mid)


def pattern_desc(fpid):
    """Nombre del patrón + geometría de sus líneas (ángulo y separación)."""
    import math
    fpe = doc.GetElement(fpid)
    if fpe is None:
        return elname(fpid)
    name = safe_name(fpe)
    try:
        fp = fpe.GetFillPattern()
        if fp.IsSolidFill:
            return name + u" (relleno sólido)"
        grids = []
        for g in fp.GetFillGrids():
            ang = round(math.degrees(g.Angle), 1) % 180
            if ang == 0:
                dirn = u"horizontales"
            elif ang == 90:
                dirn = u"verticales"
            else:
                dirn = u"a {}°".format(ang)
            grids.append(u"líneas {} cada {}".format(dirn, fmt_unit(g.Offset, "Length")))
        return u"{} [{}, {}]".format(name, fp.Target, u"; ".join(grids))
    except Exception:
        return name


def mat_desc(mid):
    if not is_valid(mid):
        return u"(Por categoría)"
    m = doc.GetElement(mid)
    if m is None:
        return text(eid_int(mid))
    bits = [safe_name(m)]
    try:
        bits.append(u"sombreado " + fmt_val(m.Color))
    except Exception:
        pass
    try:
        fp = m.SurfaceForegroundPatternId      # 2019+
    except Exception:
        try:
            fp = m.SurfacePatternId
        except Exception:
            fp = None
    if is_valid(fp):
        bits.append(u"patrón sup. " + pattern_desc(fp))
    else:
        bits.append(u"sin patrón de superficie")
    try:
        if m.UseRenderAppearanceForShading:
            bits.append(u"usa apariencia de render")
    except Exception:
        pass
    return u" · ".join(bits)


def param_val(p):
    try:
        if not p.HasValue:
            return u""
        st = p.StorageType
        if st == DB.StorageType.String:
            return p.AsString() or u""
        if st == DB.StorageType.ElementId:
            return elname(p.AsElementId())
        vs = p.AsValueString()
        if vs is not None:
            return vs
        if st == DB.StorageType.Integer:
            return text(p.AsInteger())
        return text(p.AsDouble())
    except Exception as ex:
        return u"(error: {})".format(ex)


_DEFAULT_OGS = DB.OverrideGraphicSettings()


def ogs_diff(ogs):
    """Devuelve las propiedades de OverrideGraphicSettings que NO son por defecto."""
    if ogs is None:
        return u""
    out = []
    for prop in ogs.GetType().GetProperties():
        if not prop.CanRead:
            continue
        try:
            a = fmt_val(prop.GetValue(ogs, None))
            b = fmt_val(prop.GetValue(_DEFAULT_OGS, None))
        except Exception:
            continue
        if a != b:
            out.append(u"{}={}".format(prop.Name, a))
    return u"; ".join(out)


def iter_solids(geo):
    if geo is None:
        return
    for g in geo:
        if isinstance(g, DB.Solid) and g.Faces.Size > 0:
            yield g
        elif isinstance(g, DB.GeometryInstance):
            for s in iter_solids(g.GetInstanceGeometry()):
                yield s


# ----------------------------------------------------------------------------
# Informe
# ----------------------------------------------------------------------------
class Report(object):
    def __init__(self, el):
        self.el = el
        self.sections = OrderedDict()
        self.findings = []
        self._filter_cache = {}

    def add(self, sec, key, val):
        d = self.sections.setdefault(sec, OrderedDict())
        k, n = key, 2
        while k in d:
            k = u"{} ({})".format(key, n)
            n += 1
        d[k] = fmt_val(val) if not isinstance(val, (str, text)) else val

    def find(self, msg):
        if msg not in self.findings:
            self.findings.append(msg)

    # ---- filtros de vista -------------------------------------------------
    def filter_applies(self, f):
        key = eid_int(f.Id)
        if key in self._filter_cache:
            return self._filter_cache[key]
        el = self.el
        res = False
        try:
            if isinstance(f, DB.SelectionFilterElement):
                ids = set(eid_int(i) for i in f.GetElementIds())
                res = eid_int(el.Id) in ids
            elif isinstance(f, DB.ParameterFilterElement):
                cats = set(eid_int(c) for c in f.GetCategories())
                if el.Category and eid_int(el.Category.Id) in cats:
                    ef = f.GetElementFilter()
                    res = True if ef is None else ef.PassesFilter(el)
        except Exception:
            res = False
        self._filter_cache[key] = res
        return res


def view_facts(rep, view):
    """Lista de (clave, valor, relevante) para una vista."""
    el = rep.el
    rows = []
    cat = el.Category

    tpl = doc.GetElement(view.ViewTemplateId) if is_valid(view.ViewTemplateId) else None
    rows.append((u"Plantilla de vista", safe_name(tpl) if tpl else u"(ninguna)", False))

    try:
        if el.IsHidden(view):
            rows.append((u"Oculto en vista (Hide > Elements)", u"Sí", True))
            rep.find(u"Elemento oculto individualmente en alguna vista.")
    except Exception:
        pass

    try:
        d = ogs_diff(view.GetElementOverrides(el.Id))
        if d:
            rows.append((u"Override Graphics POR ELEMENTO", d, True))
            rep.find(u"Tiene 'Override Graphics in View > By Element' (no se copia con Create Similar).")
    except Exception:
        pass

    sources = [(view, u"")]
    if tpl:
        sources.append((tpl, u" [plantilla '{}']".format(safe_name(tpl))))

    for src, lbl in sources:
        if cat is not None:
            try:
                d = ogs_diff(src.GetCategoryOverrides(cat.Id))
                if d:
                    rows.append((u"Override de categoría '{}'{}".format(cat.Name, lbl), d, True))
            except Exception:
                pass
            try:
                if src.GetCategoryHidden(cat.Id):
                    rows.append((u"Categoría oculta" + lbl, u"Sí", True))
            except Exception:
                pass
        try:
            fids = list(src.GetFilters())
        except Exception:
            fids = []
        for fid in fids:
            f = doc.GetElement(fid)
            if f is None or not rep.filter_applies(f):
                continue
            try:
                enabled = src.GetIsFilterEnabled(fid)   # 2021+
            except Exception:
                enabled = True
            try:
                visible = src.GetFilterVisibility(fid)
            except Exception:
                visible = True
            try:
                d = ogs_diff(src.GetFilterOverrides(fid))
            except Exception:
                d = u""
            rows.append((u"Filtro '{}'{}".format(safe_name(f), lbl),
                         u"activo={} · visible={} · {}".format(enabled, visible, d or u"sin overrides"),
                         True))
            if enabled and (d or not visible):
                rep.find(u"El filtro de vista '{}' afecta al elemento (probablemente por un parámetro "
                         u"de ejemplar que el elemento copiado no tiene igual).".format(safe_name(f)))

    # Fases
    try:
        pp = view.get_Parameter(DB.BuiltInParameter.VIEW_PHASE)
        pfp = view.get_Parameter(DB.BuiltInParameter.VIEW_PHASE_FILTER)
        if pp and is_valid(pp.AsElementId()) and el.HasPhases():
            status = el.GetPhaseStatus(pp.AsElementId())
            pres = u"-"
            if pfp and is_valid(pfp.AsElementId()):
                pf = doc.GetElement(pfp.AsElementId())
                pres = text(pf.GetPhaseStatusPresentation(status))
            notable = u"Overrid" in pres
            rows.append((u"Fase vista / filtro de fase",
                         u"{} / {} -> estado {} -> {}".format(elname(pp.AsElementId()),
                                                              elname(pfp.AsElementId()) if pfp else u"-",
                                                              status, pres), notable))
            if notable:
                rep.find(u"Estado de fase '{}' se muestra con 'Phase Graphic Overrides' "
                         u"(Manage > Phases > Graphic Overrides): afecta a TODAS las vistas con ese filtro.".format(status))
    except Exception:
        pass

    # Workset
    try:
        if doc.IsWorkshared:
            wv = view.GetWorksetVisibility(el.WorksetId)
            rows.append((u"Visibilidad de workset", text(wv), text(wv) == u"Hidden"))
    except Exception:
        pass

    # Partes
    try:
        rows.append((u"Visibilidad de partes", text(view.PartsVisibility), False))
    except Exception:
        pass

    try:
        if view.IsTemporaryHideIsolateActive():
            rows.append((u"Ocultar/aislar temporal activo", u"Sí", True))
    except Exception:
        pass
    try:
        rows.append((u"Estilo visual / detalle", u"{} / {}".format(view.DisplayStyle, view.DetailLevel), False))
    except Exception:
        pass
    return rows


def build_report(el, views_all):
    rep = Report(el)

    # 1. Identidad -----------------------------------------------------------
    s = u"1. Identidad"
    rep.add(s, u"Id", text(eid_int(el.Id)))
    rep.add(s, u"UniqueId", el.UniqueId)
    rep.add(s, u"Categoría", el.Category.Name if el.Category else u"-")
    etype = doc.GetElement(el.GetTypeId())
    try:
        fam = etype.FamilyName
    except Exception:
        fam = u"-"
    rep.add(s, u"Familia / Tipo", u"{} / {}".format(fam, safe_name(etype)))
    if doc.IsWorkshared:
        try:
            rep.add(s, u"Workset", doc.GetWorksetTable().GetWorkset(el.WorksetId).Name)
            info = DB.WorksharingUtils.GetWorksharingTooltipInfo(doc, el.Id)
            rep.add(s, u"Creado por", info.Creator)
            rep.add(s, u"Último cambio por", info.LastChangedBy)
        except Exception:
            pass
    try:
        rep.add(s, u"Opción de diseño", el.DesignOption.Name if el.DesignOption else u"(principal)")
    except Exception:
        pass
    rep.add(s, u"Grupo", elname(el.GroupId))
    rep.add(s, u"Fijado (pinned)", text(el.Pinned))
    try:
        rep.add(s, u"Fase creación", elname(el.CreatedPhaseId))
        rep.add(s, u"Fase demolición", elname(el.DemolishedPhaseId))
    except Exception:
        pass

    # 2. Tipo y capas --------------------------------------------------------
    s = u"2. Tipo y capas (lo que DEBERÍA verse)"
    try:
        cs = etype.GetCompoundStructure() if etype is not None else None
    except Exception:
        cs = None
    if cs is not None:
        for i, layer in enumerate(cs.GetLayers()):
            rep.add(s, u"Capa {}".format(i + 1),
                    u"{} · {} · {}".format(layer.Function, fmt_unit(layer.Width, "Length"),
                                           mat_desc(layer.MaterialId)))
        try:
            rep.add(s, u"Estructura vertical compuesta (regiones)", text(cs.IsVerticallyCompound))
        except Exception:
            pass
    else:
        rep.add(s, u"Estructura compuesta", u"no aplica")
    try:
        rep.add(s, u"Materiales del elemento (sin pintura)",
                u", ".join(mat_name(m) for m in el.GetMaterialIds(False)) or u"-")
    except Exception:
        pass

    # 3. Materiales reales por cara y pintura ---------------------------------
    s = u"3. Materiales reales por cara y PINTURA"
    try:
        opt = DB.Options()
        opt.ComputeReferences = True
        opt.DetailLevel = DB.ViewDetailLevel.Fine
        face_mats, painted = OrderedDict(), OrderedDict()
        for solid in iter_solids(el.get_Geometry(opt)):
            for face in solid.Faces:
                a = face.Area
                k = mat_desc(face.MaterialElementId)
                c = face_mats.setdefault(k, [0, 0.0])
                c[0] += 1
                c[1] += a
                try:
                    if doc.IsPainted(el.Id, face):
                        pk = mat_desc(doc.GetPaintedMaterial(el.Id, face))
                        c = painted.setdefault(pk, [0, 0.0])
                        c[0] += 1
                        c[1] += a
                except Exception:
                    pass
        for k, (n, a) in face_mats.items():
            rep.add(s, u"Material geométrico: " + k, u"{} caras, {}".format(n, fmt_unit(a, "Area")))
        if painted:
            for k, (n, a) in painted.items():
                rep.add(s, u"PINTADO con", u"{}  ->  {} caras, {}".format(k, n, fmt_unit(a, "Area")))
            rep.find(u"Caras PINTADAS con la herramienta Paint ({}). La pintura es por cara y por ejemplar: "
                     u"Create Similar NO la copia. Use Modify > Remove Paint para volver al material de capas."
                     .format(u", ".join(k.split(u" · ")[0] for k in painted)))
        else:
            rep.add(s, u"Caras pintadas", u"ninguna")
    except Exception as ex:
        rep.add(s, u"Error leyendo geometría", text(ex))

    # 4. Relaciones geométricas ----------------------------------------------
    s = u"4. Uniones, cortes, partes y dependientes"
    try:
        j = DB.JoinGeometryUtils.GetJoinedElements(doc, el)
        rep.add(s, u"Join Geometry con", u", ".join(u"{} [{}]".format(elname(i), eid_int(i)) for i in j) or u"-")
    except Exception:
        pass
    try:
        cut = DB.SolidSolidCutUtils.GetCuttingSolids(el)
        rep.add(s, u"Cortado por (Cut Geometry)", u", ".join(text(eid_int(i)) for i in cut) or u"-")
    except Exception:
        pass
    try:
        voids = DB.InstanceVoidCutUtils.GetCuttingVoidInstances(el)
        rep.add(s, u"Cortado por vacíos", u", ".join(text(eid_int(i)) for i in voids) or u"-")
    except Exception:
        pass
    try:
        has_parts = DB.PartUtils.HasAssociatedParts(doc, el.Id)
        rep.add(s, u"Dividido en PARTES", text(has_parts))
        if has_parts:
            rep.find(u"El elemento tiene PARTES. Las partes pueden tener su propio material "
                     u"('Material By Original' desactivado) y se ven según 'Parts Visibility' de cada vista.")
    except Exception:
        pass
    if isinstance(el, DB.Wall):
        rep.add(s, u"Muro invertido (Flipped)", text(el.Flipped))
        try:
            sk = el.SketchId    # 2022+
            rep.add(s, u"Perfil editado (Edit Profile)", text(is_valid(sk)))
        except Exception:
            pass
        lc = el.Location
        if isinstance(lc, DB.LocationCurve):
            for end in (0, 1):
                try:
                    joined = [u"{} [{}]".format(safe_name(e), eid_int(e.Id))
                              for e in lc.get_ElementsAtJoin(end) if eid_int(e.Id) != eid_int(el.Id)]
                    allowed = DB.WallUtils.IsWallJoinAllowedAtEnd(el, end)
                    rep.add(s, u"Extremo {} unido a".format(end),
                            u"{} (unión permitida={})".format(u", ".join(joined) or u"-", allowed))
                except Exception:
                    pass
    try:
        deps = el.GetDependentElements(None)
        bycat = OrderedDict()
        for d in deps:
            if eid_int(d) == eid_int(el.Id):
                continue
            de = doc.GetElement(d)
            cn = de.Category.Name if de is not None and de.Category else (de.GetType().Name if de else u"?")
            bycat[cn] = bycat.get(cn, 0) + 1
        rep.add(s, u"Elementos dependientes",
                u", ".join(u"{} x{}".format(k, v) for k, v in bycat.items()) or u"-")
    except Exception:
        pass

    # 5. Vista activa ---------------------------------------------------------
    av = doc.ActiveView
    s = u"5. Vista activa: {}".format(safe_name(av))
    for k, v, _ in view_facts(rep, av):
        rep.add(s, k, v)

    # 6. Todas las vistas -----------------------------------------------------
    if views_all:
        s = u"6. Otras vistas con algo que afecta al elemento"
        n_found = 0
        with forms.ProgressBar(title=u"Analizando vistas ({value} de {max_value})") as pb:
            for i, v in enumerate(views_all):
                pb.update_progress(i + 1, len(views_all))
                if eid_int(v.Id) == eid_int(av.Id):
                    continue
                notable = [(k, val) for k, val, flag in view_facts(rep, v) if flag]
                if notable:
                    n_found += 1
                    rep.add(s, u"{} [{}]".format(safe_name(v), v.ViewType),
                            u"<br>".join(u"<b>{}</b>: {}".format(k, val) for k, val in notable))
        if not n_found:
            rep.add(s, u"Resultado", u"Ninguna vista tiene overrides/filtros/ocultaciones para este elemento")

    # 7. Parámetros de ejemplar ----------------------------------------------
    s = u"7. Parámetros de ejemplar"
    params = sorted(el.Parameters, key=lambda p: p.Definition.Name)
    for p in params:
        rep.add(s, p.Definition.Name, param_val(p))

    return rep


# ----------------------------------------------------------------------------
# Salida
# ----------------------------------------------------------------------------
def print_report(rep, label):
    el = rep.el
    output.print_md(u"# {} {} - {}".format(label, output.linkify(el.Id),
                                          el.Category.Name if el.Category else u""))
    if rep.findings:
        output.print_md(u"## Hallazgos (posibles causas)")
        for f in rep.findings:
            output.print_md(u"- :warning: " + f)
    else:
        output.print_md(u"## Hallazgos\n- No se detectaron modificaciones por ejemplar/vista.")
    for sec, rows in rep.sections.items():
        output.print_table(table_data=[[k, v] for k, v in rows.items()],
                           title=sec, columns=[u"Propiedad", u"Valor"])


SKIP_DIFF = set([u"Id", u"UniqueId"])


def print_diff(a, b):
    output.print_md(u"# DIFERENCIAS entre {} y {}".format(output.linkify(a.el.Id), output.linkify(b.el.Id)))
    rows = []
    secs = list(a.sections.keys()) + [k for k in b.sections.keys() if k not in a.sections]
    for sec in secs:
        if sec.startswith(u"6."):
            continue
        da = a.sections.get(sec, OrderedDict())
        db_ = b.sections.get(sec, OrderedDict())
        keys = list(da.keys()) + [k for k in db_.keys() if k not in da]
        for k in keys:
            if k in SKIP_DIFF:
                continue
            va, vb = da.get(k, u"(no existe)"), db_.get(k, u"(no existe)")
            if va != vb:
                rows.append([sec, k, va, vb])
    if rows:
        output.print_table(table_data=rows, columns=[u"Sección", u"Propiedad", u"Elemento A", u"Elemento B"])
    else:
        output.print_md(u"No hay diferencias en las propiedades analizadas.")


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------
ids = list(uidoc.Selection.GetElementIds())
if not ids:
    try:
        refs = uidoc.Selection.PickObjects(ObjectType.Element,
                                           u"Seleccione 1 o 2 elementos y pulse Finalizar")
        ids = [r.ElementId for r in refs]
    except OperationCanceledException:
        script.exit()
if not ids:
    script.exit()
if len(ids) > 2:
    forms.alert(u"Se analizarán solo los 2 primeros elementos seleccionados.")
    ids = ids[:2]

scope = forms.CommandSwitchWindow.show(
    [u"Solo vista activa", u"Todas las vistas (más lento)"],
    message=u"¿Dónde buscar overrides, filtros y ocultaciones?")
if not scope:
    script.exit()

views_all = []
if scope.startswith(u"Todas"):
    for v in DB.FilteredElementCollector(doc).OfClass(DB.View):
        if v.IsTemplate or isinstance(v, (DB.ViewSheet, DB.ViewSchedule)):
            continue
        if v.ViewType in (DB.ViewType.ProjectBrowser, DB.ViewType.SystemBrowser,
                          DB.ViewType.Internal, DB.ViewType.Undefined, DB.ViewType.Report,
                          DB.ViewType.DrawingSheet, DB.ViewType.Schedule):
            continue
        views_all.append(v)

output.set_width(1300)
reports = [build_report(doc.GetElement(i), views_all) for i in ids]

if len(reports) == 2:
    print_diff(reports[0], reports[1])
for idx, r in enumerate(reports):
    print_report(r, u"Elemento {}".format(u"AB"[idx]) if len(reports) == 2 else u"Elemento")

output.print_md(u"---\n*Nota: Revit no guarda un historial de ediciones por elemento. Este informe "
                u"reconstruye el ESTADO actual que difiere del tipo. No detectables por API: valores de "
                u"'Phase Graphic Overrides' y la herramienta Linework.*")
