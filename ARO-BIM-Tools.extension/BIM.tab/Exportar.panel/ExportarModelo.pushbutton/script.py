# -*- coding: utf-8 -*-
__title__ = "Exportar\nmodelo"
__doc__ = ("Exporta a JSON los datos geometricos clave del modelo con fases existente/nueva (niveles, locales, muros, "
           "pisos, puertas, ventanas, aparatos sanitarios, electricos, climatizacion, escaleras, "
           "columnas y shafts) para planificar instalaciones MEP fuera de Revit. Unidades: metros.")
__author__ = "Arquitectura Real Online"

import json
import os
from pyrevit import revit, DB, forms

doc = revit.doc
FT = 0.3048          # pies -> metros
FT2 = 0.09290304     # pies2 -> m2
BIP = DB.BuiltInParameter
BIC = DB.BuiltInCategory


# ---------- helpers ----------
def idv(eid):
    try:
        v = eid.Value             # Revit 2024+ (Int64 de .NET)
    except AttributeError:
        v = eid.IntegerValue      # versiones anteriores
    return int(v)                 # json no acepta el Int64 de .NET


import sys
IRON = (sys.platform == "cli")   # IronPython 2.7 (motor por defecto de pyRevit)

try:
    _strtypes = (str, unicode)   # IronPython 2.7
except NameError:
    _strtypes = (str,)           # CPython 3


def _utf8_bytes(cp):
    if cp < 0x80:
        return [cp]
    if cp < 0x800:
        return [0xC0 | (cp >> 6), 0x80 | (cp & 0x3F)]
    if cp < 0x10000:
        return [0xE0 | (cp >> 12), 0x80 | ((cp >> 6) & 0x3F), 0x80 | (cp & 0x3F)]
    return [0xF0 | (cp >> 18), 0x80 | ((cp >> 12) & 0x3F),
            0x80 | ((cp >> 6) & 0x3F), 0x80 | (cp & 0x3F)]


def _to_utf8_str(s):
    """IronPython 2.7: el json de la libreria estandar espera str en UTF-8
    (un byte por caracter) y lo decodifica. Los textos de Revit con acentos
    llegan como caracteres sueltos (ej. n con tilde = 0xF1) y esa decodificacion
    falla, asi que se los codifica a mano a UTF-8."""
    out = []
    for c in s:
        for b in _utf8_bytes(ord(c)):
            out.append(chr(b))
    return "".join(out)


def clean(o):
    """Prepara textos con acentos/enie para que json los acepte."""
    if isinstance(o, dict):
        return dict((clean(k), clean(v)) for k, v in o.items())
    if isinstance(o, (list, tuple)):
        return [clean(x) for x in o]
    if IRON and isinstance(o, _strtypes) and any(ord(c) > 127 for c in o):
        return _to_utf8_str(o)
    return o


def _json_default(o):
    """Red de seguridad: tipos .NET que json no sabe serializar."""
    try:
        return int(o)
    except Exception:
        return str(o)


def r(v, n=3):
    return round(v * FT, n)


def pt(p):
    if p is None:
        return None
    return [r(p.X), r(p.Y), r(p.Z)]


def bip_val(el, name, as_len=True):
    """Lee un BuiltInParameter por nombre (si existe en esta version de Revit)."""
    bip = getattr(BIP, name, None)
    if bip is None:
        return None
    p = el.get_Parameter(bip)
    if p is None or not p.HasValue:
        return None
    if p.StorageType == DB.StorageType.Double:
        return r(p.AsDouble()) if as_len else p.AsDouble()
    if p.StorageType == DB.StorageType.String:
        return p.AsString()
    if p.StorageType == DB.StorageType.Integer:
        return p.AsInteger()
    return None


def first_val(el, names):
    for n in names:
        v = bip_val(el, n)
        if v is not None:
            return v
    return None


def level_of(el):
    lid = el.LevelId
    if lid is None or lid == DB.ElementId.InvalidElementId:
        for n in ("FAMILY_LEVEL_PARAM", "INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM"):
            bip = getattr(BIP, n, None)
            p = el.get_Parameter(bip) if bip else None
            if p is not None and p.HasValue:
                lid = p.AsElementId()
                break
    lvl = doc.GetElement(lid) if lid and lid != DB.ElementId.InvalidElementId else None
    return lvl


def level_name(el):
    lvl = level_of(el)
    return lvl.Name if lvl else None


def type_info(el):
    t = doc.GetElement(el.GetTypeId())
    if t is None:
        return None, None
    fam = None
    try:
        fam = t.FamilyName
    except Exception:
        pass
    return fam, t.get_Parameter(BIP.SYMBOL_NAME_PARAM).AsString() if t.get_Parameter(BIP.SYMBOL_NAME_PARAM) else t.Name


def phase_info(el):
    """Fase de creacion y de demolicion (existente / nueva construccion)."""
    out = {"fase_creada": None, "fase_demolida": None}
    try:
        cid = el.CreatedPhaseId
        if cid is not None and cid != DB.ElementId.InvalidElementId:
            out["fase_creada"] = doc.GetElement(cid).Name
    except Exception:
        pass
    try:
        did = el.DemolishedPhaseId
        if did is not None and did != DB.ElementId.InvalidElementId:
            out["fase_demolida"] = doc.GetElement(did).Name
    except Exception:
        pass
    return out


def collect(cat):
    return (DB.FilteredElementCollector(doc)
            .OfCategory(cat)
            .WhereElementIsNotElementType()
            .ToElements())


def bbox(el):
    b = el.get_BoundingBox(None)
    if b is None:
        return None
    return {"min": pt(b.Min), "max": pt(b.Max)}


# ---------- extractores ----------
def export_levels():
    out = []
    for l in DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements():
        out.append({"id": idv(l.Id), "name": l.Name, "elevation": r(l.Elevation)})
    return sorted(out, key=lambda x: x["elevation"])


def export_rooms():
    out = []
    opts = DB.SpatialElementBoundaryOptions()
    for rm in collect(BIC.OST_Rooms):
        if rm.Area <= 0:
            continue  # sin colocar o sin cerrar
        loops = []
        try:
            for loop in rm.GetBoundarySegments(opts):
                poly = []
                for seg in loop:
                    c = seg.GetCurve()
                    poly.append(pt(c.GetEndPoint(0)))
                loops.append(poly)
        except Exception:
            pass
        loc = rm.Location.Point if rm.Location else None
        out.append({
            "id": idv(rm.Id),
            "number": rm.Number,
            "name": bip_val(rm, "ROOM_NAME"),
            "level": level_name(rm),
            "area_m2": round(rm.Area * FT2, 2),
            "point": pt(loc),
            "boundary": loops,
        })
    return out


def export_walls():
    out = []
    for w in collect(BIC.OST_Walls):
        loc = w.Location
        curve = loc.Curve if loc is not None and hasattr(loc, "Curve") else None
        out.append({
            "id": idv(w.Id),
            "level": level_name(w),
            "type": w.Name,
            "thickness": r(w.Width),
            "height": bip_val(w, "WALL_USER_HEIGHT_PARAM"),
            "structural": bool(bip_val(w, "WALL_STRUCTURAL_SIGNIFICANT", as_len=False)),
            "start": pt(curve.GetEndPoint(0)) if curve else None,
            "end": pt(curve.GetEndPoint(1)) if curve else None,
            "fase_creada": phase_info(w)["fase_creada"],
            "fase_demolida": phase_info(w)["fase_demolida"],
        })
    return out


def export_floors():
    out = []
    for f in collect(BIC.OST_Floors):
        area = bip_val(f, "HOST_AREA_COMPUTED", as_len=False)
        out.append({
            "id": idv(f.Id),
            "level": level_name(f),
            "type": f.Name,
            "thickness": bip_val(f, "FLOOR_ATTR_THICKNESS_PARAM"),
            "area_m2": round(area * FT2, 2) if area else None,
            "bbox": bbox(f),
            "fase_creada": phase_info(f)["fase_creada"],
            "fase_demolida": phase_info(f)["fase_demolida"],
        })
    return out


def export_instances(cat, with_size=False):
    out = []
    for el in collect(cat):
        loc = el.Location
        p = loc.Point if loc is not None and hasattr(loc, "Point") else None
        fam, typ = type_info(el)
        lvl = level_of(el)
        item = {
            "id": idv(el.Id),
            "family": fam,
            "type": typ,
            "level": lvl.Name if lvl else None,
            "point": pt(p),
            "z_rel_level": r(p.Z - lvl.Elevation) if (p is not None and lvl) else None,
            "categoria": el.Category.Name if el.Category else None,
            "mark": bip_val(el, "ALL_MODEL_MARK"),
            "comentarios": bip_val(el, "ALL_MODEL_INSTANCE_COMMENTS"),
        }
        item.update(phase_info(el))
        try:
            fd = el.FacingOrientation
            item["facing"] = [round(fd.X, 3), round(fd.Y, 3)]
        except Exception:
            pass
        if with_size:
            item["width"] = first_val(el, ["DOOR_WIDTH", "WINDOW_WIDTH", "FAMILY_WIDTH_PARAM"])
            item["height"] = first_val(el, ["DOOR_HEIGHT", "WINDOW_HEIGHT", "FAMILY_HEIGHT_PARAM"])
            host = getattr(el, "Host", None)
            item["host_wall_id"] = idv(host.Id) if host is not None else None
            item["sill_height"] = bip_val(el, "INSTANCE_SILL_HEIGHT_PARAM")
        out.append(item)
    return out


def export_curves(cat):
    """Elementos lineales MEP (conduit, bandeja, tuberia, conducto)."""
    out = []
    for el in collect(cat):
        loc = el.Location
        curve = loc.Curve if loc is not None and hasattr(loc, "Curve") else None
        fam, typ = type_info(el)
        item = {
            "id": idv(el.Id),
            "type": typ or el.Name,
            "level": level_name(el),
            "categoria": el.Category.Name if el.Category else None,
            "start": pt(curve.GetEndPoint(0)) if curve else None,
            "end": pt(curve.GetEndPoint(1)) if curve else None,
            "sistema": first_val(el, ["RBS_SYSTEM_NAME_PARAM", "RBS_SYSTEM_CLASSIFICATION_PARAM"]),
            "diametro": first_val(el, ["RBS_CONDUIT_DIAMETER_PARAM", "RBS_PIPE_DIAMETER_PARAM",
                                       "RBS_CURVE_DIAMETER_PARAM"]),
            "ancho": first_val(el, ["RBS_CURVE_WIDTH_PARAM"]),
            "alto": first_val(el, ["RBS_CURVE_HEIGHT_PARAM"]),
        }
        item.update(phase_info(el))
        out.append(item)
    return out


def export_bbox_elements(cat):
    out = []
    for el in collect(cat):
        fam, typ = type_info(el)
        out.append({
            "id": idv(el.Id),
            "type": typ or el.Name,
            "level": level_name(el),
            "bbox": bbox(el),
        })
    return out


# ---------- main ----------
def main():
    default = (doc.Title or "modelo") + "_export_mep.json"
    path = forms.save_file(file_ext="json", default_name=default,
                           title="Guardar exportacion del modelo")
    if not path:
        return

    cats = [
        ("puertas",         lambda: export_instances(BIC.OST_Doors, True)),
        ("ventanas",        lambda: export_instances(BIC.OST_Windows, True)),
        ("sanitarios",      lambda: export_instances(BIC.OST_PlumbingFixtures)),
        ("electricos_disp", lambda: export_instances(BIC.OST_ElectricalFixtures)),
        ("tableros_equipos", lambda: export_instances(BIC.OST_ElectricalEquipment)),
        ("luminarias",      lambda: export_instances(BIC.OST_LightingFixtures)),
        ("climatizacion",   lambda: export_instances(BIC.OST_MechanicalEquipment)),
        ("datos",           lambda: export_instances(BIC.OST_DataDevices)),
        ("comunicacion",    lambda: export_instances(BIC.OST_CommunicationDevices)),
        ("telefonia",       lambda: export_instances(BIC.OST_TelephoneDevices)),
        ("seguridad",       lambda: export_instances(BIC.OST_SecurityDevices)),
        ("incendio",        lambda: export_instances(BIC.OST_FireAlarmDevices)),
        ("terminales_aire", lambda: export_instances(BIC.OST_DuctTerminal)),
        ("accesorios_tub",  lambda: export_instances(BIC.OST_PipeAccessory)),
        ("conduits",        lambda: export_curves(BIC.OST_Conduit)),
        ("bandejas",        lambda: export_curves(BIC.OST_CableTray)),
        ("tuberias",        lambda: export_curves(BIC.OST_PipeCurves)),
        ("conductos_aire",  lambda: export_curves(BIC.OST_DuctCurves)),
        ("escaleras",       lambda: export_bbox_elements(BIC.OST_Stairs)),
        ("columnas",        lambda: export_bbox_elements(BIC.OST_StructuralColumns)),
        ("shafts",          lambda: export_bbox_elements(BIC.OST_ShaftOpening)),
    ]

    data = {
        "proyecto": doc.Title,
        "revit": doc.Application.VersionNumber,
        "unidades": "metros / m2",
        "niveles": export_levels(),
        "fases": [p.Name for p in doc.Phases],
        "locales": export_rooms(),
        "muros": export_walls(),
        "pisos": export_floors(),
    }
    for key, fn in cats:
        try:
            data[key] = fn()
        except Exception as ex:  # una categoria que falla no frena el resto
            data[key] = []
            data.setdefault("avisos", []).append("%s: %s" % (key, ex))

    with open(path, "w") as f:
        json.dump(clean(data), f, indent=1, default=_json_default)

    resumen = "\n".join("%s: %d" % (k, len(v)) for k, v in data.items()
                        if isinstance(v, list) and k != "avisos")
    forms.alert("Exportacion lista:\n%s\n\n%s" % (os.path.basename(path), resumen),
                title="Exportar modelo")


main()
