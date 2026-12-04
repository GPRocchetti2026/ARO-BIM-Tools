# -*- coding: utf-8 -*-
"""Actualiza el bloque de textos PROJECT INFORMATION a partir de la
direccion: jurisdiccion (Census), zonificacion (GIS del condado o ciudad) y
codigos aplicables segun el estado. El resto de los campos se editan en la
ventana antes de aplicar."""

__title__ = "Project\nInfo"

from pyrevit import revit, DB, forms, script
import project_info as pi

doc = revit.doc

CLAVES = [c for c, _ in pi.CAMPOS]

bloques = pi.buscar_bloques(doc)
if not bloques:
    # Diagnostico: como estan hechos los textos que deberian ser el bloque
    output = script.get_output()
    output.print_md(u"### No encontré el bloque PROJECT INFORMATION")
    buscados = (u"JURISDICTION", u"ZONING", u"OCCUPANCY", u"AREA OF PROJECT")
    hallados = 0
    for n in DB.FilteredElementCollector(doc).OfClass(DB.TextNote):
        if any(b in n.Text.upper() for b in buscados):
            hallados += 1
            vista = doc.GetElement(n.OwnerViewId)
            grupo = doc.GetElement(n.GroupId) if n.GroupId != DB.ElementId.InvalidElementId else None
            output.print_md(u"**Texto en vista:** {} ({}){}".format(
                vista.Name, vista.ViewType,
                u" - en grupo: " + grupo.Name if grupo else u""))
            output.print_code(repr(n.Text))
    if not hallados:
        output.print_md(u"No hay ningún **TextNote** con JURISDICTION / ZONING / "
                        u"OCCUPANCY en el modelo. Los textos deben estar dentro de "
                        u"una familia (cajetín, anotación genérica, detail item) "
                        u"o en un modelo vinculado.")
    script.exit()

actuales = bloques[0].actuales()


class Ventana(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, script.get_bundle_file("ui.xaml"))
        self.aplicado = False
        self.condado = None
        self.direccion.Text = doc.ProjectInformation.Address or ""
        for clave in CLAVES:
            caja = getattr(self, clave)
            caja.Text = u"\n".join(actuales.get(clave, []))
            caja.IsEnabled = any(clave in b.lineas for b in bloques)

    def _estado(self, texto):
        self.estado.Text = texto

    def buscar(self, sender, args):
        direccion = self.direccion.Text.strip()
        if not direccion:
            return
        self._estado(u"Buscando...")
        try:
            ubic = pi.geocodificar(direccion)
        except Exception as e:
            self._estado(u"Error al consultar el Census: {}".format(e))
            return
        if not ubic:
            self._estado(u"El Census no encontró esa dirección. Revisa que "
                         u"tenga ciudad, estado y código postal.")
            return

        self.direccion.Text = ubic["direccion"]
        self.jurisdiccion.Text = ubic["jurisdiccion"]
        if ubic["condado"]:
            self.condado = ubic["condado"]
            self.cambiar_condado.IsEnabled = True
            self.cambiar_condado.Content = (u"Cambiar el county en las notas "
                                            u"a {}").format(ubic["condado"].upper())
        cods = pi.codigos(ubic["estado"])
        if cods:
            self.codigos.Text = u"\n".join(cods)

        zona, fuente = pi.zonificacion(ubic)
        if zona:
            self.zoning.Text = zona
            nota_zona = u"Zoning: {} (fuente: {}).".format(zona, fuente)
        else:
            nota_zona = (u"Zoning: no tengo fuente para {} / {}; "
                         u"complétalo a mano.").format(
                             ubic["jurisdiccion"].title(), ubic["condado"])
        self._estado(u"{} - {}. {}".format(
            ubic["jurisdiccion"].title(), ubic["condado"], nota_zona))

    def aplicar(self, sender, args):
        self.aplicado = True
        self.Close()


ventana = Ventana()
ventana.ShowDialog()
if not ventana.aplicado:
    script.exit()

nuevos = {}
for clave in CLAVES:
    caja = getattr(ventana, clave)
    if caja.IsEnabled:
        lineas = [l.strip().upper() for l in caja.Text.splitlines()]
        lineas = [l for l in lineas if l]
        if clave != "codigos" and lineas:
            lineas = [u" ".join(lineas)]
        nuevos[clave] = lineas

with revit.Transaction("Project Information"):
    direccion = ventana.direccion.Text.strip()
    if direccion:
        doc.ProjectInformation.Address = direccion
    for bloque in bloques:
        bloque.escribir(nuevos)
    cambios_condado = 0
    if ventana.condado and ventana.cambiar_condado.IsChecked:
        cambios_condado = pi.reemplazar_condado(doc, ventana.condado)

mensaje = u"Project Information actualizado."
if cambios_condado:
    mensaje += u"\nCounty cambiado en {} lugar(es) de las notas.".format(
        cambios_condado)
forms.alert(mensaje, title="Project Info")
