# -*- coding: utf-8 -*-
"""Logica compartida para la fecha de las sheets (Sheet Issue Date).

Por defecto las sheets toman la fecha del dia. Si se fija una fecha manual
con el boton "Fecha", se respeta solo durante el dia en que se fijo; al dia
siguiente vuelve sola a la fecha automatica."""

import datetime

from pyrevit import DB, script

# ---------------------------------------------------------------------------
# CONFIGURACION
FORMATO = "%m/%d/%Y"
# ---------------------------------------------------------------------------

_cfg = script.get_config("FechaSheets")


def hoy():
    return datetime.date.today().strftime(FORMATO)


def fecha_manual():
    """Fecha manual vigente, o None si no hay o ya caduco."""
    fecha = _cfg.get_option("manual_fecha", "")
    fijada = _cfg.get_option("manual_fijada_el", "")
    if fecha and fijada == hoy():
        return fecha
    return None


def fijar_manual(fecha):
    _cfg.manual_fecha = fecha
    _cfg.manual_fijada_el = hoy()
    script.save_config()


def quitar_manual():
    _cfg.manual_fecha = ""
    _cfg.manual_fijada_el = ""
    script.save_config()


def fecha_objetivo():
    return fecha_manual() or hoy()


def _editable(doc, el):
    if not doc.IsWorkshared:
        return True
    estado = DB.WorksharingUtils.GetCheckoutStatus(doc, el.Id)
    return estado != DB.CheckoutStatus.OwnedByOtherUser


def aplicar(doc, fecha=None):
    """Pone la fecha en Project Issue Date (la que muestra el cajetin) y en
    Sheet Issue Date de cada sheet. Devuelve la cantidad de parametros
    cambiados."""
    if doc is None or doc.IsFamilyDocument or doc.IsReadOnly \
            or getattr(doc, "IsLinked", False):
        return 0
    fecha = fecha or fecha_objetivo()

    objetivos = [(doc.ProjectInformation, DB.BuiltInParameter.PROJECT_ISSUE_DATE)]
    for sheet in DB.FilteredElementCollector(doc) \
            .OfClass(DB.ViewSheet).WhereElementIsNotElementType():
        if not sheet.IsPlaceholder:
            objetivos.append((sheet, DB.BuiltInParameter.SHEET_ISSUE_DATE))

    pendientes = []
    for el, bip in objetivos:
        p = el.get_Parameter(bip)
        if p and not p.IsReadOnly and p.AsString() != fecha \
                and _editable(doc, el):
            pendientes.append(p)

    if not pendientes:
        return 0

    t = DB.Transaction(doc, "Fecha de sheets")
    t.Start()
    try:
        for p in pendientes:
            p.Set(fecha)
        t.Commit()
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    return len(pendientes)
