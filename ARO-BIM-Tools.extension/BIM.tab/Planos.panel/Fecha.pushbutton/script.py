# -*- coding: utf-8 -*-
"""Fija una fecha manual para las sheets (solo por hoy) o vuelve a la
fecha automatica del dia."""

__title__ = "Fecha"

from pyrevit import revit, forms, script
import fecha_sheets

doc = revit.doc


manual = fecha_sheets.fecha_manual()
estado = "Fecha manual activa: {}".format(manual) if manual \
    else "Automática: {}".format(fecha_sheets.hoy())

AUTO = "Usar fecha de hoy ({})".format(fecha_sheets.hoy())
MANUAL = "Fijar fecha manual (solo por hoy)..."

opcion = forms.CommandSwitchWindow.show([AUTO, MANUAL], message=estado)
if not opcion:
    script.exit()

if opcion == AUTO:
    fecha_sheets.quitar_manual()
    fecha = fecha_sheets.hoy()
else:
    fecha = forms.ask_for_string(
        default=manual or fecha_sheets.hoy(),
        prompt="Fecha para las sheets (formato mm/dd/aaaa).\n"
               "Se mantiene hasta mañana; luego vuelve a la automática.",
        title="Fecha manual")
    if not fecha:
        script.exit()
    fecha_sheets.fijar_manual(fecha.strip())
    fecha = fecha.strip()

fecha_sheets.aplicar(doc, fecha)
forms.alert(u"Fecha de los planos: {}".format(fecha), title="Fecha")
