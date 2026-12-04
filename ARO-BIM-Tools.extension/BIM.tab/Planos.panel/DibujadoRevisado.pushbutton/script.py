# -*- coding: utf-8 -*-
"""Pone Drawn By y Checked By en todas las sheets del modelo."""

__title__ = "Drawn /\nChecked"

from pyrevit import revit, DB, script

doc = revit.doc
output = script.get_output()

# ---------------------------------------------------------------------------
# CONFIGURACION / SETUP: edit these two values before using the button
DRAWN_BY = "XX"    # <- your initials
CHECKED_BY = "YY"  # <- reviewer initials
# ---------------------------------------------------------------------------

sheets = [s for s in DB.FilteredElementCollector(doc)
          .OfClass(DB.ViewSheet)
          .WhereElementIsNotElementType()
          if not s.IsPlaceholder]

valores = ((DB.BuiltInParameter.SHEET_DRAWN_BY, DRAWN_BY),
           (DB.BuiltInParameter.SHEET_CHECKED_BY, CHECKED_BY))

cambiadas = 0
with revit.Transaction("Drawn By / Checked By"):
    for sheet in sheets:
        cambio = False
        for bip, valor in valores:
            p = sheet.get_Parameter(bip)
            if p and not p.IsReadOnly and p.AsString() != valor:
                p.Set(valor)
                cambio = True
        if cambio:
            cambiadas += 1

output.print_md("**Sheets:** {}  \n**Modificadas:** {}".format(len(sheets), cambiadas))
