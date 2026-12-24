# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Lectura de archivos PDF (lector_pdf.py)

Para qué sirve: convierte un PDF en páginas listas para el sistema y lee SIN IA los manifiestos digitales.
  * paginas_utiles(): qué páginas traen información (la segunda hoja casi vacía de los manifiestos se ignora).
  * imagen_pagina(): foto nítida de una página (para verla en pantalla o para que la IA la lea).
  * separar_pagina(): PDF de una sola página, para guardar cada documento por aparte.
  * leer_manifiesto(): lee el manifiesto MO-A10-003 por casilla (etiqueta + fila + columna).
Usa pypdfium2 (tolera PDF con errores menores de compresión, como los que genera Excel).
"""
from __future__ import annotations

import io
import re

from PIL import Image

import rules_engine as R

MAX_PAGINAS = 60


class PdfInvalido(Exception):
    """El archivo no es un PDF legible. El mensaje se muestra tal cual a la persona."""


def es_pdf(raw: bytes) -> bool:
    """True si el contenido es un PDF (se mira el contenido, no el nombre del archivo)."""
    return b"%PDF-" in (raw or b"")[:1024]


def _abrir(raw: bytes):
    """Abre el PDF o avisa si está dañado o tiene clave."""
    import pypdfium2 as pdfium
    try:
        return pdfium.PdfDocument(raw)
    except Exception as exc:
        txt = str(exc).lower()
        if "password" in txt:
            raise PdfInvalido("El PDF tiene contraseña. Guárdelo sin contraseña y súbalo de nuevo.") from None
        raise PdfInvalido("No se pudo abrir el PDF. Vuelva a escanearlo o suba una foto.") from None


def imagen_pagina(raw: bytes, pagina: int = 0, ppp: int = 200) -> Image.Image:
    """Imagen RGB de una página. ppp = puntos por pulgada (200 alcanza para leer letra a mano)."""
    pdf = _abrir(raw)
    try:
        p = pdf[pagina]
        escala = ppp / 72
        mayor = max(p.get_size()) * escala
        if mayor > 3600:                       # páginas gigantes: se limita el tamaño para no agotar la memoria
            escala *= 3600 / mayor
        return p.render(scale=escala).to_pil().convert("RGB")
    finally:
        pdf.close()


def separar_pagina(raw: bytes, pagina: int) -> bytes:
    """PDF nuevo con una sola página (sin los datos del autor del archivo original)."""
    import pypdfium2 as pdfium
    pdf, nuevo = _abrir(raw), pdfium.PdfDocument.new()
    try:
        nuevo.import_pages(pdf, [pagina])
        buf = io.BytesIO()
        nuevo.save(buf)
        return buf.getvalue()
    finally:
        nuevo.close()
        pdf.close()


def texto_pagina(raw: bytes, pagina: int = 0) -> str:
    """Texto digital de la página ('' si es un escaneo)."""
    pdf = _abrir(raw)
    try:
        tp = pdf[pagina].get_textpage()
        try:
            return tp.get_text_range() or ""
        finally:
            tp.close()
    except PdfInvalido:
        raise
    except Exception:
        return ""
    finally:
        pdf.close()


def paginas_utiles(raw: bytes) -> list[int]:
    """Páginas con información. Se ignoran las vacías y la hoja suelta 'AUTORIZACIÓN Y FIRMA…' de los manifiestos."""
    import numpy as np
    pdf = _abrir(raw)
    try:
        n = len(pdf)
    finally:
        pdf.close()
    if n > MAX_PAGINAS:
        raise PdfInvalido(f"El PDF tiene {n} páginas. Suba máximo {MAX_PAGINAS} a la vez.")
    utiles = []
    for i in range(n):
        letras = len(re.sub(r"\s", "", texto_pagina(raw, i)))
        if letras >= 200:
            utiles.append(i)
            continue
        gris = np.asarray(imagen_pagina(raw, i, 40).convert("L"))
        if float((gris < 200).mean()) > 0.02:   # página escaneada: tiene tinta aunque no tenga texto digital
            utiles.append(i)
    return utiles or ([0] if n else [])


def pdf_desde_imagenes(imagenes: list[Image.Image]) -> bytes:
    """PDF armado solo con las imágenes de las páginas: no conserva autor, fechas, GPS ni ningún otro dato oculto."""
    buf = io.BytesIO()
    imagenes[0].save(buf, "PDF", save_all=True, append_images=imagenes[1:], resolution=150)
    return buf.getvalue()


# ============================================================
# Manifiesto de vuelo (peso y balance MO-A10-003) digital: lectura por casillas, sin IA
# ============================================================
def _filas_texto(raw: bytes, pagina: int) -> tuple[list[dict], float]:
    """Agrupa las letras de la página en filas y palabras con su posición. Devuelve ([{y, palabras}], ancho)."""
    pdf = _abrir(raw)
    try:
        p = pdf[pagina]
        ancho, alto = p.get_size()
        tp = p.get_textpage()
        letras = []
        for i in range(tp.count_chars()):
            c = tp.get_text_range(i, 1)
            if not c or c.isspace():
                continue
            x0, y0, x1, y1 = tp.get_charbox(i, loose=True)
            letras.append((alto - (y0 + y1) / 2, x0, x1, c))
        tp.close()
    finally:
        pdf.close()
    letras.sort()
    filas: list[list] = []
    for y, x0, x1, c in letras:
        if filas and abs(filas[-1][0] - y) <= 2.6:
            filas[-1][1].append((x0, x1, c))
        else:
            filas.append([y, [(x0, x1, c)]])
    out = []
    for y, cs in filas:
        cs.sort()
        palabras = []
        for x0, x1, c in cs:
            if palabras and x0 - palabras[-1]["x1"] < 1.1:
                palabras[-1]["t"] += c
                palabras[-1]["x1"] = max(palabras[-1]["x1"], x1)
            else:
                palabras.append({"t": c, "x0": x0, "x1": x1})
        out.append({"y": y, "p": palabras, "plano": _pegado("".join(w["t"] for w in palabras))})
    return out, ancho


def _pegado(s: str) -> str:
    """Texto en mayúsculas y sin espacios, para comparar títulos."""
    return re.sub(r"[^A-Z0-9%]", "", R.sin_tildes(s).upper().replace("Nº", "N").replace("N°", "N"))


def _centro(w) -> float:
    """Centro horizontal de una palabra."""
    return (w["x0"] + w["x1"]) / 2


def _numero(t: str) -> float | None:
    """'562LBS' → 562 · '18' → 18. Solo si la palabra empieza por número."""
    m = re.match(r"^-?\d+(?:[.,]\d+)?", t)
    return R.a_float(m.group(0)) if m else None


def leer_manifiesto(raw: bytes, pagina: int = 0) -> dict | None:
    """
    Lee un manifiesto digital por casillas. Cada valor sale de la caja a la derecha de su etiqueta, en la misma fila
    (una caja vacía nunca toma el valor de la fila vecina). Devuelve None si la página no es un manifiesto digital.
    {"datos": {campo: valor}, "de_donde": {campo: "etiqueta · fila"}, "dudosos": [campos]}
    """
    filas, ancho = _filas_texto(raw, pagina)
    if not any("MANIFIESTODEPESOYBALANCE" in f["plano"] for f in filas):
        return None
    limite = ancho * 0.51                         # a la derecha de aquí está la gráfica: sus números no son casillas
    d: dict = {}
    origen: dict = {}

    def fila_de(etiqueta, desde=0):
        return next((i for i, f in enumerate(filas) if i >= desde and
                     _pegado("".join(w["t"] for w in f["p"] if w["x0"] < limite)).startswith(etiqueta)), None)

    def valor_derecha(campo, etiqueta, nombre, vacio=None, minimo_x=ancho * 0.40):
        i = fila_de(etiqueta)
        if i is None:
            return
        v = next((n for w in filas[i]["p"] if minimo_x < w["x0"] < limite for n in [_numero(w["t"])] if n is not None), None)
        d[campo] = v if v is not None else vacio
        origen[campo] = f"{nombre} · casilla de la derecha" + (" (vacía)" if v is None else "")

    # --- Encabezado e información general (el valor está debajo de cada título) ---
    i = fila_de("FECHADEELABORACION")
    if i is not None:
        txt = " ".join(w["t"] for w in filas[i]["p"])
        f, h = re.search(r"\d{1,2}/\d{1,2}/\d{4}", txt), re.search(r"\b\d{1,2}:\d{2}\b", txt)
        d["fecha"], d["hora_min"] = R.parse_fecha(f.group(0)) if f else None, R.parse_hora(h.group(0)) if h else None
        origen["fecha"] = origen["hora_min"] = "Fecha de elaboración"
    i = next((k for k, f in enumerate(filas) if "VLO" in f["plano"] and "REGISTRO" in f["plano"]), None)
    if i is not None and i + 1 < len(filas):
        titulos = {}
        for w in filas[i]["p"]:
            t = _pegado(w["t"])
            for clave, campo in (("VLO", "numero_vuelo"), ("ORIGEN", "origen"), ("DESTINO", "destino"), ("REGISTRO", "matricula")):
                if t.startswith(clave):
                    titulos[campo] = _centro(w)
        for w in filas[i + 1]["p"]:
            if not titulos:
                break
            campo = min(titulos, key=lambda c: abs(titulos[c] - _centro(w)))
            if abs(titulos[campo] - _centro(w)) < 30 and campo not in d:
                d[campo] = {"numero_vuelo": lambda t: R.solo_digitos(t) or None, "matricula": lambda t: R.norm_matricula(t) or None}.get(
                    campo, lambda t: R.norm_iata(t) or None)(w["t"])
                origen[campo] = "Información general"
    i = fila_de("PILOTO")
    if i is not None:
        corte = next((w["x0"] for w in filas[i]["p"] if _pegado(w["t"]).startswith("COPILOTO")), ancho)
        izq = " ".join(w["t"] for w in filas[i]["p"] if w["x0"] < corte and not _pegado(w["t"]) == "PILOTO")
        der = " ".join(w["t"] for w in filas[i]["p"] if w["x0"] > corte and not _pegado(w["t"]) == "COPILOTO")
        d["piloto_nombre"], d["copiloto_nombre"] = izq or None, der or None
        origen["piloto_nombre"], origen["copiloto_nombre"] = "Piloto", "Copiloto"

    # --- Estadística de pasajeros ---
    valor_derecha("pax_total", "PASAJEROSABORDO", "PASAJEROS A BORDO")
    valor_derecha("tripadis", "TRIPADIABORDO", "TRIPADI A BORDO", 0)
    valor_derecha("pax_transito", "EXENTOSPORTRANSITO", "EXENTOS POR TRÁNSITOS", 0)
    valor_derecha("pagan", "PAGAN", "PAGAN")
    valor_derecha("combustible_basico_lbs", "COMBUSTIBLEBASICO", "COMBUSTIBLE BÁSICO")

    # --- Tablas ZONA (pasajeros) y ZONA (bodegas): el valor se asigna a la columna cuyo título está encima ---
    def tabla(encabezados: dict, etiquetas: dict, nombre_tabla: str, vacio=0):
        k = next((n for n, f in enumerate(filas) if all(any(_pegado(w["t"]).startswith(e) for w in f["p"]) for e in encabezados)), None)
        if k is None:
            return
        centros = {e: _centro(next(w for w in filas[k]["p"] if _pegado(w["t"]).startswith(e))) for e in encabezados}
        for etq, sufijos in etiquetas.items():
            j = fila_de(etq, k + 1)
            if j is None:
                continue
            nums = [(n, w) for w in filas[j]["p"] if w["x0"] < limite for n in [_numero(w["t"])] if n is not None]
            for e, campo in sufijos.items():
                cerca = [(abs(_centro(w) - centros[e]), n) for n, w in nums if abs(_centro(w) - centros[e]) < 17]
                d[campo] = min(cerca)[1] if cerca else vacio
                origen[campo] = f"{nombre_tabla} · fila {etq.title()} · columna {e.title()}"

    tabla({"ADULTO": 1, "NIMED": 1, "NIBRA": 1}, {"TOTAL": {"ADULTO": "zona_adulto", "NIMED": "zona_nimed", "NIBRA": "bebes"}},
          "Tabla de zonas")
    tabla({"CAPACIDAD": 1, "EQUIPAJE": 1, "CARGA": 1, "TOTAL": 1},
          {"BODEGAPPAL": {"EQUIPAJE": "bodega_equipaje_lb", "CARGA": "bodega_carga_lb", "TOTAL": "_bodega_total"},
           "POD": {"EQUIPAJE": "pod_equipaje_lb", "CARGA": "pod_carga_lb", "TOTAL": "_pod_total"}}, "Tabla de bodegas")
    valor_derecha("peso_equipaje_lb", "PESODEEQUIPAJE", "PESO DE EQUIPAJE", None, ancho * 0.26)
    valor_derecha("peso_carga_lb", "PESODECARGA", "PESO DE CARGA", None, ancho * 0.26)

    for c in ("pax_total", "tripadis", "pax_transito", "pagan", "zona_adulto", "zona_nimed", "bebes"):
        d[c] = R.a_int(d.get(c))
    dudosos = [c for c in ("fecha", "numero_vuelo", "origen", "destino", "matricula", "pax_total", "pagan", "bodega_carga_lb",
                           "pod_carga_lb") if d.get(c) is None]
    return {"datos": d, "de_donde": origen, "dudosos": dudosos}
