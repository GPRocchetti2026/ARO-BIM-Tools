# -*- coding: utf-8 -*-
"""Elimina las tablas de planificacion de Puertas y Ventanas existentes
y crea tablas nuevas con campos y ordenacion estandar. Si faltan los
parametros de texto Door Type / Hardware / Window Type, los crea.
Opcionalmente coloca las nuevas tablas en los planos donde estaban las antiguas."""

__title__ = "Recrear\nTablas P/V"
__author__ = ""

import os
import tempfile

from pyrevit import revit, DB, forms, script

doc = revit.doc
output = script.get_output()

# ---------------------------------------------------------------------------
# CONFIGURACION: edita aqui nombres y campos.
# Cada campo se busca primero por BuiltInParameter ("bip") y despues por
# nombre de parametro ("nombres"). Si no se encuentra y "crear" es True, se
# crea como parametro de proyecto de TEXTO, de instancia, en Datos de
# identidad. Si no, se avisa y se omite.
# ---------------------------------------------------------------------------

# Archivo de parametros compartidos de la oficina (opcional). Si se indica y
# contiene un parametro con el mismo nombre, se usa ese (mismo GUID que el
# template). Si es None o no lo contiene, se crea uno nuevo.
ARCHIVO_PARAMETROS_COMPARTIDOS = None   # p.ej. r"C:\BIM\SharedParameters.txt"

# Fases de las tablas (se busca el primer nombre que exista en el modelo)
FASE = ["New Construction", "Nueva construcción"]
FILTRO_FASE = ["Show New", "Mostrar nuevo"]

# Los campos se centran (horizontal y verticalmente) salvo los que
# tengan "centrar": False en CONFIG.

CONFIG = [
    {
        "categoria": DB.BuiltInCategory.OST_Doors,
        "etiqueta": "Puertas",
        "nombre": "Door Schedule",
        "campos": [
            {"bip": ["ALL_MODEL_MARK"]},
            {"nombres": ["Door Type"], "crear": True},
            {"bip": ["DOOR_WIDTH", "FAMILY_WIDTH_PARAM"]},
            {"bip": ["DOOR_HEIGHT", "FAMILY_HEIGHT_PARAM"]},
            {"nombres": ["Hardware"], "crear": True},
            {"bip": ["DOOR_OPERATION_TYPE"], "nombres": ["Operation", "Operación"]},
            {"bip": ["ALL_MODEL_INSTANCE_COMMENTS"], "centrar": False},
        ],
        "ordenar_por": 0,   # indice del campo para ordenar (0 = Mark)
    },
    {
        "categoria": DB.BuiltInCategory.OST_Windows,
        "etiqueta": "Ventanas",
        "nombre": "Window Schedule",
        "campos": [
            {"bip": ["ALL_MODEL_MARK"]},
            {"nombres": ["Window Type"], "crear": True},
            {"bip": ["WINDOW_WIDTH", "FAMILY_WIDTH_PARAM"]},
            {"bip": ["WINDOW_HEIGHT", "FAMILY_HEIGHT_PARAM"]},
            {"bip": ["ALL_MODEL_INSTANCE_COMMENTS"], "centrar": False},
        ],
        "ordenar_por": 0,
    },
]

parametros_creados = []   # para el informe final


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def id_val(eid):
    """Valor numerico de un ElementId (Revit 2024+ usa .Value)."""
    return eid.Value if hasattr(eid, "Value") else eid.IntegerValue


def bip_id_val(nombre_bip):
    bip = getattr(DB.BuiltInParameter, nombre_bip, None)
    return id_val(DB.ElementId(bip)) if bip is not None else None


def tablas_de_categoria(bic):
    cat_id = id_val(DB.ElementId(bic))
    res = []
    for vs in DB.FilteredElementCollector(doc).OfClass(DB.ViewSchedule):
        if vs.IsTemplate or vs.IsTitleblockRevisionSchedule:
            continue
        defn = vs.Definition
        # Se excluyen tablas de claves (borrarlas elimina los valores clave)
        # y computos de materiales.
        if defn.IsKeySchedule or defn.IsMaterialTakeoff:
            continue
        if id_val(defn.CategoryId) == cat_id:
            res.append(vs)
    return res


def ubicaciones_en_planos(tablas):
    """{schedule_id_val: [(sheet_id, XYZ), ...]}"""
    ids = set(id_val(t.Id) for t in tablas)
    res = {}
    for ssi in DB.FilteredElementCollector(doc).OfClass(DB.ScheduleSheetInstance):
        sid = id_val(ssi.ScheduleId)
        if sid in ids:
            res.setdefault(sid, []).append((ssi.OwnerViewId, ssi.Point))
    return res


def nombre_unico(base):
    existentes = set(v.Name for v in DB.FilteredElementCollector(doc).OfClass(DB.View))
    nombre, i = base, 2
    while nombre in existentes:
        nombre = "{} ({})".format(base, i)
        i += 1
    return nombre


# ---------------------------------------------------------------------------
# Parametros de proyecto
# ---------------------------------------------------------------------------
def buscar_parametro_proyecto(nombre):
    """(Definition, Binding) de un parametro de proyecto existente, o (None, None)."""
    it = doc.ParameterBindings.ForwardIterator()
    it.Reset()
    while it.MoveNext():
        if it.Key.Name == nombre:
            return it.Key, it.Current
    return None, None


def insertar_binding(definicion, binding):
    if hasattr(DB, "GroupTypeId"):   # Revit 2022+
        return doc.ParameterBindings.Insert(definicion, binding, DB.GroupTypeId.IdentityData)
    return doc.ParameterBindings.Insert(definicion, binding,
                                        DB.BuiltInParameterGroup.PG_IDENTITY_DATA)


def buscar_en_archivo_compartido(app, nombre):
    if not ARCHIVO_PARAMETROS_COMPARTIDOS or not os.path.exists(ARCHIVO_PARAMETROS_COMPARTIDOS):
        return None
    app.SharedParametersFilename = ARCHIVO_PARAMETROS_COMPARTIDOS
    archivo = app.OpenSharedParameterFile()
    if archivo is None:
        return None
    for grupo in archivo.Groups:
        for d in grupo.Definitions:
            if d.Name == nombre:
                return d
    return None


def crear_definicion_temporal(app, nombre):
    """Crea la definicion en un archivo de parametros compartidos temporal
    (la API solo permite crear parametros de proyecto a partir de uno)."""
    ruta = os.path.join(tempfile.gettempdir(), "pyrevit_parametros_temp.txt")
    open(ruta, "w").close()
    app.SharedParametersFilename = ruta
    grupo = app.OpenSharedParameterFile().Groups.Create("pyRevit")
    if hasattr(DB, "SpecTypeId"):   # Revit 2022+
        tipo = DB.SpecTypeId.String.Text
    else:
        tipo = DB.ParameterType.Text
    return grupo.Definitions.Create(DB.ExternalDefinitionCreationOptions(nombre, tipo))


def asegurar_parametro(nombre, bic):
    """Garantiza un parametro de texto de instancia 'nombre' en la categoria."""
    app = doc.Application
    categoria = DB.Category.GetCategory(doc, bic)

    # Ya existe como parametro de proyecto pero no en esta categoria: se agrega
    definicion, binding = buscar_parametro_proyecto(nombre)
    if definicion is not None:
        if not binding.Categories.Contains(categoria):
            binding.Categories.Insert(categoria)
            doc.ParameterBindings.ReInsert(definicion, binding)
            parametros_creados.append("{} → agregado a {}".format(nombre, categoria.Name))
        return

    # No existe: se crea
    original = app.SharedParametersFilename
    try:
        definicion = buscar_en_archivo_compartido(app, nombre)
        origen = "del archivo de parametros compartidos"
        if definicion is None:
            definicion = crear_definicion_temporal(app, nombre)
            origen = "nuevo"
        cats = app.Create.NewCategorySet()
        cats.Insert(categoria)
        insertar_binding(definicion, app.Create.NewInstanceBinding(cats))
        parametros_creados.append("{} → creado ({}) en {}".format(nombre, origen, categoria.Name))
    finally:
        try:
            app.SharedParametersFilename = original or ""
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Creacion de tablas
# ---------------------------------------------------------------------------
def campos_disponibles(defn):
    """Indices de campos programables: por id de parametro y por nombre.
    Se prefieren los de instancia sobre los de tipo."""
    por_id, por_nombre = {}, {}
    orden = (DB.ScheduleFieldType.Instance, DB.ScheduleFieldType.ElementType)
    for tipo in orden:
        for sf in defn.GetSchedulableFields():
            if sf.FieldType == tipo:
                por_id.setdefault(id_val(sf.ParameterId), sf)
                por_nombre.setdefault(sf.GetName(doc), sf)
    return por_id, por_nombre


def buscar_campo(spec, por_id, por_nombre):
    for nombre_bip in spec.get("bip", []):
        sf = por_id.get(bip_id_val(nombre_bip))
        if sf:
            return sf
    for nombre in spec.get("nombres", []):
        sf = por_nombre.get(nombre)
        if sf:
            return sf
    return None


def crear_tabla(cfg):
    vs = DB.ViewSchedule.CreateSchedule(doc, DB.ElementId(cfg["categoria"]))
    vs.Name = nombre_unico(cfg["nombre"])
    defn = vs.Definition
    por_id, por_nombre = campos_disponibles(defn)

    campos = []
    omitidos = []
    for spec in cfg["campos"]:
        sf = buscar_campo(spec, por_id, por_nombre)
        if sf is None and spec.get("crear"):
            asegurar_parametro(spec["nombres"][0], cfg["categoria"])
            doc.Regenerate()
            por_id, por_nombre = campos_disponibles(defn)
            sf = buscar_campo(spec, por_id, por_nombre)
        if sf is None:
            omitidos.append("Campo no disponible, omitido: " +
                            " / ".join(spec.get("nombres", []) + spec.get("bip", [])))
            campos.append(None)
        else:
            campos.append(defn.AddField(sf))

    for campo, spec in zip(campos, cfg["campos"]):
        if campo and spec.get("centrar", True):
            centrar_campo(campo)

    campo_orden = campos[cfg["ordenar_por"]]
    if campo_orden:
        defn.AddSortGroupField(DB.ScheduleSortGroupField(campo_orden.FieldId))
    defn.IsItemized = True

    omitidos.extend(asignar_fases(vs))
    return vs, omitidos


def centrar_campo(campo):
    campo.HorizontalAlignment = DB.ScheduleHorizontalAlignment.Center
    estilo = campo.GetStyle()
    opciones = estilo.GetCellStyleOverrideOptions()
    opciones.VerticalAlignment = True
    estilo.SetCellStyleOverrideOptions(opciones)
    estilo.FontVerticalAlignment = DB.VerticalAlignmentStyle.Middle
    campo.SetStyle(estilo)


def buscar_por_nombre(clase, nombres):
    buscados = [n.lower() for n in nombres]
    elementos = {e.Name.lower(): e for e in DB.FilteredElementCollector(doc).OfClass(clase)}
    for n in buscados:
        if n in elementos:
            return elementos[n]
    return None


def asignar_fases(vs):
    avisos = []
    for bip, clase, nombres in ((DB.BuiltInParameter.VIEW_PHASE, DB.Phase, FASE),
                                (DB.BuiltInParameter.VIEW_PHASE_FILTER, DB.PhaseFilter, FILTRO_FASE)):
        elem = buscar_por_nombre(clase, nombres)
        if elem is None:
            avisos.append("Fase/filtro no encontrado: " + " / ".join(nombres))
        else:
            vs.get_Parameter(bip).Set(elem.Id)
    return avisos


# ---------------------------------------------------------------------------
# 1. Buscar tablas existentes y elegir cuales borrar
# ---------------------------------------------------------------------------
class TablaItem(forms.TemplateListItem):
    @property
    def name(self):
        return "[{}] {}".format(self.etiqueta, self.item.Name)


items = []
for cfg in CONFIG:
    for t in tablas_de_categoria(cfg["categoria"]):
        it = TablaItem(t, checked=True)
        it.etiqueta = cfg["etiqueta"]
        items.append(it)

a_borrar = []
if items:
    a_borrar = forms.SelectFromList.show(
        items,
        title="Tablas de Puertas/Ventanas a ELIMINAR",
        button_name="Eliminar seleccionadas y crear nuevas",
        multiselect=True,
    )
    if a_borrar is None:
        script.exit()
else:
    if not forms.alert("No hay tablas de Puertas/Ventanas. ¿Crear las nuevas igualmente?",
                       yes=True, no=True):
        script.exit()

if any(id_val(t.Id) == id_val(doc.ActiveView.Id) for t in a_borrar):
    forms.alert("Una de las tablas a borrar es la vista activa. Cambia de vista y vuelve a ejecutar.",
                exitscript=True)

ubicaciones = ubicaciones_en_planos(a_borrar)
recolocar = False
if ubicaciones:
    recolocar = forms.alert(
        "{} tabla(s) estan colocadas en planos.\n"
        "¿Colocar las nuevas tablas en las mismas posiciones?".format(len(ubicaciones)),
        yes=True, no=True)

# Agrupar ubicaciones por categoria (sin repetir plano)
cat_de_tabla = {id_val(t.Id): id_val(t.Definition.CategoryId) for t in a_borrar}
ubic_por_cat = {}
for sid, lista in ubicaciones.items():
    destino = ubic_por_cat.setdefault(cat_de_tabla[sid], {})
    for sheet_id, punto in lista:
        destino.setdefault(id_val(sheet_id), (sheet_id, punto))

# ---------------------------------------------------------------------------
# 2. Borrar y crear (una sola transaccion: Ctrl+Z lo deshace todo)
# ---------------------------------------------------------------------------
nombres_borrados = [t.Name for t in a_borrar]
with revit.Transaction("Recrear tablas de Puertas y Ventanas"):
    for t in a_borrar:
        doc.Delete(t.Id)

    creadas = []
    for cfg in CONFIG:
        vs, omitidos = crear_tabla(cfg)
        colocadas = 0
        if recolocar:
            cat_val = id_val(DB.ElementId(cfg["categoria"]))
            for sheet_id, punto in ubic_por_cat.get(cat_val, {}).values():
                DB.ScheduleSheetInstance.Create(doc, sheet_id, vs.Id, punto)
                colocadas += 1
        creadas.append((vs, omitidos, colocadas))

# ---------------------------------------------------------------------------
# 3. Informe
# ---------------------------------------------------------------------------
output.print_md("## Tablas eliminadas: {}".format(len(nombres_borrados)))
for n in nombres_borrados:
    output.print_md("- {}".format(n))

output.print_md("## Tablas creadas")
for vs, omitidos, colocadas in creadas:
    output.print_md("- **{}** {} — colocada en {} plano(s)".format(
        vs.Name, output.linkify(vs.Id), colocadas))
    for o in omitidos:
        output.print_md("    - ⚠ {}".format(o))

if parametros_creados:
    output.print_md("## Parámetros de proyecto")
    for p in parametros_creados:
        output.print_md("- {}".format(p))
