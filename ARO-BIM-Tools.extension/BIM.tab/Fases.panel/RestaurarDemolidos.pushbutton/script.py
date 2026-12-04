# -*- coding: utf-8 -*-
"""Pasa a "Existing to remain" los elementos a demoler en la fase de la vista activa
(Phase Demolished = None).

Si hay elementos seleccionados, actúa solo sobre ellos; si no, sobre todos los
demolidos visibles en la vista. Shift+clic: todos los demolidos del modelo.
"""

from Autodesk.Revit.DB import (
    FilteredElementCollector, BuiltInParameter, ElementId, ElementOnPhaseStatus,
    Transaction
)
from System.Collections.Generic import List
from pyrevit import revit, forms, script

doc = revit.doc
uidoc = revit.uidoc
view = doc.ActiveView
output = script.get_output()

TODO_MODELO = __shiftclick__  # noqa: F821  (lo define pyRevit)

# --- Fase de la vista -------------------------------------------------------
phase_param = view.get_Parameter(BuiltInParameter.VIEW_PHASE)
if not phase_param or phase_param.AsElementId() == ElementId.InvalidElementId:
    forms.alert("La vista activa no tiene fase asignada.", exitscript=True)
view_phase_id = phase_param.AsElementId()
phase_name = doc.GetElement(view_phase_id).Name


def es_demolido(el):
    try:
        return el.HasPhases() and \
            el.GetPhaseStatus(view_phase_id) == ElementOnPhaseStatus.Demolished
    except Exception:
        return False


# --- Elementos a restaurar --------------------------------------------------
sel_ids = uidoc.Selection.GetElementIds()
if sel_ids.Count and not TODO_MODELO:
    elementos = [doc.GetElement(i) for i in sel_ids]
    origen = "de la selección"
elif TODO_MODELO:
    elementos = FilteredElementCollector(doc).WhereElementIsNotElementType()
    origen = "de todo el modelo"
else:
    elementos = FilteredElementCollector(doc, view.Id).WhereElementIsNotElementType()
    origen = "visibles en esta vista"

demolidos = [el for el in elementos if es_demolido(el)]
if not demolidos:
    forms.alert("No hay elementos a demoler {} (fase '{}').".format(origen, phase_name),
                exitscript=True)

if not forms.alert("Se van a pasar a 'Existing to remain' {} elemento(s) {}.\n"
                   "(Phase Demolished = None)\n\n¿Continuar?".format(len(demolidos), origen),
                   yes=True, no=True):
    script.exit()

# --- Quitar la demolición ---------------------------------------------------
# Puertas/ventanas alojadas en muros demolidos tienen el parámetro bloqueado
# hasta que se restaura el muro, así que se hacen varias pasadas.
pendientes = list(demolidos)
restaurados = []
t = Transaction(doc, "Restaurar demolidos")
t.Start()
for _ in range(3):
    fallidos = []
    for el in pendientes:
        if not es_demolido(el):  # se restauró solo al restaurar su anfitrión
            restaurados.append(el)
            continue
        p = el.get_Parameter(BuiltInParameter.PHASE_DEMOLISHED)
        try:
            if p and not p.IsReadOnly and p.Set(ElementId.InvalidElementId):
                restaurados.append(el)
            else:
                fallidos.append(el)
        except Exception:
            fallidos.append(el)
    doc.Regenerate()
    if not fallidos or len(fallidos) == len(pendientes):
        pendientes = fallidos
        break
    pendientes = fallidos
t.Commit()

# --- Resultado --------------------------------------------------------------
uidoc.Selection.SetElementIds(List[ElementId]([el.Id for el in restaurados]))

if pendientes:
    output.print_md("## Restaurar demolidos — fase *{}*".format(phase_name))
    output.print_md("**{}** restaurados. **{}** no se pudieron cambiar "
                    "(parámetro de solo lectura):".format(len(restaurados), len(pendientes)))
    for el in pendientes:
        cat = el.Category.Name if el.Category else "-"
        print("{}  {}  {}".format(output.linkify(el.Id), cat, el.Name))
else:
    forms.toast("{} elemento(s) pasados a 'Existing to remain'.".format(len(restaurados)),
                title="Restaurar Demolidos")
