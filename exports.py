# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Exportaciones Excel (exports.py)

  * Libros con formato corporativo (encabezados azul marino, filtros, paneles fijos, anchos, formatos COP/galones).
  * Archivo para la Aerocivil: 27 columnas (A..AA) con el formato de la hoja MES (MO-A3-013) y los códigos como texto
    (DDMMAAAA, HHMM) para no perder ceros a la izquierda.
  * TODOS los informes llevan una primera hoja «Portada» (clase Portada): logo, título del periodo, área, quién descargó,
    fecha, rango y resumen. La información empieza en la segunda hoja.
  * Los archivos que se cargan en otro sistema (Aerocivil, Siigo, banco, itinerario) salen con su formato exacto, sin portada;
    con_portada() les agrega la portada cuando se quieren solo para revisar o archivar.
  * Pago de pilotos con las mismas hojas del Excel de Contabilidad y anticipos de combustible con sus 13 columnas.
Protección contra inyección de fórmulas: todo texto que empiece por = + - @ se escribe como texto literal.
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

import rules_engine as R
import rules_v5 as RV
import rules_v6 as R6

NAVY, BLUE, GOLD, RED, GRIS = "0B1D33", "356B9A", "C9A96E", "B83A32", "F4F7FB"
_BORDE = Border(bottom=Side(style="thin", color="DDE5EE"))
_FMT_COP = '"$" #,##0'
_FMT_GAL = '#,##0.0'
_FMT_ENT = '#,##0'


def _valor_seguro(v):
    """Evita que un texto que empieza por =, + o @ se ejecute como fórmula en Excel."""
    if v is None:
        return None
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        try:
            v = v.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.to_pydatetime()
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, (list, dict, tuple, set)):
        return str(v)
    return v


def _escribir_celda(ws, fila, col, v, texto=False):
    """Escribe un valor cuidando su tipo."""
    v = _valor_seguro(v)
    celda = ws.cell(row=fila, column=col)
    if isinstance(v, str):
        celda.value = v
        celda.data_type = "s"          # jamás se interpreta como fórmula (=, +, -, @)
        if texto:
            celda.number_format = "@"
    else:
        celda.value = v
    return celda


def _formato_columna(nombre: str) -> str | None:
    """Formato de número según el título de la columna."""
    n = str(nombre).upper()
    if any(k in n for k in ("VALOR", "COSTO", "COP", "PAGAR", "PRECIO", "INVERSI")):
        return _FMT_COP
    if "GAL" in n or "LBS" in n or "CARGA" in n or "KG" in n:
        return _FMT_GAL
    if n.startswith("MIN") or n in ("HORAS", "MIN", "TRAMOS", "PAX", "PASAJEROS A BORDO"):
        return _FMT_ENT
    return None


def escribir_hoja(ws, df: pd.DataFrame, titulo: str | None = None, subtitulo: str | None = None,
                  colores_encabezado: dict | None = None, columnas_texto: set | None = None, fila_inicio: int = 1):
    """Escribe un DataFrame con formato corporativo. colores_encabezado: {nombre_columna: hex}."""
    columnas_texto = columnas_texto or set()
    colores_encabezado = colores_encabezado or {}
    f = fila_inicio
    if titulo:
        ws.cell(row=f, column=1, value=titulo).font = Font(bold=True, size=14, color=NAVY)
        f += 1
    if subtitulo:
        c = ws.cell(row=f, column=1)
        c.value, c.data_type = subtitulo, "s"
        c.font = Font(italic=True, size=10, color="5F7087")
        f += 1
    if titulo or subtitulo:
        f += 1
    cab = f
    for j, col in enumerate(df.columns, 1):
        c = ws.cell(row=cab, column=j)
        c.value, c.data_type = str(col), "s"
        c.fill = PatternFill("solid", fgColor=colores_encabezado.get(col, NAVY))
        c.font = Font(name="Calibri", bold=True, color="FFFFFF")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[cab].height = 32
    formatos = {j: _formato_columna(col) for j, col in enumerate(df.columns, 1)}
    for i, fila in enumerate(df.itertuples(index=False, name=None), cab + 1):
        for j, v in enumerate(fila, 1):
            col = df.columns[j - 1]
            celda = _escribir_celda(ws, i, j, v, texto=col in columnas_texto)
            if formatos[j] and isinstance(celda.value, (int, float)) and col not in columnas_texto:
                celda.number_format = formatos[j]
            celda.border = _BORDE
    ws.freeze_panes = ws.cell(row=cab + 1, column=1)
    if len(df.columns):
        ws.auto_filter.ref = f"A{cab}:{get_column_letter(len(df.columns))}{max(cab, cab + len(df))}"
    for j, col in enumerate(df.columns, 1):
        muestras = [len(str(col)) + 3] + [len(str(v)) for v in df.iloc[:300, j - 1].tolist() if v is not None]
        ws.column_dimensions[get_column_letter(j)].width = min(max(max(muestras) + 2, 9), 48)
    return cab


# ============================================================
# Portada de los informes
# ============================================================
@dataclass
class Portada:
    """Datos de la primera hoja de un informe. Ejemplo:
    Portada("Bolsa de combustible", "Contabilidad", usuario, desde, hasta, resumen=[("Ingresado", 5_000_000, "cop")])
    formatos del resumen: 'cop' (pesos), 'num' (número), 'gal' (galones) o 'texto'."""
    documento: str
    area: str
    usuario: dict
    desde: date | None = None
    hasta: date | None = None
    resumen: list = field(default_factory=list)
    datos: list = field(default_factory=list)          # renglones propios del informe: [("Proveedores", "CODIS, TERPEL")]
    titulo: str | None = None                          # vacío = se arma con el rango de fechas

    def texto_titulo(self) -> str:
        """«Consolidado diciembre 2026» o el título que se indique."""
        return self.titulo or (R6.titulo_consolidado(self.desde, self.hasta) if self.desde and self.hasta else self.documento)


def _bytes(wb) -> bytes:
    """Guarda el libro en memoria."""
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _logo() -> Path | None:
    """Ruta del logo (en assets/ o suelto junto al código)."""
    base = Path(__file__).resolve().parent
    return next((r for r in (base / "assets" / "logo_moon.png", base / "logo_moon.png") if r.is_file()), None)


def _portada(wb, p: Portada, contenido: list[tuple[str, int | None]]) -> None:
    """Dibuja la hoja Portada en la primera posición del libro. contenido: [(hoja, cuántos registros)]."""
    ws = wb.create_sheet("Portada", 0)
    ws.sheet_view.showGridLines = False
    for col, ancho in (("A", 3), ("B", 32), ("C", 46), ("D", 22), ("E", 3)):
        ws.column_dimensions[col].width = ancho
    marino, dorado, gris = (PatternFill("solid", fgColor=c) for c in (NAVY, GOLD, GRIS))
    linea = Border(bottom=Side(style="thin", color="DDE5EE"))
    logo = _logo()
    if logo:
        from openpyxl.drawing.image import Image as XLImage
        img = XLImage(str(logo))
        img.width, img.height = 118, int(118 * img.height / img.width)
        ws.add_image(img, "B2")
    for f in range(2, 9):
        ws.row_dimensions[f].height = 15.5
    ws["C3"], ws["C5"], ws["C6"] = "MOON AEROLÍNEA", p.texto_titulo(), p.documento
    ws["C3"].font = Font(name="Calibri", bold=True, size=11, color=GOLD)
    ws["C5"].font = Font(name="Calibri", bold=True, size=20, color=NAVY)
    ws["C6"].font = Font(name="Calibri", size=12, color="5F7087")
    ws.row_dimensions[5].height = 27
    for c in range(2, 5):
        ws.cell(row=10, column=c).fill = dorado
    ws.row_dimensions[10].height = 4

    def bloque(fila, titulo):
        for c in range(2, 5):
            ws.cell(row=fila, column=c).fill = marino
        t = ws.cell(row=fila, column=2, value=titulo)
        t.font = Font(name="Calibri", bold=True, size=11, color="FFFFFF")
        ws.row_dimensions[fila].height = 19
        return fila + 1

    def renglon(fila, nombre, valor, formato=None):
        a = ws.cell(row=fila, column=2, value=str(nombre))
        a.font, a.fill, a.border = Font(name="Calibri", bold=True, color=NAVY), gris, linea
        c = _escribir_celda(ws, fila, 3, valor)
        c.font, c.border = Font(name="Calibri", color="14243A"), linea
        c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        ws.cell(row=fila, column=4).border = linea
        if formato in ("cop", "num", "gal") and isinstance(c.value, (int, float)):
            c.number_format = {"cop": _FMT_COP, "num": _FMT_ENT, "gal": _FMT_GAL}[formato]
        return fila + 1
    cargo = R.texto(p.usuario.get("cargo"))
    f = bloque(12, "Datos del informe")
    f = renglon(f, "Área", p.area)
    f = renglon(f, "Descargado por", R.texto(p.usuario.get("nombre")) + (f" · {cargo}" if cargo else ""))
    f = renglon(f, "Fecha de descarga", ahora_colombia().strftime("%d/%m/%Y %H:%M"))
    if p.desde or p.hasta:
        f = renglon(f, "Rango de fechas", R6.texto_rango(p.desde, p.hasta))
    for k, v in p.datos:
        f = renglon(f, k, v if not isinstance(v, (date, datetime)) else f"{v:%d/%m/%Y}")
    if p.resumen:
        f = bloque(f + 1, "Resumen")
        for k, v, *fmt in p.resumen:
            f = renglon(f, k, v, fmt[0] if fmt else None)
    if contenido:
        f = bloque(f + 1, "Contenido")
        for hoja, n in contenido:
            f = renglon(f, hoja, "" if n is None else f"{n:,} registro(s)".replace(",", "."))
            celda = ws.cell(row=f - 1, column=2)
            celda.hyperlink = f"#'{hoja}'!A1"
            celda.font = Font(name="Calibri", bold=True, color="1F5FBF", underline="single")
    ws.cell(row=f + 1, column=2, value="El cielo nos une").font = Font(name="Calibri", italic=True, color="8A97A8")
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 1
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.sheet_properties.tabColor = GOLD
    wb.active = 0


def ahora_colombia() -> datetime:
    """Hora de Colombia aunque el servidor esté en otro país."""
    from database import ahora
    return ahora()


def libro(hojas: dict, portada: Portada | None = None) -> bytes:
    """Un Excel con una hoja por tabla. Con portada, la primera hoja es la portada y la información empieza en la segunda."""
    wb = Workbook()
    wb.remove(wb.active)
    contenido = []
    for nombre, df in hojas.items():
        ws = wb.create_sheet(_nombre_hoja(nombre))
        vacia = df is None or (isinstance(df, pd.DataFrame) and df.empty and len(df.columns) == 0)
        if vacia:
            df = pd.DataFrame({"INFORMACIÓN": ["Sin registros en el periodo."]})
        escribir_hoja(ws, df)
        contenido.append((ws.title, 0 if vacia else len(df)))
    if not wb.sheetnames:
        wb.create_sheet("Vacío")
    if portada:
        _portada(wb, portada, contenido)
    return _bytes(wb)


def con_portada(archivo: bytes, portada: Portada) -> bytes:
    """Agrega la portada a un Excel ya hecho, sin tocar sus hojas. Es la versión para revisar o archivar: NO se carga en otro sistema."""
    wb = load_workbook(io.BytesIO(archivo))
    portada.datos = [*portada.datos, ("Importante", "Copia informativa. Para cargar en el otro sistema use «Descargar para cargar».")]
    _portada(wb, portada, [(n, None) for n in wb.sheetnames])
    for ws in wb.worksheets[1:]:
        ws.sheet_view.tabSelected = False
    return _bytes(wb)


def _nombre_hoja(nombre: str) -> str:
    """Nombre de hoja válido para Excel (31 letras, sin signos)."""
    limpio = "".join(ch for ch in str(nombre) if ch not in '[]:*?/\\')
    return limpio[:31] or "Hoja"


# ============================================================
# Archivo plano MO-A3-013
# ============================================================
_TEXTO_PLANO = {R.PLANO_HEADERS[c] for c in R.PLANO_TEXTO}


def _df_plano_export(df: pd.DataFrame, claves: list[str]) -> pd.DataFrame:
    """Tabla del archivo Aerocivil con las columnas en su orden."""
    out = pd.DataFrame()
    for c in claves:
        h = R.PLANO_HEADERS[c]
        serie = df[h] if h in df.columns else pd.Series([None] * len(df))
        if c == "nro_vuelo":
            serie = serie.map(lambda v: int(v) if R.solo_digitos(v) and str(R.solo_digitos(v)) == str(v).strip() else v)
        elif c in ("sillas_ofrecidas", "pax_bordo", "pax_transito", "nro"):
            serie = serie.map(lambda v: R.a_int(v))
        elif c in R.PLANO_NUMERICAS:
            serie = serie.map(lambda v: (lambda f: (int(f) if f is not None and float(f).is_integer() else f))(R.a_float(v)))
        out[h] = serie.values
    return out


_ANCHOS_MES = {"A": 3.7, "B": 5.3, "C": 5.1, "D": 7, "E": 12.7, "F": 8, "G": 9.4, "H": 8.6, "I": 11.4, "J": 8, "K": 7.7, "L": 9.4, "M": 9.4,
               "N": 12.4, "O": 11.4, "P": 9.4, "Q": 9.1, "R": 7.6, "S": 7, "T": 6.9, "U": 6.9, "V": 9.1, "W": 11.5, "X": 13, "Y": 12.8,
               "Z": 10.8, "AA": 10.8}
ROJO_FALTA = "FF5B5B"


def excel_plano_aerocivil(filas: list[dict], p: dict, columnas: list[str] | None = None) -> bytes:
    """
    Excel para la Aerocivil con el mismo formato de la hoja MES (MO-A3-013): 27 columnas A..AA, títulos en la fila 5 y un
    vuelo por fila desde la 6. Las celdas que faltan salen en rojo (en el oficial no debe quedar ninguna, salvo carga real).
    filas: registros del plano ya ordenados (R.ordenar_plano). columnas: claves a exportar (por defecto las 27).
    """
    claves = [c for c in R.PLANO_CLAVES if c in columnas] if columnas else R.PLANO_CLAVES
    dec = R.a_int(p.get("decimales_carga_kg_exporte"), 0) or 0
    wb = Workbook()
    ws = wb.active
    ws.title = "MES"
    fino, pelo = Side(style="thin"), Side(style="hair")
    caja, rejilla = Border(fino, fino, fino, fino), Border(pelo, pelo, pelo, pelo)
    azul, claro, rosa = (PatternFill("solid", fgColor=c) for c in ("8DB3E2", "DCE6F1", "FFE5E5"))
    rojo = PatternFill("solid", fgColor=ROJO_FALTA)
    centro = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # Filas 1 a 3: título y datos del formato
    for r in (1, 2, 3):
        ws.row_dimensions[r].height = 19.95
        ws.merge_cells(start_row=r, end_row=r, start_column=26, end_column=27)
        for c in range(2, 28):
            ws.cell(row=r, column=c).border = caja
    ws.merge_cells("B1:F3")
    ws.merge_cells("G1:Y3")
    t = ws["G1"]
    t.value, t.font, t.alignment = "ALIMENTADOR RESUMEN DIARIO DE CUMPLIMIENTO SISTEMA PLANO", Font(name="Arial", bold=True, size=14), centro
    for celda, clave in (("Z1", "plano_codigo_formato"), ("Z2", "plano_revision"), ("Z3", "plano_fecha_formato")):
        _escribir_celda(ws, int(celda[1]), 26, R.texto(p.get(clave)) or None)
        ws[celda].font, ws[celda].alignment = Font(name="Arial", size=10), Alignment(horizontal="left", vertical="center")

    # Fila 4: empresa y periodo
    periodo = next((R.texto(f.get("fecha_mmaaaa")) for f in filas if f.get("fecha_mmaaaa")), "")
    ws.row_dimensions[4].height = 27.75
    for celda, valor, tam, relleno in (("E4", "Empresa:", 9, azul), ("F4", R.texto(p.get("plano_sigla"), "3CA"), 14, rosa),
                                       ("G4", "Fecha (MMYYYY)", 9, azul), ("H4", int(periodo[:2]) if periodo else None, 14, rosa),
                                       ("I4", int(periodo[2:]) if periodo else None, 14, rosa)):
        c = ws[celda]
        c.value, c.fill, c.alignment, c.font = valor, relleno, centro, Font(name="Calibri", bold=True, size=tam)
    ws["H4"].number_format = "00"
    for celda, valor in (("N4", periodo or None), ("Q4", "00")):
        c = ws[celda]
        c.value, c.number_format, c.fill, c.font, c.alignment = valor, "@", azul, Font(name="Calibri", size=11, color="8DB3E2"), centro

    # Fila 5: títulos
    ws.row_dimensions[5].height = 72
    for j, k in enumerate(claves, 1):
        letra = R.PLANO_LETRAS[k]
        c = ws.cell(row=5, column=j, value=R.PLANO_HEADERS[k])
        c.fill = claro if letra in ("E", "F", "Z", "AA") else azul
        c.font = Font(name="Calibri", bold=True, size=9, color="C00000" if k in R.PLANO_INTERNAS else "000000")
        c.alignment, c.border = centro, caja
        ws.column_dimensions[get_column_letter(j)].width = _ANCHOS_MES[letra]

    # Desde la fila 6: un vuelo por fila
    for n, f in enumerate(filas, 1):
        for j, k in enumerate(claves, 1):
            letra = R.PLANO_LETRAS[k]
            v = n if k == "nro" else _valor_seguro(f.get(k))
            if k == "carga_bordo":
                v = RV.redondear(v, dec)
            if k == "nro_vuelo" and R.solo_digitos(v) == R.texto(v) and R.texto(v):
                v = int(v)
            if k in R.PLANO_NUMERICAS and v is not None:
                x = R.a_float(v)
                v = None if x is None else int(x) if float(x).is_integer() else x
            texto = k in R.PLANO_TEXTO and k != "nro_vuelo"
            c = _escribir_celda(ws, n + 5, j, None if R.es_vacio(v) else (str(v) if texto else v), texto=texto)
            c.border = rejilla
            if letra in ("A", "B", "C", "D"):
                c.fill, c.font = azul, Font(name="Calibri", size=11, color="0000FF")
            else:
                c.font = Font(name="Calibri", size=11, color="C00000" if letra in ("Y", "Z", "AA") else "000000")
                if letra not in ("Z", "AA"):
                    c.fill = rosa
            if c.value is None and k != "carga_real":
                c.fill = rojo
    ws.freeze_panes = "A6"
    ws.auto_filter.ref = f"A5:{get_column_letter(len(claves))}{5 + len(filas)}"
    ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ============================================================
# Consolidados, liquidación y auditoría
# ============================================================
def nombre_consolidado(nivel: str, area: str, periodo: str) -> str:
    """Nombre del archivo de un consolidado."""
    p = str(periodo)
    if nivel == "DIARIO":
        return f"Moon_Consolidado_Diario_{area}_{p.replace('-', '')}.xlsx"
    if nivel == "MENSUAL":
        return f"Moon_Historico_Mensual_{area}_{p.replace('-', '_')}.xlsx"
    return f"Moon_Historico_Anual_{area}_{p}.xlsx"


def excel_consolidado(nivel: str, area: str, periodo: str, hojas: dict, meta: dict | None, usuario: dict, desde: date, hasta: date) -> bytes:
    """Consolidado diario, mensual o anual de un área, con su huella de integridad en la portada."""
    meta = meta or {}
    cerro = f"{meta.get('cerrado_por_nombre') or ''}".strip()
    datos = [("Estado", (meta.get("estado") or "ABIERTO (vista en vivo)").replace("_", " "))]
    if cerro:
        datos += [("Cerrado por", cerro), ("Fecha de cierre", meta.get("fecha_cierre") or meta.get("fecha_actualizacion") or "—")]
    if meta.get("sha256"):
        datos += [("Huella SHA-256", meta["sha256"]), ("Integridad", "Verificada" if meta.get("integro") else "NO COINCIDE")]
    if "Plano MO-A3-013" in hojas:
        hojas = dict(hojas)
        hojas["Plano MO-A3-013"] = _df_plano_export(hojas["Plano MO-A3-013"], R.PLANO_CLAVES)
    return libro(hojas, Portada(f"Consolidado {nivel.lower()}", area.title(), usuario, desde, hasta, datos=datos,
                                resumen=[(n, len(d), "num") for n, d in hojas.items()]))


# ------------------------------------------------------------
# Pago de pilotos: las mismas hojas del Excel de Contabilidad
# ------------------------------------------------------------
_AZUL_CONT, _AZUL_TIT, _CELESTE, _GRIS_CONT = "002060", "1F3864", "DDEBF7", "D9D9D9"
_FINO = Side(style="thin", color="8EA0B4")
_CAJA = Border(left=_FINO, right=_FINO, top=_FINO, bottom=_FINO)
_CENTRO = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _encabezados(ws, fila: int, columna: int, titulos: list[str], fondo: str, tam=10, claros=()):
    """Fila de títulos con el estilo de Contabilidad. claros: posiciones con fondo celeste y letra oscura."""
    for j, t in enumerate(titulos):
        c = ws.cell(row=fila, column=columna + j, value=t)
        claro = j in claros
        c.fill = PatternFill("solid", fgColor=_CELESTE if claro else fondo)
        c.font = Font(name="Calibri", bold=True, size=tam, color="000000" if claro else "FFFFFF")
        c.alignment, c.border = _CENTRO, _CAJA


def _celda(ws, fila, col, valor, formato=None, negrita=False, fondo=None, centro=False, color="000000", tam=11):
    """Escribe una celda con formato y colores."""
    c = _escribir_celda(ws, fila, col, valor)
    c.font, c.border = Font(name="Calibri", size=tam, bold=negrita, color=color), _CAJA
    if formato:
        c.number_format = formato
    if fondo:
        c.fill = PatternFill("solid", fgColor=fondo)
    if centro:
        c.alignment = Alignment(horizontal="center")
    return c


def _dur(minutos):
    """Minutos → duración de Excel (se ve 1:42 y se puede sumar)."""
    m = R.a_float(minutos)
    return None if m is None else timedelta(minutes=m)


def excel_pago_pilotos(inf: dict, portada: Portada) -> bytes:
    """
    inf (lo arma datos_contabilidad.informe_pago_pilotos):
      nombre_hoja, vuelos[], resumen[], rutas[], por_vuelo[], diarios{mes: {...}}, cambios (DataFrame), completo (bool)
    """
    wb = Workbook()
    ws = wb.active
    ws.title = _nombre_hoja(inf["nombre_hoja"])
    miles, pesos = '#,##0;(#,##0);"-"', '"$" #,##0;("$" #,##0);"-"'
    # ---- Hoja del periodo: vuelos a la izquierda y resumen por persona a la derecha ----
    ws["A2"] = f"LIQUIDACIÓN HORAS DE VUELO PILOTOS Y COPILOTOS {inf['titulo']}"
    ws["A2"].font = Font(name="Calibri", bold=True, size=14)
    ws.merge_cells("L3:W3")
    ws["L3"] = f"RESUMEN LIQUIDACIÓN HORAS DE VUELO - {inf['titulo']}"
    ws["L3"].font, ws["L3"].alignment = Font(name="Calibri", bold=True, size=12), _CENTRO
    ws.row_dimensions[4].height = 43.2
    _encabezados(ws, 4, 1, ["FECHA", "HK", "RUTA", "PAX LIBRO", "TIEMPO VUELO", "TIEMPO TOTAL", "TIEMPO PILOTOS", "PILOTO", "COPILOTO", "LV",
                            "TIEMPO MANUAL (min)"], _AZUL_CONT, 9)
    _encabezados(ws, 4, 12, ["TERCERO", "ID", "MIN PILOTO", "MIN COPILOTO", "MIN VOLADOS", "MIN SMLV", "TOTAL MIN" if inf["completo"] else "MIN PAGOS",
                             "VALOR HORA", "VALOR MINUTO", "TOTAL", "HORAS", "MIN"], _AZUL_CONT, 11)
    amarillo = "FFF2CC"
    for i, v in enumerate(inf["vuelos"], 5):
        fila = [v["fecha"], v["hk"], v["ruta"], v["pax"], _dur(v["tiempo_vuelo"]), _dur(v["tiempo_total"]), v["minutos"], v["piloto"], v["copiloto"],
                v["libro"], v["manual"]]
        for j, x in enumerate(fila, 1):
            _celda(ws, i, j, x, {1: "dd-mm-yyyy", 5: "[h]:mm", 6: "[h]:mm"}.get(j), centro=j not in (8, 9),
                   fondo=amarillo if j == 7 and x is None else None)       # amarillo = falta el tiempo de ese vuelo
    n = 4
    for n, p in enumerate(inf["resumen"], 5):
        horas = divmod(int(p["volados"] or 0), 60)
        for j, (x, fmt, neg, fondo) in enumerate((
                (p["nombre"], None, False, None), (p["cedula"], None, False, None), (p["min_piloto"], miles, False, None),
                (p["min_copiloto"], miles, False, None), (p["volados"], miles, True, None), (p["smlv"], miles, False, None),
                (p["min_pagos"], miles, True, _GRIS_CONT), (p["valor_hora"], miles, False, None), (p["valor_minuto"], '#,##0.00', False, None),
                (p["total"], pesos, True, _GRIS_CONT), (horas[0], "0", True, "CCFFFF"), (horas[1], "0", True, "CCFFFF")), 12):
            _celda(ws, n, j, x, fmt, neg, fondo)
    tot = n + 1
    suma = lambda k: sum(R.a_float(p[k], 0) or 0 for p in inf["resumen"])
    for j, x in enumerate(["TOTALES", None, suma("min_piloto"), suma("min_copiloto"), suma("volados"), suma("smlv"), suma("min_pagos"), None, None,
                           suma("total"), None, None], 12):
        _celda(ws, tot, j, x, pesos if j == 21 else miles, True, _AZUL_CONT, color="FFFFFF")
    for i, nota in enumerate(inf.get("notas", []), tot + 2):
        ws.cell(row=i, column=12, value=nota).font = Font(name="Calibri", italic=True, size=10, color="5F7087")
    for col, ancho in zip("ABCDEFGHIJKLMNOPQRSTUVW", (12.7, 8, 9.5, 7.2, 9, 9.2, 9.5, 24, 24, 7.5, 12, 26, 13, 9.5, 11.7, 10, 9, 10.4, 11, 11, 15, 8, 7)):
        ws.column_dimensions[col].width = ancho
    ws.freeze_panes = "A5"
    ws.auto_filter.ref = f"A4:K{max(4, 4 + len(inf['vuelos']))}"
    # ---- RUTAS ----
    wr = wb.create_sheet("RUTAS")
    wr["A1"] = "TIEMPO PILOTOS ESTÁNDAR POR RUTA"
    wr["A1"].font = Font(name="Calibri", bold=True, size=14)
    _encabezados(wr, 4, 1, ["RUTA", "TIEMPO PILOTOS (min)", "VUELOS EN EL PERIODO"], _AZUL_TIT)
    wr.row_dimensions[4].height = 28
    for i, r in enumerate(inf["rutas"], 5):
        for j, x in enumerate((r["ruta"], r["minutos"], r["vuelos"]), 1):
            _celda(wr, i, j, x, tam=10, centro=j > 1, fondo=amarillo if j == 2 and x is None else None)
    for col, ancho in (("A", 12), ("B", 16), ("C", 16)):
        wr.column_dimensions[col].width = ancho
    wr.freeze_panes = "A5"
    # ---- ACUMULADO POR VUELO ----
    wv = wb.create_sheet("ACUMULADO POR VUELO")
    wv["A1"] = "ACUMULADO DE HORAS PAGAS POR VUELO (pilotos y copilotos)"
    wv["A1"].font = Font(name="Calibri", bold=True, size=14)
    tits = ["FECHA", "HK", "RUTA", "MIN PILOTOS"]
    for s in ("PILOTO", "COPILOTO"):
        tits += [s, f"ACUM. {s} (min)", f"ACUM. {s} (h:mm)", f"MIN PAGOS {s}", f"$ {s}", f"$ ACUM. {s}"]
    _encabezados(wv, 4, 1, tits, _AZUL_TIT, claros={5, 6, 7, 8, 9, 11, 12, 13, 14, 15})
    wv.row_dimensions[4].height = 32
    for i, v in enumerate(inf["por_vuelo"], 5):
        fila = [(v["fecha"], "dd-mm-yyyy"), (v["hk"], None), (v["ruta"], None), (v["minutos"], miles)]
        for s in ("piloto", "copiloto"):
            fila += [(v.get(f"nombre_{s}"), None), (v.get(f"acum_{s}"), miles), (_dur(v.get(f"acum_{s}")), "[h]:mm"), (v.get(f"pagos_{s}"), miles),
                     (v.get(f"valor_{s}"), pesos), (v.get(f"total_{s}"), pesos)]
        for j, (x, fmt) in enumerate(fila, 1):
            _celda(wv, i, j, x, fmt, tam=10)
    for j in range(1, 17):
        wv.column_dimensions[get_column_letter(j)].width = {1: 11.5, 2: 8, 3: 10, 4: 9.5, 5: 24, 11: 24}.get(j, 13)
    wv.freeze_panes = "E5"
    wv.auto_filter.ref = f"A4:P{max(4, 4 + len(inf['por_vuelo']))}"
    # ---- ACUMULADO DIARIO: una hoja por mes del rango ----
    for mes, dia in inf["diarios"].items():
        wd = wb.create_sheet("ACUMULADO DIARIO" if len(inf["diarios"]) == 1 else _nombre_hoja(f"DIARIO {mes}"))
        wd["A1"] = "HORAS PAGAS ACUMULADAS DÍA A DÍA (h:mm)"
        wd["A1"].font = Font(name="Calibri", bold=True, size=14)
        wd["A2"], wd["C2"] = "Mes (primer día):", dia["primer_dia"]
        wd["C2"].number_format = "dd-mm-yyyy"
        nd = dia["dias"]
        _encabezados(wd, 4, 1, ["NOMBRE", "VALOR HORA", "BASE (h:mm)"] + [f"{d:02d}" for d in range(1, nd + 1)] +
                     ["HORAS VOLADAS MES", "HORAS PAGAS MES", "VALOR A PAGAR"], _AZUL_TIT)
        wd.row_dimensions[4].height = 32
        for i, q in enumerate(dia["personas"], 5):
            _celda(wd, i, 1, q["nombre"], tam=10)
            _celda(wd, i, 2, q["valor_hora"], miles, tam=10)
            _celda(wd, i, 3, _dur(q["base"]), "[h]:mm", tam=10)
            for d, m in enumerate(q["serie"], 4):
                _celda(wd, i, d, _dur(m), "[h]:mm", tam=10)
            _celda(wd, i, nd + 4, _dur(q["volados"]), "[h]:mm", True, tam=10)
            _celda(wd, i, nd + 5, _dur(q["serie"][-1] if q["serie"] else 0), "[h]:mm", True, tam=10)
            _celda(wd, i, nd + 6, q["total"], pesos, True, tam=10)
        ft = 5 + len(dia["personas"])
        for j in range(1, nd + 7):
            _celda(wd, ft, j, "TOTALES" if j == 1 else sum(q["total"] or 0 for q in dia["personas"]) if j == nd + 6 else None, pesos, True, _CELESTE, tam=10)
        for j in range(1, nd + 7):
            wd.column_dimensions[get_column_letter(j)].width = 26 if j == 1 else 12 if j < 4 else 6.6 if j < nd + 4 else 15
        wd.freeze_panes = "D5"
    if inf.get("cambios") is not None and not inf["cambios"].empty:
        escribir_hoja(wb.create_sheet("CAMBIOS A MANO"), inf["cambios"])
    cuantos = {ws.title: len(inf["vuelos"]), "RUTAS": len(inf["rutas"]), "ACUMULADO POR VUELO": len(inf["por_vuelo"])}
    _portada(wb, portada, [(h, cuantos.get(h)) for h in wb.sheetnames])
    return _bytes(wb)


# ------------------------------------------------------------
# Anticipos de combustible (formato CONTROL ANTICIPO) y consolidado de la bolsa
# ------------------------------------------------------------
def excel_anticipos(tablas: dict[str, dict], portada: Portada, junto=False) -> bytes:
    """tablas: {proveedor: resultado de rules_v6.filas_anticipo}. Una hoja por proveedor, o todos en una sola si junto=True."""
    wb = Workbook()
    wb.remove(wb.active)
    dinero, fmt = '"$" #,##0;[Red]-"$" #,##0', {}
    for c in ("VALOR", "VALOR UNIT", "VALOR TOTAL", "SALDO"):
        fmt[c] = dinero
    fmt.update({"FECHA PAGO": "dd-mm-yyyy", "FECHA DE CONSUMO": "dd-mm-yyyy", "CONSUMO": "#,##0.0"})
    anchos = {"FECHA PAGO": 12.5, "VALOR": 15, "FACTURA": 15, "RECIBO": 12, "FECHA DE CONSUMO": 13, "MATRICULA": 11.5, "PRODUCTO": 11, "RUTA": 9,
              "CONSUMO": 10.5, "VALOR UNIT": 12, "VALOR TOTAL": 15, "SALDO": 16, "OBSERVACION": 34, "PROVEEDOR": 16}
    cols = (["PROVEEDOR"] if junto else []) + R6.COLUMNAS_ANTICIPO
    contenido = []

    def hoja(nombre):
        ws = wb.create_sheet(_nombre_hoja(nombre))
        _encabezados(ws, 1, 1, cols, NAVY)
        ws.row_dimensions[1].height = 30
        for j, c in enumerate(cols, 1):
            ws.column_dimensions[get_column_letter(j)].width = anchos[c]
        ws.freeze_panes = "A2"
        return ws

    def renglon(ws, i, f, prov):
        for j, c in enumerate(cols, 1):
            x = prov if c == "PROVEEDOR" else f.get(c)
            celda = _celda(ws, i, j, datetime(x.year, x.month, x.day) if isinstance(x, date) else x, fmt.get(c), negrita=c == "SALDO", tam=10,
                           centro=c in ("FECHA PAGO", "FECHA DE CONSUMO", "MATRICULA", "PRODUCTO", "RUTA"))
            if f.get("VALOR") and c in ("FECHA PAGO", "VALOR"):
                celda.fill = PatternFill("solid", fgColor="E3F3EA")
    ws, i = (hoja("Anticipos"), 1) if junto else (None, 1)
    for prov, t in tablas.items():
        if not junto:
            ws, i = hoja(prov), 1
        if abs(t["saldo_inicial"]) > 0.005:
            i += 1
            renglon(ws, i, {"SALDO": t["saldo_inicial"], "OBSERVACION": "Saldo que venía de antes"}, prov)
        for f in t["filas"]:
            i += 1
            renglon(ws, i, f, prov)
        ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{i}"
        if not junto:
            contenido.append((ws.title, len(t["filas"])))
    if junto:
        contenido.append((ws.title, sum(len(t["filas"]) for t in tablas.values())))
    res = pd.DataFrame([{"PROVEEDOR": p, "SALDO INICIAL (COP)": t["saldo_inicial"], "INGRESADO (COP)": t["ingresado"], "AJUSTES (COP)": t["ajustes"],
                         "CONSUMIDO (COP)": t["consumido"], "SALDO FINAL (COP)": t["saldo_final"], "RECIBOS SIN PRECIO": t["sin_valor"]} for p, t in tablas.items()])
    escribir_hoja(wb.create_sheet("Resumen por proveedor", 0), res)
    _portada(wb, portada, [("Resumen por proveedor", len(res)), *contenido])
    return _bytes(wb)


def excel_auditoria(ambito: str, desde, hasta, hallazgos: pd.DataFrame, historial: pd.DataFrame, resumen: str, usuario: dict) -> bytes:
    """Informe de la revisión automática: resumen, hallazgos e historial."""
    lineas = [x for x in (resumen or "").splitlines() if x.strip()] or ["Sin resumen."]
    sev = hallazgos["SEVERIDAD"].value_counts() if "SEVERIDAD" in hallazgos else {}
    p = Portada(f"Informe de auditoría · {ambito.title()}", ambito.title(), usuario, desde, hasta,
                resumen=[("Hallazgos", len(hallazgos), "num")] + [(f"Severidad {k.lower()}", int(sev.get(k, 0)), "num") for k in ("Alta", "Media", "Baja")])
    return libro({"Resumen": pd.DataFrame({"RESUMEN Y RECOMENDACIONES": lineas}), "Hallazgos": hallazgos, "Historial": historial}, p)


# ============================================================
# Versión 4 · Siigo, OKR/KPI, conciliación a 3 vías y plantillas
# ============================================================
def excel_siigo(encabezados: list[str], filas: list[list]) -> bytes:
    """Archivo exacto para «Subir desde Excel» en Siigo: una sola hoja, títulos en la primera fila, fechas DD/MM/AAAA y cuentas como texto."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Comprobantes"
    texto_cols = {i for i, h in enumerate(encabezados, 1)
                  if any(k in R.sin_tildes(h).lower() for k in ("cuenta", "tercero", "identificacion", "nit", "centro", "fecha", "comprobante", "sucursal"))}
    for j, h in enumerate(encabezados, 1):
        c = ws.cell(row=1, column=j)
        c.value, c.data_type = h, "s"
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=NAVY)
        ws.column_dimensions[get_column_letter(j)].width = max(14, min(45, len(h) + 4))
    for i, fila in enumerate(filas, 2):
        for j, v in enumerate(fila, 1):
            if j in texto_cols and v is not None and not isinstance(v, str):
                v = str(int(v)) if isinstance(v, float) and float(v).is_integer() else str(v)
            celda = _escribir_celda(ws, i, j, v, texto=j in texto_cols)
            if isinstance(celda.value, (int, float)) and j not in texto_cols:
                celda.number_format = "0.00"
    ws.freeze_panes = "A2"
    return _bytes(wb)


def plantilla_itinerario() -> bytes:
    """Plantilla vacía para cargar la programación de vuelos desde Excel (sin portada: así se puede volver a subir)."""
    df = pd.DataFrame(columns=["FECHA (DD/MM/AAAA)", "MATRICULA", "VUELO", "ORIGEN", "DESTINO", "SALIDA (HH:MM)",
                               "LLEGADA (HH:MM)", "TIPO (R/A/C)", "NOTAS"])
    return libro({"Itinerario": df})


# ============================================================
# Versión 5 · tablas sueltas, plantillas, colores y PDF
# ============================================================
def tabla(df: pd.DataFrame, hoja="Datos", portada: Portada | None = None, texto: set | None = None) -> bytes:
    """Una tabla. Sin portada, los títulos quedan en la fila 1 y el mismo archivo sirve para volver a cargarlo."""
    wb = Workbook()
    ws = wb.active
    ws.title = _nombre_hoja(hoja)
    escribir_hoja(ws, df, columnas_texto=texto or set())
    if portada:
        _portada(wb, portada, [(ws.title, len(df))])
    return _bytes(wb)


COLOR_LICENCIA = {"VENCIDA": "595F69", "URGENTE": "F4B6B0", "PRÓXIMA": "FBE3A6", "VIGENTE": "BFE5CB", "SIN FECHA": "E4E8EE"}


def excel_licencias(df: pd.DataFrame, portada: Portada, columna="ESTADO") -> bytes:
    """Licencias con cada fila del color de su semáforo."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Licencias y cursos"
    cab = escribir_hoja(ws, df)
    for i, est in enumerate(df[columna].tolist() if columna in df.columns else [], cab + 1):
        nombre = str(est).split(" ", 1)[-1] if " " in str(est) and str(est) not in COLOR_LICENCIA else str(est)
        color = COLOR_LICENCIA.get(nombre)
        for j in range(1, len(df.columns) + 1) if color else ():
            c = ws.cell(row=i, column=j)
            c.fill = PatternFill("solid", fgColor=color)
            c.font = Font(color="FFFFFF" if nombre == "VENCIDA" else "1B2430")
    _portada(wb, portada, [(ws.title, len(df))])
    return _bytes(wb)


def pdf_tabla(titulo: str, subtitulo: str, resumen: list[tuple[str, str]], df: pd.DataFrame, derecha: set | None = None) -> bytes:
    """Informe en PDF: título, cifras principales y una tabla (títulos repetidos en cada hoja)."""
    from html import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    buf = io.BytesIO()
    ancho = landscape(A4)[0] - 56
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=28, rightMargin=28, topMargin=28, bottomMargin=30, title=titulo,
                            author="Moon Aerolínea")
    marino, gris = colors.HexColor("#" + NAVY), colors.HexColor("#5F7087")
    h1 = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=16, leading=20, textColor=marino)
    h2 = ParagraphStyle("s", fontName="Helvetica", fontSize=9, leading=12, textColor=gris)
    cel = ParagraphStyle("c", fontName="Helvetica", fontSize=7.5, leading=9)
    num = ParagraphStyle("n", parent=cel, alignment=2)
    enc = ParagraphStyle("e", parent=cel, fontName="Helvetica-Bold", textColor=colors.white)
    partes = [Paragraph(escape(titulo), h1), Paragraph(escape(subtitulo), h2), Spacer(1, 8)]
    if resumen:
        partes += [Table([[Paragraph(escape(k), h2) for k, _ in resumen], [Paragraph(f"<b>{escape(v)}</b>", cel) for _, v in resumen]],
                         colWidths=[ancho / len(resumen)] * len(resumen),
                         style=TableStyle([("BOX", (0, 0), (-1, -1), .5, colors.HexColor("#DDE5EE")), ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F4F7FB"))])),
                   Spacer(1, 10)]
    derecha = derecha or set()
    datos = [[Paragraph(escape(str(c)), enc) for c in df.columns]]
    for fila in df.itertuples(index=False, name=None):
        datos.append([Paragraph(escape("" if _valor_seguro(v) is None else str(v)), num if c in derecha else cel) for c, v in zip(df.columns, fila)])
    pesos = [max(6, min(34, max([len(str(c))] + [len(str(v)) for v in df[c].tolist()[:200]]))) for c in df.columns]
    partes.append(Table(datos, repeatRows=1, colWidths=[ancho * x / sum(pesos) for x in pesos], style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), marino), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7F9FC")]),
        ("LINEBELOW", (0, 1), (-1, -1), .25, colors.HexColor("#DDE5EE"))])))

    def pie(lienzo, d):
        lienzo.setFont("Helvetica", 7.5)
        lienzo.setFillColor(gris)
        lienzo.drawString(28, 16, "Moon Aerolínea")
        lienzo.drawRightString(landscape(A4)[0] - 28, 16, f"Página {d.page}")
    doc.build(partes, onFirstPage=pie, onLaterPages=pie)
    return buf.getvalue()


def plano_banco(filas: list[dict], plantilla: dict) -> bytes:
    """Archivo de pagos para el banco según la plantilla (columnas y separador) que se edita en Configuración."""
    sep = str(plantilla.get("separador") or ";")
    cols = plantilla.get("columnas") or ["nit", "proveedor", "valor"]

    def limpio(c, v):
        if c == "valor":
            return f"{float(v or 0):.2f}"
        return "" if v is None else str(v).replace(sep, " ").replace("\n", " ").replace("\r", " ").strip()
    lineas = [sep.join(cols)] + [sep.join(limpio(c, f.get(c)) for c in cols) for f in filas]
    return ("\r\n".join(lineas) + "\r\n").encode("utf-8-sig")
