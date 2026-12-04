# -*- coding: utf-8 -*-
"""Limpia completamente una o varias vistas: plantilla de vista, filtros,
modificaciones gráficas, elementos y categorías ocultos, modos temporales,
subproyectos y vínculos.

Vistas a limpiar:
  - Si hay vistas seleccionadas en el Navegador de proyectos, esas.
  - Shift+clic: elegir de una lista.
  - En otro caso, la vista activa.

Todo va en una sola transacción, así que se deshace con Ctrl+Z.
"""

from pyrevit import revit, DB, forms, script
from System.Collections.Generic import List

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()
ELEGIR = __shiftclick__  # noqa: F821  (variable que define pyRevit)
TITULO = u"Limpiar vista"

INVALIDO = DB.ElementId.InvalidElementId

OPCIONES = [
    ('plantilla',  u'Quitar plantilla de vista (View Template)'),
    ('temporal',   u'Desactivar ocultar/aislar temporal y "mostrar elementos ocultos"'),
    ('filtros',    u'Quitar filtros'),
    ('cat_vis',    u'Mostrar todas las categorías y subcategorías'),
    ('cat_ovr',    u'Quitar modificaciones gráficas de categorías'),
    ('grupos',     u'Mostrar grupos de categorías (modelo, anotación, importadas, nubes de puntos)'),
    ('analiticas', u'Incluir también categorías del modelo analítico'),
    ('el_ocultos', u'Mostrar elementos ocultos en la vista'),
    ('el_ovr',     u'Quitar modificaciones gráficas de elementos'),
    ('subproy',    u'Restablecer visibilidad de subproyectos (worksets) a "Usar config. global"'),
    ('vinculos',   u'Quitar modificaciones de vínculos de Revit'),
]

TIPOS_NO_VALIDOS = (
    DB.ViewType.Schedule, DB.ViewType.ColumnSchedule, DB.ViewType.PanelSchedule,
    DB.ViewType.ProjectBrowser, DB.ViewType.SystemBrowser, DB.ViewType.Internal,
    DB.ViewType.Undefined,
)


class Opcion(forms.TemplateListItem):
    @property
    def name(self):
        return self.item[1]


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def es_vista_valida(v):
    return isinstance(v, DB.View) and v.ViewType not in TIPOS_NO_VALIDOS


def es_analitica(cat):
    try:
        return cat.CategoryType == DB.CategoryType.AnalyticalModel
    except Exception:
        return False


def todas_las_categorias():
    cats = []
    for c in doc.Settings.Categories:
        cats.append(c)
        for s in c.SubCategories:
            cats.append(s)
    return cats


_MODELO = []


def elementos_ocultables(v):
    """Elementos de modelo (se buscan una sola vez) + los propios de la vista."""
    if not _MODELO:
        _MODELO.extend(
            e for e in DB.FilteredElementCollector(doc)
                         .WhereElementIsNotElementType()
                         .WhereElementIsViewIndependent()
            if e.Category is not None
        )
    propios = [
        e for e in DB.FilteredElementCollector(doc)
                     .OwnedByView(v.Id)
                     .WhereElementIsNotElementType()
        if e.Category is not None
    ]
    return _MODELO + propios


# ---------------------------------------------------------------------------
# Pasos de limpieza (cada uno devuelve cuántas cosas cambió)
# ---------------------------------------------------------------------------
def quitar_plantilla(v, _):
    if v.IsTemplate or v.ViewTemplateId == INVALIDO:
        return 0
    v.ViewTemplateId = INVALIDO
    return 1


def quitar_temporales(v, _):
    n = 0
    modos = [DB.TemporaryViewMode.TemporaryHideIsolate,
             DB.TemporaryViewMode.RevealHiddenElements]
    if hasattr(DB.TemporaryViewMode, 'TemporaryViewProperties'):
        modos.append(DB.TemporaryViewMode.TemporaryViewProperties)
    for modo in modos:
        try:
            if v.IsInTemporaryViewMode(modo):
                v.DisableTemporaryViewMode(modo)
                n += 1
        except Exception:
            pass
    return n


def quitar_filtros(v, _):
    if not v.AreGraphicsOverridesAllowed():
        return 0
    ids = list(v.GetFilters())
    for fid in ids:
        v.RemoveFilter(fid)
    return len(ids)


def mostrar_categorias(v, sel):
    n = 0
    for c in todas_las_categorias():
        if es_analitica(c) and 'analiticas' not in sel:
            continue
        try:
            if v.CanCategoryBeHidden(c.Id) and v.GetCategoryHidden(c.Id):
                v.SetCategoryHidden(c.Id, False)
                n += 1
        except Exception:
            pass
    return n


def quitar_overrides_categorias(v, _):
    if not v.AreGraphicsOverridesAllowed():
        return 0
    vacio = DB.OverrideGraphicSettings()
    n = 0
    for c in todas_las_categorias():
        try:
            if v.IsCategoryOverridable(c.Id):
                v.SetCategoryOverrides(c.Id, vacio)
                n += 1
        except Exception:
            pass
    return n


def mostrar_grupos(v, sel):
    props = ['AreModelCategoriesHidden', 'AreAnnotationCategoriesHidden',
             'AreImportCategoriesHidden', 'ArePointCloudsHidden']
    if 'analiticas' in sel:
        props.append('AreAnalyticalModelCategoriesHidden')
    n = 0
    for p in props:
        try:
            if getattr(v, p):
                setattr(v, p, False)
                n += 1
        except Exception:
            pass
    return n


def mostrar_elementos(v, _):
    ocultos = List[DB.ElementId]()
    for e in elementos_ocultables(v):
        try:
            if e.IsHidden(v):
                ocultos.Add(e.Id)
        except Exception:
            pass
    if ocultos.Count:
        v.UnhideElements(ocultos)
    return ocultos.Count


def quitar_overrides_elementos(v, _):
    if not v.AreGraphicsOverridesAllowed():
        return 0
    # Regenerar para que el colector vea lo que se acaba de mostrar
    doc.Regenerate()
    vacio = DB.OverrideGraphicSettings()
    n = 0
    for e in DB.FilteredElementCollector(doc, v.Id).WhereElementIsNotElementType():
        try:
            v.SetElementOverrides(e.Id, vacio)
            n += 1
        except Exception:
            pass
    return n


def restablecer_subproyectos(v, _):
    if not doc.IsWorkshared:
        return 0
    n = 0
    for ws in DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset):
        try:
            if v.GetWorksetVisibility(ws.Id) != DB.WorksetVisibility.UseGlobalSetting:
                v.SetWorksetVisibility(ws.Id, DB.WorksetVisibility.UseGlobalSetting)
                n += 1
        except Exception:
            pass
    return n


def quitar_overrides_vinculos(v, _):
    if not hasattr(v, 'RemoveLinkOverrides'):
        return None  # API no disponible en esta versión de Revit
    ids = [e.Id for e in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkType)]
    ids += [e.Id for e in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance)]
    n = 0
    for lid in ids:
        try:
            v.RemoveLinkOverrides(lid)
            n += 1
        except Exception:
            pass
    return n


# El orden importa: primero se suelta la plantilla y los modos temporales,
# luego se muestra todo y al final se limpian las modificaciones de elementos.
PASOS = [
    ('plantilla',  quitar_plantilla,            u'plantilla quitada'),
    ('temporal',   quitar_temporales,           u'modos temporales desactivados'),
    ('filtros',    quitar_filtros,              u'filtros quitados'),
    ('cat_vis',    mostrar_categorias,          u'categorías mostradas'),
    ('cat_ovr',    quitar_overrides_categorias, u'categorías restablecidas'),
    ('grupos',     mostrar_grupos,              u'grupos de categorías mostrados'),
    ('el_ocultos', mostrar_elementos,           u'elementos mostrados'),
    ('el_ovr',     quitar_overrides_elementos,  u'elementos restablecidos'),
    ('subproy',    restablecer_subproyectos,    u'subproyectos restablecidos'),
    ('vinculos',   quitar_overrides_vinculos,   u'vínculos restablecidos'),
]


# ---------------------------------------------------------------------------
# Programa principal
# ---------------------------------------------------------------------------
def obtener_vistas():
    if ELEGIR:
        vistas = forms.select_views(title=u'Vistas a limpiar', multiple=True,
                                    filterfunc=es_vista_valida)
        return vistas or []

    seleccion = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
    vistas = [v for v in seleccion if es_vista_valida(v)]
    if vistas:
        return vistas

    activa = doc.ActiveView
    if not es_vista_valida(activa):
        forms.alert(u'La vista activa no se puede limpiar.', title=TITULO, exitscript=True)
    return [activa]


def main():
    vistas = obtener_vistas()
    if not vistas:
        return

    items = [Opcion(o, checked=(o[0] != 'analiticas')) for o in OPCIONES]
    elegidas = forms.SelectFromList.show(
        items,
        title=u'Limpiar {} vista(s)'.format(len(vistas)),
        multiselect=True,
        button_name=u'Limpiar',
        width=560, height=460,
    )
    if not elegidas:
        return
    sel = set(o[0] for o in elegidas)

    resultados = []
    with revit.Transaction(TITULO):
        for v in vistas:
            lineas = []
            for clave, funcion, texto in PASOS:
                if clave not in sel:
                    continue
                try:
                    n = funcion(v, sel)
                    if n is None:
                        lineas.append(u'- {}: no disponible en esta versión'.format(texto))
                    elif n:
                        lineas.append(u'- {}: {}'.format(texto, n))
                except Exception as ex:
                    lineas.append(u'- ERROR en "{}": {}'.format(texto, ex))
            resultados.append((v, lineas))

    output.print_md(u'## Limpieza de vistas')
    for v, lineas in resultados:
        output.print_md(u'### {} {}'.format(output.linkify(v.Id), v.Name))
        output.print_md(u'\n'.join(lineas) if lineas else u'- Ya estaba limpia.')


main()
