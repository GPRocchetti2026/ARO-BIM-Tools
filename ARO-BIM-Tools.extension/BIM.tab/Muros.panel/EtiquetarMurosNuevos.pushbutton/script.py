# -*- coding: utf-8 -*-
"""Etiqueta solo los muros con estado de fase "New" en la vista activa."""

from Autodesk.Revit.DB import (
    FilteredElementCollector, BuiltInCategory, BuiltInParameter, ElementId,
    ElementOnPhaseStatus, IndependentTag, TagOrientation, LeaderEndCondition, Reference,
    LocationCurve, FamilySymbol, ElementType, ViewType, Transaction, XYZ
)
from pyrevit import revit, forms, script

doc = revit.doc
view = doc.ActiveView
output = script.get_output()

# --- Formato de la etiqueta ------------------------------------------------
LEADER_LENGTH_IN = 0.5             # longitud del leader en papel (pulgadas)
ARROWHEAD_NAME = 'Heavy End 1/8"'  # tipo de arrowhead a usar

# --- Comprobaciones de la vista -------------------------------------------
TAGGABLE_VIEWS = (ViewType.FloorPlan, ViewType.CeilingPlan, ViewType.Section,
                  ViewType.Elevation, ViewType.Detail, ViewType.AreaPlan,
                  ViewType.EngineeringPlan)
PLAN_VIEWS = (ViewType.FloorPlan, ViewType.CeilingPlan, ViewType.AreaPlan,
              ViewType.EngineeringPlan)
if view.ViewType not in TAGGABLE_VIEWS:
    forms.alert("Abre una planta, sección o alzado antes de ejecutar.", exitscript=True)

phase_param = view.get_Parameter(BuiltInParameter.VIEW_PHASE)
if not phase_param:
    forms.alert("La vista activa no tiene fase asignada.", exitscript=True)
view_phase_id = phase_param.AsElementId()

def type_name(elem):
    p = elem.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
    return p.AsString() if p else ""

# --- Tipo de etiqueta de muro ----------------------------------------------
wall_tag_types = (FilteredElementCollector(doc)
                  .OfClass(FamilySymbol)
                  .OfCategory(BuiltInCategory.OST_WallTags)
                  .ToElements())
if not wall_tag_types:
    forms.alert("No hay familias de etiqueta de muro cargadas.", exitscript=True)

tag_options = {"{} : {}".format(t.FamilyName, type_name(t)): t for t in wall_tag_types}
choice = forms.SelectFromList.show(sorted(tag_options.keys()),
                                   title="Tipo de etiqueta de muro",
                                   button_name="Etiquetar")
if not choice:
    script.exit()
tag_type = tag_options[choice]

# --- Arrowhead -------------------------------------------------------------
# Los tipos de arrowhead son ElementType con el parámetro ARROW_TYPE.
arrowheads = [e for e in FilteredElementCollector(doc).OfClass(ElementType)
              if e.get_Parameter(BuiltInParameter.ARROW_TYPE)]
arrowhead = next((a for a in arrowheads
                  if type_name(a).lower() == ARROWHEAD_NAME.lower()), None)
if not arrowhead:
    arrow_options = {type_name(a): a for a in arrowheads}
    pick = forms.SelectFromList.show(sorted(arrow_options.keys()),
                                     title="No se encontró '{}'. Elige arrowhead".format(ARROWHEAD_NAME),
                                     button_name="Usar")
    if not pick:
        script.exit()
    arrowhead = arrow_options[pick]

# --- Muros ya etiquetados en esta vista ------------------------------------
def eid_int(eid):
    return eid.IntegerValue if hasattr(eid, "IntegerValue") else eid.Value

def tagged_ids(tag):
    try:  # Revit 2022+
        return [eid_int(i) for i in tag.GetTaggedLocalElementIds()]
    except AttributeError:  # Revit <= 2021
        return [eid_int(tag.TaggedLocalElementId)]

already_tagged = set()
for tag in FilteredElementCollector(doc, view.Id).OfClass(IndependentTag):
    already_tagged.update(tagged_ids(tag))

# --- Muros "New" visibles en la vista --------------------------------------
walls = (FilteredElementCollector(doc, view.Id)
         .OfCategory(BuiltInCategory.OST_Walls)
         .WhereElementIsNotElementType()
         .ToElements())

new_walls = [w for w in walls
             if w.GetPhaseStatus(view_phase_id) == ElementOnPhaseStatus.New
             and eid_int(w.Id) not in already_tagged
             and isinstance(w.Location, LocationCurve)]

if not new_walls:
    forms.alert("No hay muros 'New' sin etiquetar en esta vista.", exitscript=True)

# --- Geometría del leader --------------------------------------------------
# 1/2" en papel -> pies de modelo según la escala de la vista
leader_len = LEADER_LENGTH_IN / 12.0 * view.Scale

def leader_points(wall):
    """Devuelve (punta del leader en la cara del muro, posición de la etiqueta)."""
    mid = wall.Location.Curve.Evaluate(0.5, True)
    if view.ViewType in PLAN_VIEWS:
        # Hacia la cara exterior del muro, perpendicular a él
        direction = XYZ(wall.Orientation.X, wall.Orientation.Y, 0).Normalize()
        end = mid + direction * (wall.Width / 2.0)
    else:
        direction = view.UpDirection
        end = mid
    return end, end + direction * leader_len

def set_leader(tag, head):
    # Attached: Revit fija la punta del leader sobre el muro
    tag.LeaderEndCondition = LeaderEndCondition.Attached
    tag.TagHeadPosition = head

# --- Crear etiquetas -------------------------------------------------------
created, failed = 0, []
t = Transaction(doc, "Tag New Walls")
t.Start()
try:
    if not tag_type.IsActive:
        tag_type.Activate()
        doc.Regenerate()
    tag_type.get_Parameter(BuiltInParameter.LEADER_ARROWHEAD).Set(arrowhead.Id)

    for wall in new_walls:
        try:
            ref = Reference(wall)
            end, head = leader_points(wall)
            tag = IndependentTag.Create(doc, tag_type.Id, view.Id, ref,
                                        True, TagOrientation.Horizontal, head)
            set_leader(tag, head)
            created += 1
        except Exception as ex:
            failed.append((wall, ex))
    t.Commit()
except Exception:
    t.RollBack()
    raise

# --- Informe ---------------------------------------------------------------
output.print_md("## Tag New Walls")
output.print_md("**{}** etiquetas creadas en *{}* (leader {}\", arrowhead *{}*).".format(
    created, view.Name, LEADER_LENGTH_IN, type_name(arrowhead)))
if failed:
    output.print_md("### No se pudieron etiquetar:")
    for wall, ex in failed:
        output.print_md("- {} : {}".format(output.linkify(wall.Id), ex))
