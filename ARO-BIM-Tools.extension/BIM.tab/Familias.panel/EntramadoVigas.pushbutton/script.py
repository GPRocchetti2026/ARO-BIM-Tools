# -*- coding: utf-8 -*-
"""Genera la familia parametrica "Entramado de vigas de cielorraso".

Modelo generico SIN HOST, origen en el CENTRO del entramado.
- Principales: paralelas a X (Largo), repartidas en Y (Ancho).
- Secundarias: paralelas a Y (Ancho), repartidas en X (Largo).
- Ambas direcciones con la misma cara inferior (encastre); todas las vigas
  forman UNA combinacion de geometria (cruces limpios, sin aristas).
No usa matrices: hay N_MAX vigas por direccion; las formulas reparten las
que pide la cantidad y apilan las sobrantes exactamente sobre la primera.
Como todas forman un solo solido, las sobrantes no se ven ni suman volumen.

Al final la flexiona sola con varios juegos de valores y mide cada viga
contra la posicion esperada antes de guardarla.
"""

import os
from pyrevit import revit, DB, forms, script

output = script.get_output()

# registro de pasos: si Revit se cae, este archivo dice hasta donde llego
LOG = os.path.join(os.environ.get("TEMP", "C:\\Temp"), "EntramadoVigas_log.txt")


def log(msg, nuevo=False):
    import datetime
    import io
    try:
        with io.open(LOG, "w" if nuevo else "a", encoding="utf-8") as f:
            f.write(u"%s  %s\n" % (datetime.datetime.now().strftime("%H:%M:%S"),
                                   msg))
            f.flush()
    except Exception:
        pass
app = __revit__.Application  # noqa: F821  (lo inyecta pyRevit)

# ------------------------------------------------------------------ ajustes
N_MAX = 12
MM = 1.0 / 304.8
TOL_MM = 0.5

TEMPLATES = [
    r"Spanish\Modelo genérico métrico.rft",
    r"English\Metric Generic Model.rft",
]

# nombres de parametros
P_LARGO = u"Largo"
P_ANCHO = u"Ancho"
P_CP = u"Cantidad principales"
P_CS = u"Cantidad secundarias"
P_BP = u"Borde principales"
P_BS = u"Borde secundarias"
P_ALT = u"Altura inferior"
P_MAT = u"Material vigas"
P_B = u"Sección ancho"
P_H = u"Sección alto"
P_ML = u"Medio largo"
P_MA = u"Medio ancho"
P_ALTSUP = u"Altura superior"
P_SEPP = u"Sep principales"
P_SEPS = u"Sep secundarias"


def ppos(k):
    return u"P%02d Pos" % k



def spos(k):
    return u"S%02d Pos" % k



# valores por defecto (mm / enteros)
DEFAULTS = {
    P_LARGO: 4000.0, P_ANCHO: 3000.0, P_CP: 4, P_CS: 5,
    P_BP: 300.0, P_BS: 300.0, P_ALT: 2600.0, P_B: 75.0, P_H: 150.0,
}
TIPOS = [(u"75 x 150 mm", 75.0, 150.0),
         (u"50 x 100 mm", 50.0, 100.0),
         (u"100 x 200 mm", 100.0, 200.0)]

# casos de flexion: cada uno pisa valores de DEFAULTS
CASOS = [
    {},
    {P_LARGO: 6000.0, P_ANCHO: 2500.0, P_CP: 1, P_CS: 12, P_BP: 0.0,
     P_BS: 150.0, P_ALT: 2400.0},
    {P_LARGO: 2000.0, P_ANCHO: 5000.0, P_CP: 12, P_CS: 1, P_BP: 200.0,
     P_BS: 0.0, P_ALT: 3000.0},
    {P_LARGO: 3500.0, P_ANCHO: 3500.0, P_CP: 2, P_CS: 2, P_BP: 500.0,
     P_BS: 500.0, P_ALT: 2700.0, P_B: 100.0, P_H: 200.0},
    {P_LARGO: 8000.0, P_ANCHO: 6000.0, P_CP: 7, P_CS: 10, P_BP: 400.0,
     P_BS: 600.0, P_B: 50.0, P_H: 100.0},
    {},
]


# ------------------------------------------------------------ calculo puro
def posiciones(total, borde, b, n):
    """Distancia desde el borde minimo a la cara LEJANA de cada viga (mm).
    Replica exactamente las formulas que se escriben en la familia."""
    sep = (total - 2.0 * borde - b) / (n - 1) if n > 1 else 0.0
    p1 = total / 2.0 + b / 2.0 if n == 1 else borde + b
    res = [p1]
    for k in range(2, N_MAX + 1):
        res.append(p1 if n < k else borde + b + (k - 1) * sep)
    return res


# ---------------------------------------------------------- fallas/avisos
class Recolector(DB.IFailuresPreprocessor):
    def __init__(self):
        self.msgs = []

    def PreprocessFailures(self, fa):
        error = False
        for f in fa.GetFailureMessages():
            sev = f.GetSeverity()
            self.msgs.append(u"%s: %s" % (sev, f.GetDescriptionText()))
            if sev == DB.FailureSeverity.Warning:
                fa.DeleteWarning(f)
            else:
                error = True
        if error:
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def transaccion(fdoc, nombre):
    t = DB.Transaction(fdoc, nombre)
    rec = Recolector()
    opts = t.GetFailureHandlingOptions()
    opts.SetFailuresPreprocessor(rec)
    opts.SetClearAfterRollback(True)
    t.SetFailureHandlingOptions(opts)
    return t, rec


class OpcionesCarga(DB.IFamilyLoadOptions):
    def OnFamilyFound(self, familyInUse, overwriteParameterValues):
        try:
            overwriteParameterValues.Value = True
        except Exception:
            pass
        return True

    def OnSharedFamilyFound(self, sharedFamily, familyInUse, source,
                            overwriteParameterValues):
        try:
            source.Value = DB.FamilySource.Family
            overwriteParameterValues.Value = True
        except Exception:
            pass
        return True


# ------------------------------------------------------------- utilidades
def buscar_plantilla():
    raices = [app.FamilyTemplatePath,
              r"C:\ProgramData\Autodesk\RVT 2026\Family Templates"]
    for raiz in raices:
        if not raiz:
            continue
        for rel in TEMPLATES:
            for cand in (os.path.join(raiz, rel),
                         os.path.join(raiz, os.path.basename(rel))):
                if os.path.exists(cand):
                    return cand
    return None


def grupo_otros():
    try:
        return DB.ForgeTypeId("")
    except Exception:
        return DB.GroupTypeId.Data


class Constructor(object):
    def __init__(self, fdoc):
        self.doc = fdoc
        self.fm = fdoc.FamilyManager
        self.fc = fdoc.FamilyCreate
        self.p = {}
        self.vigas_p = []   # extrusiones principales (k = 1..N)
        self.vigas_s = []

    # ---- parametros
    def param(self, nombre, grupo, spec, instancia):
        try:
            fp = self.fm.AddParameter(nombre, grupo, spec, instancia)
        except Exception:
            fp = self.fm.AddParameter(nombre, DB.GroupTypeId.Data, spec,
                                      instancia)
        self.p[nombre] = fp
        return fp

    def set_len(self, nombre, mm):
        self.fm.Set(self.p[nombre], mm * MM)

    def set_int(self, nombre, v):
        self.fm.Set(self.p[nombre], int(v))

    def aplicar(self, vals):
        for nombre, v in vals.items():
            if nombre in (P_CP, P_CS):
                self.set_int(nombre, v)
            else:
                self.set_len(nombre, v)

    # ---- geometria auxiliar
    def vista_y_nivel(self):
        vista = None
        for v in DB.FilteredElementCollector(self.doc).OfClass(DB.ViewPlan):
            if not v.IsTemplate and v.ViewType == DB.ViewType.FloorPlan:
                vista = v
                break
        nivel = DB.FilteredElementCollector(self.doc).OfClass(
            DB.Level).FirstElement()
        return vista, nivel

    def planos_centro(self):
        cx = cy = None
        for rp in DB.FilteredElementCollector(self.doc).OfClass(
                DB.ReferencePlane):
            pl = rp.GetPlane()
            n = pl.Normal
            dist = abs(pl.Origin.DotProduct(n))
            if dist > 1e-6:
                continue
            if abs(abs(n.X) - 1) < 1e-6 and abs(n.Z) < 1e-6:
                cx = rp       # plano x = 0 (izquierda/derecha)
            elif abs(abs(n.Y) - 1) < 1e-6 and abs(n.Z) < 1e-6:
                cy = rp       # plano y = 0 (frente/fondo)
        return cx, cy

    def plano_x(self, x_mm, nombre):
        x = x_mm * MM
        rp = self.fc.NewReferencePlane(DB.XYZ(x, -30, 0), DB.XYZ(x, 30, 0),
                                       DB.XYZ.BasisZ, self.vista)
        rp.Name = nombre
        return rp

    def plano_y(self, y_mm, nombre):
        y = y_mm * MM
        rp = self.fc.NewReferencePlane(DB.XYZ(-30, y, 0), DB.XYZ(30, y, 0),
                                       DB.XYZ.BasisZ, self.vista)
        rp.Name = nombre
        return rp

    def cota(self, rp1, rp2, etiqueta, offset_mm):
        """Cota entre dos planos paralelos, etiquetada con un parametro."""
        n = rp1.GetPlane().Normal
        o1 = rp1.GetPlane().Origin
        o2 = rp2.GetPlane().Origin
        off = offset_mm * MM
        if abs(n.X) > 0.5:   # planos verticales en planta -> cota horizontal
            linea = DB.Line.CreateBound(DB.XYZ(o1.X, off, 0),
                                        DB.XYZ(o2.X, off, 0))
        else:
            linea = DB.Line.CreateBound(DB.XYZ(off, o1.Y, 0),
                                        DB.XYZ(off, o2.Y, 0))
        ra = DB.ReferenceArray()
        ra.Append(rp1.GetReference())
        ra.Append(rp2.GetReference())
        d = self.fc.NewDimension(self.vista, linea, ra)
        d.FamilyLabel = self.p[etiqueta]
        return d

    def caras(self, extr):
        opts = DB.Options()
        opts.ComputeReferences = True
        opts.IncludeNonVisibleObjects = True
        res = []
        for g in extr.get_Geometry(opts):
            if isinstance(g, DB.Solid) and g.Volume > 0:
                for f in g.Faces:
                    if isinstance(f, DB.PlanarFace):
                        res.append(f)
        return res

    def alinear(self, extr, pares):
        """pares: lista de (vector normal de la cara, plano de referencia)."""
        caras = self.caras(extr)
        for normal, rp in pares:
            cara = None
            for f in caras:
                if f.FaceNormal.IsAlmostEqualTo(normal):
                    cara = f
                    break
            if cara is None:
                raise Exception(u"No encontré la cara %s" % normal)
            al = self.fc.NewAlignment(self.vista, rp.GetReference(),
                                      cara.Reference)
            if not al.IsLocked:
                al.IsLocked = True

    def caja(self, x0, x1, y0, y1, alto):
        pts = [DB.XYZ(x0 * MM, y0 * MM, 0), DB.XYZ(x1 * MM, y0 * MM, 0),
               DB.XYZ(x1 * MM, y1 * MM, 0), DB.XYZ(x0 * MM, y1 * MM, 0)]
        ca = DB.CurveArray()
        for i in range(4):
            ca.Append(DB.Line.CreateBound(pts[i], pts[(i + 1) % 4]))
        perfil = DB.CurveArrArray()
        perfil.Append(ca)
        return self.fc.NewExtrusion(True, perfil, self.sketch, alto * MM)

    def asociar(self, extr, mat):
        fm = self.fm
        # primero el final (queda arriba del inicio actual), despues el inicio
        fm.AssociateElementParameterToFamilyParameter(
            extr.get_Parameter(DB.BuiltInParameter.EXTRUSION_END_PARAM),
            self.p[P_ALTSUP])
        fm.AssociateElementParameterToFamilyParameter(
            extr.get_Parameter(DB.BuiltInParameter.EXTRUSION_START_PARAM),
            self.p[P_ALT])
        fm.AssociateElementParameterToFamilyParameter(
            extr.get_Parameter(DB.BuiltInParameter.MATERIAL_ID_PARAM),
            self.p[mat])

    # ---- construccion completa
    def construir(self):
        doc, fm = self.doc, self.fm
        self.vista, nivel = self.vista_y_nivel()
        if self.vista is None:
            raise Exception(u"La plantilla no tiene vista de planta.")
        if nivel is not None:
            self.sketch = DB.SketchPlane.Create(doc, nivel.Id)
        else:
            self.sketch = DB.SketchPlane.Create(
                doc, DB.Plane.CreateByNormalAndOrigin(DB.XYZ.BasisZ,
                                                      DB.XYZ.Zero))
        cx, cy = self.planos_centro()
        if cx is None or cy is None:
            raise Exception(u"No encontré los planos de referencia de centro.")

        # tipo inicial
        if fm.Types.Size == 0:
            tipo0 = fm.NewType(TIPOS[0][0])
        else:
            fm.RenameCurrentType(TIPOS[0][0])
            tipo0 = fm.CurrentType

        G, S = DB.GroupTypeId, DB.SpecTypeId
        otros = grupo_otros()
        L = S.Length
        I = S.Int.Integer
        self.param(P_LARGO, G.Geometry, L, True)
        self.param(P_ANCHO, G.Geometry, L, True)
        self.param(P_CP, G.Geometry, I, True)
        self.param(P_CS, G.Geometry, I, True)
        self.param(P_BP, G.Geometry, L, True)
        self.param(P_BS, G.Geometry, L, True)
        self.param(P_ALT, G.Constraints, L, True)
        self.param(P_MAT, G.Materials, S.Reference.Material, True)
        self.param(P_B, G.Geometry, L, False)
        self.param(P_H, G.Geometry, L, False)
        for n in (P_ML, P_MA, P_ALTSUP, P_SEPP, P_SEPS):
            self.param(n, otros, L, True)
        for k in range(1, N_MAX + 1):
            self.param(ppos(k), otros, L, True)
        for k in range(1, N_MAX + 1):
            self.param(spos(k), otros, L, True)

        # valores de construccion: todas las vigas visibles y separadas
        v = dict(DEFAULTS)
        v[P_CP] = N_MAX
        v[P_CS] = N_MAX
        self.aplicar(v)
        Lg, An, b, h = v[P_LARGO], v[P_ANCHO], v[P_B], v[P_H]
        pp = posiciones(An, v[P_BP], b, N_MAX)
        ps = posiciones(Lg, v[P_BS], b, N_MAX)
        self.set_len(P_ML, Lg / 2.0)
        self.set_len(P_MA, An / 2.0)
        self.set_len(P_ALTSUP, v[P_ALT] + h)
        for k in range(1, N_MAX + 1):
            self.set_len(ppos(k), pp[k - 1])
            self.set_len(spos(k), ps[k - 1])

        # material por defecto
        mat_id = DB.Material.Create(doc, u"Madera - Vigas decorativas")
        mat = doc.GetElement(mat_id)
        mat.Color = DB.Color(150, 105, 60)
        fm.Set(self.p[P_MAT], mat_id)

        # planos de borde
        xmin = self.plano_x(-Lg / 2.0, u"Borde X-")
        xmax = self.plano_x(Lg / 2.0, u"Borde X+")
        ymin = self.plano_y(-An / 2.0, u"Borde Y-")
        ymax = self.plano_y(An / 2.0, u"Borde Y+")
        doc.Regenerate()
        off_x = An / 2.0 + 400
        off_y = Lg / 2.0 + 400
        self.cota(cx, xmin, P_ML, off_x)
        self.cota(cx, xmax, P_ML, off_x)
        self.cota(cy, ymin, P_MA, off_y)
        self.cota(cy, ymax, P_MA, off_y)

        # planos de cada viga (cara lejana medida desde el borde minimo)
        planos_p, planos_s = [], []
        for k in range(1, N_MAX + 1):
            lej = self.plano_y(-An / 2.0 + pp[k - 1], u"P%02d lejana" % k)
            cer = self.plano_y(-An / 2.0 + pp[k - 1] - b, u"P%02d cercana" % k)
            planos_p.append((cer, lej))
            lej = self.plano_x(-Lg / 2.0 + ps[k - 1], u"S%02d lejana" % k)
            cer = self.plano_x(-Lg / 2.0 + ps[k - 1] - b, u"S%02d cercana" % k)
            planos_s.append((cer, lej))
        self.planos_p, self.planos_s = planos_p, planos_s
        log(u"planos de vigas creados")
        doc.Regenerate()
        for k in range(1, N_MAX + 1):
            cer, lej = planos_p[k - 1]
            self.cota(ymin, lej, ppos(k), off_y + 250 + 150 * k)
            self.cota(lej, cer, P_B, -off_y - 250)
            cer, lej = planos_s[k - 1]
            self.cota(xmin, lej, spos(k), off_x + 250 + 150 * k)
            self.cota(lej, cer, P_B, -off_x - 250)
        doc.Regenerate()

        log(u"cotas creadas")
        # extrusiones
        X, Y = DB.XYZ.BasisX, DB.XYZ.BasisY
        for k in range(1, N_MAX + 1):
            cer, lej = planos_p[k - 1]
            y1 = -An / 2.0 + pp[k - 1]
            e = self.caja(-Lg / 2.0, Lg / 2.0, y1 - b, y1, h)
            self.vigas_p.append(e)
            cer2, lej2 = planos_s[k - 1]
            x1 = -Lg / 2.0 + ps[k - 1]
            e2 = self.caja(x1 - b, x1, -An / 2.0, An / 2.0, h)
            self.vigas_s.append(e2)
        doc.Regenerate()
        for k in range(1, N_MAX + 1):
            cer, lej = planos_p[k - 1]
            self.alinear(self.vigas_p[k - 1],
                         [(X.Negate(), xmin), (X, xmax),
                          (Y.Negate(), cer), (Y, lej)])
            cer, lej = planos_s[k - 1]
            self.alinear(self.vigas_s[k - 1],
                         [(Y.Negate(), ymin), (Y, ymax),
                          (X.Negate(), cer), (X, lej)])
        doc.Regenerate()
        for k in range(1, N_MAX + 1):
            self.asociar(self.vigas_p[k - 1], P_MAT)
            self.asociar(self.vigas_s[k - 1], P_MAT)
        doc.Regenerate()
        log(u"extrusiones alineadas y asociadas")

        # formulas
        fm.SetFormula(self.p[P_ML], u"%s / 2" % P_LARGO)
        fm.SetFormula(self.p[P_MA], u"%s / 2" % P_ANCHO)
        fm.SetFormula(self.p[P_ALTSUP], u"%s + %s" % (P_ALT, P_H))
        for (sep, n, tot, bor) in ((P_SEPP, P_CP, P_ANCHO, P_BP),
                                   (P_SEPS, P_CS, P_LARGO, P_BS)):
            fm.SetFormula(self.p[sep],
                          u"if(%s > 1, (%s - 2 * %s - %s) / (%s - 1), 0 mm)"
                          % (n, tot, bor, P_B, n))
        for (fpos, n, med, bor, sep) in (
                (ppos, P_CP, P_MA, P_BP, P_SEPP),
                (spos, P_CS, P_ML, P_BS, P_SEPS)):
            fm.SetFormula(self.p[fpos(1)],
                          u"if(%s = 1, %s + %s / 2, %s + %s)"
                          % (n, med, P_B, bor, P_B))
            for k in range(2, N_MAX + 1):
                fm.SetFormula(self.p[fpos(k)],
                              u"if(%s < %d, %s, %s + %s + %d * %s)"
                              % (n, k, fpos(1), bor, P_B, k - 1, sep))
        doc.Regenerate()

        log(u"fórmulas cargadas")

        # union: UNA sola combinacion de geometria con las 24 vigas
        # (equivale a "Unir geometria" del Editor de Familias). Las vigas
        # ocultas quedan apiladas sobre la primera, asi que no alteran la
        # forma de la union.
        self.combinacion = None
        self.error_union = u""
        arr = DB.CombinableElementArray()
        for e in self.vigas_p + self.vigas_s:
            arr.Append(e)
        try:
            self.combinacion = doc.CombineElements(arr)
        except Exception as ex:
            self.error_union = u"%s" % ex
        doc.Regenerate()
        log(u"combinación: %s %s" % (self.combinacion is not None,
                                     self.error_union))

        # tipos y valores por defecto
        self.aplicar(DEFAULTS)
        for nombre, bb, hh in TIPOS[1:]:
            fm.NewType(nombre)
            self.set_len(P_B, bb)
            self.set_len(P_H, hh)
        fm.CurrentType = tipo0
        self.tipo0 = tipo0
        doc.Regenerate()

    # ---- verificacion
    def volumen(self, elem):
        v = 0.0
        geo = elem.get_Geometry(DB.Options())
        if geo is None:
            return 0.0
        for g in geo:
            if isinstance(g, DB.Solid):
                v += g.Volume
        return v / (MM ** 3)

    def cruces_sin_unir(self, vals):
        """Volumen de la combinacion vs. union ideal, expresado en
        'cruces' (b*b*h). 0 = todos los cruces fusionados en un solido."""
        Lg, An = vals[P_LARGO], vals[P_ANCHO]
        b, h = vals[P_B], vals[P_H]
        cp, cs = int(vals[P_CP]), int(vals[P_CS])
        real = self.volumen(self.combinacion)
        ideal = b * h * (cp * Lg + cs * An - cp * cs * b)
        return (real - ideal) / (b * b * h)

    def medir(self, vals):
        """Compara cada viga visible con la posicion esperada. Devuelve
        lista de errores (texto)."""
        errores = []
        Lg, An = vals[P_LARGO], vals[P_ANCHO]
        b, h, alt = vals[P_B], vals[P_H], vals[P_ALT]
        cp, cs = int(vals[P_CP]), int(vals[P_CS])
        pp = posiciones(An, vals[P_BP], b, cp)
        ps = posiciones(Lg, vals[P_BS], b, cs)
        for nom, vigas, cant, pos in (("P", self.vigas_p, cp, pp),
                                      ("S", self.vigas_s, cs, ps)):
            for k in range(1, N_MAX + 1):
                e = vigas[k - 1]
                # posicion: planos que gobiernan las caras (todas las vigas,
                # incluso las ocultas, que deben quedar sobre la primera)
                if nom == "P":
                    cer, lej = self.planos_p[k - 1]
                    real = (cer.GetPlane().Origin.Y / MM,
                            lej.GetPlane().Origin.Y / MM)
                    base = -An / 2.0
                else:
                    cer, lej = self.planos_s[k - 1]
                    real = (cer.GetPlane().Origin.X / MM,
                            lej.GetPlane().Origin.X / MM)
                    base = -Lg / 2.0
                esp = (base + pos[k - 1] - b, base + pos[k - 1])
                # altura: parametros de la extrusion
                z0 = e.get_Parameter(
                    DB.BuiltInParameter.EXTRUSION_START_PARAM).AsDouble() / MM
                z1 = e.get_Parameter(
                    DB.BuiltInParameter.EXTRUSION_END_PARAM).AsDouble() / MM
                dif = max(abs(real[0] - esp[0]), abs(real[1] - esp[1]),
                          abs(z0 - alt), abs(z1 - alt - h))
                if dif > TOL_MM:
                    errores.append(u"%s%02d corrida %.1f mm" % (nom, k, dif))
        return errores


# ------------------------------------------------------------------ main
def main():
    plantilla = buscar_plantilla()
    if not plantilla:
        forms.alert(u"No encontré la plantilla 'Modelo genérico métrico.rft'.",
                    exitscript=True)

    destino = forms.save_file(file_ext="rfa",
                              default_name=u"Entramado vigas cielorraso")
    if not destino:
        script.exit()

    log(u"inicio -> %s" % destino, nuevo=True)
    fdoc = app.NewFamilyDocument(plantilla)
    c = Constructor(fdoc)
    output.print_md(u"# Entramado de vigas de cielorraso")
    output.print_md(u"Plantilla: `%s`" % plantilla)

    t, rec = transaccion(fdoc, u"Crear entramado")
    t.Start()
    try:
        c.construir()
    except Exception as ex:
        t.RollBack()
        fdoc.Close(False)
        output.print_md(u"**Error al construir:** %s" % ex)
        for m in rec.msgs:
            output.print_md(u"- %s" % m)
        return
    estado = t.Commit()
    if estado != DB.TransactionStatus.Committed:
        output.print_md(u"**La construcción no se pudo confirmar.**")
        for m in rec.msgs:
            output.print_md(u"- %s" % m)
        fdoc.Close(False)
        return
    if rec.msgs:
        output.print_md(u"Avisos durante la construcción:")
        for m in rec.msgs:
            output.print_md(u"- %s" % m)
    if c.combinacion is not None:
        output.print_md(u"Vigas combinadas en un solo sólido (24 elementos).")
    else:
        output.print_md(u"**No se pudo combinar la geometría:** %s"
                        % c.error_union)

    # ---- flexion
    output.print_md(u"## Prueba de flexión")
    filas = []
    total_err = 0
    for i, caso in enumerate(CASOS):
        vals = dict(DEFAULTS)
        vals.update(caso)
        t, rec = transaccion(fdoc, u"Flexión %d" % (i + 1))
        t.Start()
        log(u"flexión %d" % (i + 1))
        try:
            c.aplicar(vals)
            fdoc.Regenerate()
        except Exception as ex:
            rec.msgs.append(u"Excepción: %s" % ex)
        estado = t.Commit()
        cruces = u"-"
        if estado == DB.TransactionStatus.Committed:
            errores = c.medir(vals)
            if c.combinacion is None:
                cruces = u"sin combinar"
            else:
                try:
                    extra = c.cruces_sin_unir(vals)
                    if abs(extra) <= 0.05:
                        cruces = u"limpios"
                    elif extra > 0:
                        cruces = u"%.0f sin fusionar" % extra
                        errores.append(cruces)
                    else:
                        cruces = u"falta volumen (%.1f)" % extra
                        errores.append(cruces)
                except Exception as ex:
                    cruces = u"error: %s" % ex
        else:
            errores = [u"Revit rechazó los valores (se deshizo)"]
        errores += [m for m in rec.msgs if not m.startswith("Warning")]
        avisos = [m for m in rec.msgs if m.startswith("Warning")]
        total_err += len(errores)
        desc = u"L %d × A %d, %d×%d vigas, bordes %d/%d, b×h %d×%d, alt %d" % (
            vals[P_LARGO], vals[P_ANCHO], vals[P_CP], vals[P_CS],
            vals[P_BP], vals[P_BS], vals[P_B], vals[P_H], vals[P_ALT])
        res = u"OK" if not errores else u"; ".join(errores[:6])
        if avisos:
            res += u" (avisos: %s)" % u"; ".join(set(avisos))
        filas.append([str(i + 1), desc, cruces, res])
    output.print_table(filas, columns=[u"#", u"Valores", u"Cruces",
                                       u"Resultado"])

    # dejar valores por defecto
    t, rec = transaccion(fdoc, u"Valores por defecto")
    t.Start()
    c.fm.CurrentType = c.tipo0
    c.aplicar(DEFAULTS)
    t.Commit()

    # ---- guardar
    so = DB.SaveAsOptions()
    so.OverwriteExistingFile = True
    log(u"guardando")
    fdoc.SaveAs(destino, so)
    log(u"guardada")
    output.print_md(u"Guardada en: `%s`" % destino)

    if total_err:
        output.print_md(u"**Atención: %d problemas en la flexión.** La "
                        u"familia se guardó igual para poder revisarla."
                        % total_err)
    else:
        output.print_md(u"**Todas las pruebas de flexión pasaron.**")

    proy = revit.doc
    if proy is not None and not proy.IsFamilyDocument and forms.alert(
            u"¿Cargar la familia en el proyecto activo?", yes=True, no=True):
        try:
            fdoc.LoadFamily(proy, OpcionesCarga())
            output.print_md(u"Cargada en el proyecto **%s**." % proy.Title)
        except Exception as ex:
            output.print_md(u"No se pudo cargar: %s" % ex)
    fdoc.Close(False)

    output.print_md(u"""## Parámetros
| Parámetro | Tipo / ejemplar | Uso |
|---|---|---|
| Largo / Ancho | ejemplar | tamaño total del entramado (origen al centro) |
| Cantidad principales | ejemplar | vigas paralelas al Largo (1 a %d) |
| Cantidad secundarias | ejemplar | vigas paralelas al Ancho (1 a %d) |
| Borde principales / secundarias | ejemplar | luz libre entre el borde y la cara de la primera/última viga |
| Altura inferior | ejemplar | cara inferior de las vigas sobre el nivel |
| Material vigas | ejemplar | material de madera |
| Sección ancho / Sección alto | tipo | sección (tipos 50×100, 75×150, 100×200) |

Los parámetros `Pxx`/`Sxx`, `Sep…`, `Medio…` y `Altura superior` son auxiliares con fórmula: no se tocan.""" % (N_MAX, N_MAX))


main()
