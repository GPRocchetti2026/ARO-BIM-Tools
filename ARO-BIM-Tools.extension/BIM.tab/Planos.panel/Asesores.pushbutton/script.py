# -*- coding: utf-8 -*-
"""Lee el PDF de un asesor y crea / actualiza sus hojas en la sheet list
(placeholder sheets). Antes de aplicar muestra una tabla editable."""
__title__ = "Importar\nAsesor"
__doc__ = "Lee número y nombre de hoja del PDF de un asesor y actualiza la sheet list."

import io
import re

import clr
clr.AddReference('System.Data')
from System import Int64
from System.Data import DataTable

from pyrevit import revit, DB, forms, script

import sheetdetect

doc = revit.doc
output = script.get_output()

ESTADO_NUEVA = u'Nueva'
ESTADO_RENOMBRA = u'Cambia nombre'
ESTADO_IGUAL = u'Sin cambios'
ESTADO_REAL = u'Ya es hoja real: se salta'
ESTADO_FALTA = u'Ya no está en el PDF'

XAML = u'''
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Importar hojas de asesor" Width="1100" Height="640"
        WindowStartupLocation="CenterScreen" ShowInTaskbar="False">
  <DockPanel Margin="12">
    <TextBlock x:Name="header" DockPanel.Dock="Top" TextWrapping="Wrap" Margin="0,0,0,8"/>
    <StackPanel DockPanel.Dock="Bottom" Orientation="Horizontal" HorizontalAlignment="Right" Margin="0,10,0,0">
      <Button x:Name="ok_btn" Content="Aplicar cambios" Width="140" Height="28" Margin="0,0,8,0" IsDefault="True"/>
      <Button x:Name="cancel_btn" Content="Cancelar" Width="100" Height="28" IsCancel="True"/>
    </StackPanel>
    <DataGrid x:Name="grid" AutoGenerateColumns="False" CanUserAddRows="False"
              CanUserDeleteRows="False" HeadersVisibility="Column" SelectionUnit="Cell"
              GridLinesVisibility="Horizontal" RowHeight="24">
      <DataGrid.Columns>
        <DataGridCheckBoxColumn Header="Aplicar" Binding="{Binding Aplicar, UpdateSourceTrigger=PropertyChanged}" Width="60"/>
        <DataGridTextColumn Header="Pág." Binding="{Binding Pagina}" IsReadOnly="True" Width="45"/>
        <DataGridTextColumn Header="Número" Binding="{Binding Numero}" Width="90"/>
        <DataGridTextColumn Header="Nombre" Binding="{Binding Nombre}" Width="320"/>
        <DataGridTextColumn Header="Estado" Binding="{Binding Estado}" IsReadOnly="True" Width="150"/>
        <DataGridTextColumn Header="Revisar" Binding="{Binding Revisar}" IsReadOnly="True" Width="*">
          <DataGridTextColumn.ElementStyle>
            <Style TargetType="TextBlock">
              <Setter Property="Foreground" Value="#C0504D"/>
              <Setter Property="TextWrapping" Value="Wrap"/>
            </Style>
          </DataGridTextColumn.ElementStyle>
        </DataGridTextColumn>
      </DataGrid.Columns>
    </DataGrid>
  </DockPanel>
</Window>
'''


class ReviewWindow(forms.WPFWindow):
    def __init__(self, table, header):
        forms.WPFWindow.__init__(self, XAML, literal_string=True)
        self.accepted = False
        self.header.Text = header
        self.grid.ItemsSource = table.DefaultView
        self.ok_btn.Click += self.on_ok
        self.cancel_btn.Click += self.on_cancel

    def on_ok(self, sender, args):
        self.grid.CommitEdit()
        self.grid.CommitEdit()
        self.accepted = True
        self.Close()

    def on_cancel(self, sender, args):
        self.Close()


def prefijo(numero):
    m = re.match(r'^[A-Za-z]+', numero or u'')
    return m.group(0).upper() if m else u''


def leer_csv(path):
    with io.open(path, 'rb') as f:
        raw = f.read()
    for enc in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            pass
    lineas = [l for l in text.splitlines() if l.strip()]
    if not lineas:
        return []
    delim = u'\t' if u'\t' in lineas[0] else (u';' if u';' in lineas[0] else u',')
    hojas = []
    for i, linea in enumerate(lineas):
        partes = linea.split(delim, 1)
        if len(partes) < 2:
            continue
        num, nombre = partes[0].strip().strip('"'), partes[1].strip().strip('"')
        if num and re.search(r'\d', num):
            hojas.append(sheetdetect.Sheet(i + 1, num, nombre, 'csv'))
    return hojas


def hojas_del_modelo():
    hojas = DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet).ToElements()
    placeholders = dict((s.SheetNumber, s) for s in hojas if s.IsPlaceholder)
    reales = set(s.SheetNumber for s in hojas if not s.IsPlaceholder)
    return placeholders, reales


# --- 1. Elegir y leer el archivo ---------------------------------------------
path = forms.pick_file(files_filter=u'PDF o CSV del asesor|*.pdf;*.csv',
                       title=u'Elegí el PDF del asesor')
if not path:
    script.exit()

if path.lower().endswith('.csv'):
    detectadas = leer_csv(path)
else:
    output.print_md(u'Leyendo **{}** ...'.format(path))
    try:
        detectadas = sheetdetect.detect(path)
    except Exception as ex:
        forms.alert(u'No pude leer el PDF:\n{}'.format(ex), exitscript=True)
    output.close()

if not detectadas:
    forms.alert(u'No encontré hojas en el archivo.', exitscript=True)

# --- 2. Armar la tabla de revisión ------------------------------------------
placeholders, reales = hojas_del_modelo()

table = DataTable('hojas')
for col, typ in (('Aplicar', bool), ('Pagina', str), ('Numero', str), ('Nombre', str),
                 ('Estado', str), ('Revisar', str), ('Id', str)):
    table.Columns.Add(col, clr.GetClrType(typ))


def agregar(aplicar, pagina, numero, nombre, estado, revisar, elem_id=u''):
    row = table.NewRow()
    row['Aplicar'] = aplicar
    row['Pagina'] = pagina
    row['Numero'] = numero
    row['Nombre'] = nombre
    row['Estado'] = estado
    row['Revisar'] = revisar
    row['Id'] = elem_id
    table.Rows.Add(row)


numeros_pdf = set()
for h in detectadas:
    numeros_pdf.add(h.number)
    nota = h.note
    if h.source == u'varios títulos':
        nota = u'Nombre armado de varios títulos: ' + nota
    if h.number in reales:
        estado, aplicar = ESTADO_REAL, False
    elif h.number in placeholders:
        igual = placeholders[h.number].Name == h.name
        estado, aplicar = (ESTADO_IGUAL, False) if igual else (ESTADO_RENOMBRA, True)
    else:
        estado, aplicar = ESTADO_NUEVA, bool(h.number and h.name)
    agregar(aplicar, str(h.page), h.number, h.name, estado, nota)

# Placeholders del mismo asesor (mismos prefijos) que ya no vienen en el PDF
prefijos = set(prefijo(n) for n in numeros_pdf if prefijo(n))
for num in sorted(placeholders):
    if prefijo(num) in prefijos and num not in numeros_pdf:
        s = placeholders[num]
        agregar(False, u'-', num, s.Name, ESTADO_FALTA,
                u'Marcá "Aplicar" para BORRARLA de la sheet list', str(s.Id.Value))

header = (u'{}\n{} hojas leídas. Revisá los nombres (doble clic para editar) y marcá '
          u'"Aplicar" en las filas que quieras cargar. Las filas en rojo conviene revisarlas.'
          ).format(path, len(detectadas))

win = ReviewWindow(table, header)
win.ShowDialog()
if not win.accepted:
    script.exit()

# --- 3. Aplicar ---------------------------------------------------------------
placeholders, reales = hojas_del_modelo()
creadas, renombradas, borradas, saltadas = [], [], [], []
usados = set()

with revit.Transaction(u'Importar hojas de asesor'):
    for row in table.Rows:
        if not row['Aplicar']:
            continue
        numero = (row['Numero'] or u'').strip()
        nombre = (row['Nombre'] or u'').strip()
        if row['Estado'] == ESTADO_FALTA:
            doc.Delete(DB.ElementId(Int64(int(row['Id']))))
            borradas.append(numero)
            continue
        if not numero or not nombre:
            saltadas.append(u'{} (falta número o nombre)'.format(numero or u'?'))
            continue
        if numero in usados:
            saltadas.append(u'{} (repetido)'.format(numero))
            continue
        usados.add(numero)
        if numero in reales:
            saltadas.append(u'{} (ya existe como hoja real)'.format(numero))
        elif numero in placeholders:
            if placeholders[numero].Name != nombre:
                placeholders[numero].Name = nombre
                renombradas.append(numero)
        else:
            hoja = DB.ViewSheet.CreatePlaceholder(doc)
            hoja.SheetNumber = numero
            hoja.Name = nombre
            creadas.append(numero)

msg = u'Listo.\n\nNuevas: {}\nRenombradas: {}\nBorradas: {}'.format(
    len(creadas), len(renombradas), len(borradas))
if saltadas:
    msg += u'\n\nSe saltaron:\n' + u'\n'.join(saltadas)
forms.alert(msg)
