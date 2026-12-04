# -*- coding: utf-8 -*-
"""Selecciona los elementos a demoler (estado de fase "Demolished") en la fase de la vista activa.

Clic: solo los elementos visibles en la vista activa.
Shift+clic: todos los elementos del modelo demolidos en esa fase.
"""

from Autodesk.Revit.DB import (
    FilteredElementCollector, BuiltInParameter, ElementId, ElementOnPhaseStatus
)
from System.Collections.Generic import List
from pyrevit import revit, forms, script

doc = revit.doc
uidoc = revit.uidoc
view = doc.ActiveView

SOLO_VISTA = not __shiftclick__  # noqa: F821  (lo define pyRevit)

# --- Fase de la vista -------------------------------------------------------
phase_param = view.get_Parameter(BuiltInParameter.VIEW_PHASE)
if not phase_param or phase_param.AsElementId() == ElementId.InvalidElementId:
    forms.alert("La vista activa no tiene fase asignada.", exitscript=True)
view_phase_id = phase_param.AsElementId()
phase_name = doc.GetElement(view_phase_id).Name

# --- Elementos demolidos en la fase -----------------------------------------
if SOLO_VISTA:
    collector = FilteredElementCollector(doc, view.Id)
else:
    collector = FilteredElementCollector(doc)

demolidos = List[ElementId]()
for el in collector.WhereElementIsNotElementType():
    try:
        if el.HasPhases() and \
                el.GetPhaseStatus(view_phase_id) == ElementOnPhaseStatus.Demolished:
            demolidos.Add(el.Id)
    except Exception:
        continue

if demolidos.Count == 0:
    forms.alert("No hay elementos a demoler en la fase '{}'{}.".format(
        phase_name, " visibles en esta vista" if SOLO_VISTA else ""))
    script.exit()

uidoc.Selection.SetElementIds(demolidos)
forms.toast("{} elemento(s) a demoler seleccionados (fase: {}).".format(
    demolidos.Count, phase_name), title="Seleccionar Demolidos")
