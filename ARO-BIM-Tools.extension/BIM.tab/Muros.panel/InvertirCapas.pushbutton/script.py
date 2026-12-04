# -*- coding: utf-8 -*-
"""Invierte el orden de las capas de los muros seleccionados:
las capas del exterior pasan al interior y viceversa.

Funciona en pyRevit (motor IronPython) y en RevitPythonShell.
"""

from Autodesk.Revit.DB import (
    BuiltInParameter,
    CompoundStructure,
    CompoundStructureLayer,
    FilteredElementCollector,
    ShellLayerType,
    Transaction,
    Wall,
    WallKind,
    WallSweepType,
    WallType,
)
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI import (
    TaskDialog,
    TaskDialogCommandLinkId,
    TaskDialogCommonButtons,
    TaskDialogResult,
)
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from System.Collections.Generic import List

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
SUFIJO = " (invertido)"

uidoc = __revit__.ActiveUIDocument
doc = uidoc.Document


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
class FiltroMuros(ISelectionFilter):
    def AllowElement(self, elem):
        return isinstance(elem, Wall)

    def AllowReference(self, ref, pt):
        return False


def nombre_tipo(tipo):
    return tipo.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM).AsString()


def obtener_muros():
    """Muros preseleccionados o, si no hay, pide seleccionarlos."""
    ids = uidoc.Selection.GetElementIds()
    muros = [doc.GetElement(i) for i in ids]
    muros = [m for m in muros if isinstance(m, Wall)]
    if muros:
        return muros
    try:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element, FiltroMuros(), "Selecciona los muros a invertir")
    except OperationCanceledException:
        return []
    return [doc.GetElement(r) for r in refs]


def invertir_condicion(valor, enum_tipo):
    """Intercambia Exterior <-> Interior en OpeningWrapping / EndCap."""
    texto = str(valor)
    if texto == "Exterior":
        return getattr(enum_tipo, "Interior")
    if texto == "Interior":
        return getattr(enum_tipo, "Exterior")
    return valor  # Ninguno / Ambos: no cambia


def es_compuesta_real(cs):
    """True si el muro tiene regiones divididas o barridos/telares de verdad.
    (Revit marca muchos muros simples como 'verticalmente compuestos'.)"""
    if not cs.IsVerticallyCompound:
        return False
    if cs.GetRegionIds().Count > cs.LayerCount:
        return True
    for tipo in (WallSweepType.Sweep, WallSweepType.Reveal):
        if cs.GetWallSweepsInfo(tipo).Count > 0:
            return True
    return False


def invertir_estructura(cs_original):
    """Devuelve una CompoundStructure nueva con las capas invertidas
    (núcleo y ajustes asociados incluidos)."""
    cs = cs_original
    capas = list(cs.GetLayers())
    n = len(capas)

    primera_nucleo = cs.GetFirstCoreLayerIndex()   # = nº de capas de acabado exterior
    ultima_nucleo = cs.GetLastCoreLayerIndex()
    idx_variable = cs.VariableLayerIndex
    try:
        idx_estructural = cs.StructuralMaterialIndex
    except Exception:
        idx_estructural = -1
    envolver_huecos = cs.OpeningWrapping
    envolver_extremos = cs.EndCap

    # Se crea una estructura simple nueva: así funciona también con muros que
    # Revit marca como "verticalmente compuestos" sin serlo en realidad.
    capas.reverse()
    cs = CompoundStructure.CreateSimpleCompoundStructure(List[CompoundStructureLayer](capas))

    # Límites del núcleo: las capas exteriores pasan a ser las interiores.
    cs.SetNumberOfShellLayers(ShellLayerType.Exterior, 0)
    cs.SetNumberOfShellLayers(ShellLayerType.Interior, 0)
    cs.SetNumberOfShellLayers(ShellLayerType.Exterior, n - 1 - ultima_nucleo)
    cs.SetNumberOfShellLayers(ShellLayerType.Interior, primera_nucleo)

    if idx_variable >= 0:
        cs.VariableLayerIndex = n - 1 - idx_variable
    if idx_estructural >= 0:
        try:
            cs.StructuralMaterialIndex = n - 1 - idx_estructural
        except Exception:
            pass

    cs.OpeningWrapping = invertir_condicion(envolver_huecos, type(envolver_huecos))
    cs.EndCap = invertir_condicion(envolver_extremos, type(envolver_extremos))
    return cs


def contar_muros_de_tipos(ids_tipo):
    ids = set(ids_tipo)
    return sum(1 for w in FilteredElementCollector(doc).OfClass(Wall)
               if str(w.GetTypeId()) in ids)


def preguntar_modo(ids_tipo, n_seleccionados):
    """Devuelve 'sobrescribir', 'duplicar' o None (cancelado)."""
    total = contar_muros_de_tipos(ids_tipo)
    dlg = TaskDialog("Invertir capas")
    dlg.MainInstruction = u"¿Cómo querés invertir las capas?"
    dlg.MainContent = u"{} muro(s) seleccionado(s), {} tipo(s).".format(
        n_seleccionados, len(ids_tipo))
    dlg.AddCommandLink(
        TaskDialogCommandLinkId.CommandLink1,
        u"Sobrescribir el tipo",
        u"Modifica el tipo original. Afecta a los {} muros del proyecto "
        u"que usan este/estos tipo(s).".format(total))
    dlg.AddCommandLink(
        TaskDialogCommandLinkId.CommandLink2,
        u"Duplicar como \"{}\"".format(SUFIJO.strip()),
        u"Crea (o reutiliza) un tipo invertido y lo asigna solo a los muros "
        u"seleccionados. El tipo original no se toca.")
    dlg.CommonButtons = TaskDialogCommonButtons.Cancel
    res = dlg.Show()
    if res == TaskDialogResult.CommandLink1:
        return "sobrescribir"
    if res == TaskDialogResult.CommandLink2:
        return "duplicar"
    return None


def buscar_tipo_por_nombre(nombre):
    for t in FilteredElementCollector(doc).OfClass(WallType):
        if nombre_tipo(t) == nombre:
            return t
    return None


def tipo_invertido(tipo):
    """Devuelve el tipo invertido de 'tipo', creándolo si no existe.
    Si el tipo ya es un '(invertido)', vuelve al original."""
    nombre = nombre_tipo(tipo)
    if nombre.endswith(SUFIJO):
        destino = nombre[:-len(SUFIJO)]
    else:
        destino = nombre + SUFIJO

    existente = buscar_tipo_por_nombre(destino)
    if existente:
        return existente

    nuevo = tipo.Duplicate(destino)
    cs = nuevo.GetCompoundStructure()
    nuevo.SetCompoundStructure(invertir_estructura(cs))
    return nuevo


# ---------------------------------------------------------------------------
# Programa principal
# ---------------------------------------------------------------------------
def main():
    muros = obtener_muros()
    if not muros:
        return

    # Agrupar muros por tipo
    por_tipo = {}
    for m in muros:
        por_tipo.setdefault(str(m.WallType.Id), []).append(m)

    modo = preguntar_modo(list(por_tipo.keys()), len(muros))
    if modo is None:
        return

    hechos, omitidos = [], []

    t = Transaction(doc, "Invertir capas de muro")
    t.Start()
    try:
        for lista in por_tipo.values():
            tipo = lista[0].WallType
            nombre = nombre_tipo(tipo)

            if tipo.Kind != WallKind.Basic:
                omitidos.append(u"{} (muro cortina o apilado)".format(nombre))
                continue
            cs = tipo.GetCompoundStructure()
            if cs is None or cs.LayerCount < 2:
                omitidos.append(u"{} (menos de 2 capas)".format(nombre))
                continue
            if es_compuesta_real(cs):
                omitidos.append(u"{} (tiene regiones divididas o barridos)".format(nombre))
                continue

            if modo == "duplicar":
                nuevo = tipo_invertido(tipo)
                for m in lista:
                    m.WallType = nuevo
                hechos.append(u"{}  ->  {}  ({} muros)".format(
                    nombre, nombre_tipo(nuevo), len(lista)))
            else:
                tipo.SetCompoundStructure(invertir_estructura(cs))
                hechos.append(u"{} (tipo sobrescrito)".format(nombre))
        t.Commit()
    except Exception as e:
        t.RollBack()
        TaskDialog.Show("Invertir capas", u"Error, no se ha cambiado nada:\n\n{}".format(e))
        return

    msg = u""
    if hechos:
        msg += u"Invertidos:\n" + u"\n".join(hechos)
    if omitidos:
        msg += u"\n\nOmitidos:\n" + u"\n".join(omitidos)
    TaskDialog.Show("Invertir capas", msg or u"Nada que hacer.")


main()
