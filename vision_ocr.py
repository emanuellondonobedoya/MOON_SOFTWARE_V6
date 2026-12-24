# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Visión artificial y evidencias (vision_ocr.py)

  * Carga segura de imágenes (tamaño, formato, bombas de descompresión, rotación EXIF, re-codificación JPEG
    que elimina metadatos y cualquier contenido incrustado).
  * Filtro anti-borrosidad capa 1 (solo Pillow + NumPy): resolución mínima, varianza del Laplaciano 2D,
    brillo y contraste sobre el área del documento.
  * Capa 2: lectura con Claude Vision. El Libro de Vuelo MO-A3-004 se divide en 3 zonas ampliadas
    (encabezado/motores, tabla de tramos y tripulación/mantenimiento) que se leen en paralelo.
  * Los documentos se guardan en evidencias/AAAA/MM_Mes/DD/{Recibos de combustible|Libros de vuelo|Manifiestos de vuelo}/ con un
    nombre fácil de entender (Recibo_de_combustible_2026-10-31_0643_HK4803_1.jpg), escritura atómica y huella SHA-256.
  * PDF: el manifiesto digital se lee sin IA (lector_pdf.py); los escaneados se convierten en imagen y se leen con IA.
Si ANTHROPIC_API_KEY no está configurada o falla la conexión, todo sigue funcionando en modo manual asistido.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import logging
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

import database as db
import lector_pdf as PDF
import rules_engine as R

log = logging.getLogger("moon.vision")

Image.MAX_IMAGE_PIXELS = 80_000_000          # protección contra bombas de descompresión
MAX_BYTES = 25 * 1024 * 1024
FORMATOS_PERMITIDOS = {"JPEG", "PNG", "WEBP", "MPO", "BMP", "TIFF"}

TIPOS_DOC = {
    "COMB": {"prefijo": "Recibo_de_combustible", "carpeta": "Recibos de combustible", "nombre": "Recibo de combustible", "icono": "⛽"},
    "FV": {"prefijo": "Manifiesto_de_vuelo", "carpeta": "Manifiestos de vuelo", "nombre": "Manifiesto de vuelo", "icono": "🧾"},
    "LV": {"prefijo": "Libro_de_vuelo", "carpeta": "Libros de vuelo", "nombre": "Libro de vuelo", "icono": "📘"},
}
MODELOS_RESPALDO = ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"]


class ImagenInvalida(Exception):
    """El archivo no es una imagen o está dañado."""
    pass


# ============================================================
# Carga segura y calidad (capa 1: Pillow + NumPy, sin OpenCV)
# ============================================================
def abrir_imagen(raw: bytes) -> Image.Image:
    """Abre y endereza una foto; rechaza lo que no sea una imagen."""
    if not raw:
        raise ImagenInvalida("El archivo está vacío.")
    if len(raw) > MAX_BYTES:
        raise ImagenInvalida("La imagen supera 25 MB. Tómala de nuevo con menor resolución.")
    try:
        with Image.open(io.BytesIO(raw)) as prueba:
            formato = prueba.format
            prueba.verify()
        if formato not in FORMATOS_PERMITIDOS:
            raise ImagenInvalida(f"Formato {formato} no permitido. Usa JPG o PNG.")
        img = Image.open(io.BytesIO(raw))
        img.load()
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            fondo = Image.new("RGB", img.size, (255, 255, 255))
            img = img.convert("RGBA")
            fondo.paste(img, mask=img.split()[-1])
            return fondo
        return img.convert("RGB")
    except ImagenInvalida:
        raise
    except Image.DecompressionBombError:
        raise ImagenInvalida("La imagen es demasiado grande para procesarla con seguridad.") from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise ImagenInvalida("No se pudo abrir la imagen. Usa una foto JPG o PNG.") from None


def recorte_documento(img: Image.Image) -> tuple[Image.Image, tuple]:
    """Elimina bordes oscuros (pantallazos, mesa, carpeta) para analizar solo el papel."""
    gris = np.asarray(img.convert("L").resize((max(1, img.width // 4), max(1, img.height // 4))), dtype=np.float32)
    filas = np.where(gris.mean(axis=1) > 110)[0]
    if len(filas) < gris.shape[0] * 0.2:
        return img, (0, 0, img.width, img.height)
    banda = gris[filas.min():filas.max() + 1, :]
    cols = np.where(banda.mean(axis=0) > 110)[0]
    if len(cols) < gris.shape[1] * 0.2:
        return img, (0, 0, img.width, img.height)
    caja = (int(cols.min() * 4), int(filas.min() * 4), min(img.width, int((cols.max() + 1) * 4)),
            min(img.height, int((filas.max() + 1) * 4)))
    if (caja[2] - caja[0]) * (caja[3] - caja[1]) < 0.25 * img.width * img.height:
        return img, (0, 0, img.width, img.height)
    return img.crop(caja), caja


def varianza_laplaciana(gris: np.ndarray) -> float:
    """Varianza del Laplaciano 2D (kernel 0,1,0 / 1,-4,1 / 0,1,0) con NumPy puro."""
    g = gris.astype(np.float32)
    lap = (-4.0 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:])
    return float(lap.var())


def evaluar_calidad(img: Image.Image, min_lado: int = 800, umbral_nitidez: float = 45.0) -> dict:
    """Dice si la foto está nítida y con buena luz."""
    ancho, alto = img.size
    doc, _ = recorte_documento(img)
    ref = doc.copy()
    ref.thumbnail((1400, 1400))                      # escala de referencia para que el umbral sea estable
    gris = np.asarray(ref.convert("L"), dtype=np.float32)
    nitidez = varianza_laplaciana(gris)
    brillo, contraste = float(gris.mean()), float(gris.std())
    motivos = []
    if max(ancho, alto) < int(min_lado):
        motivos.append(f"Resolución insuficiente ({max(ancho, alto)} px). Se requieren al menos {int(min_lado)} px en el lado mayor.")
    if nitidez < float(umbral_nitidez):
        motivos.append("La foto está borrosa o movida. Apoya los codos, enfoca el papel y repite la foto.")
    if brillo < 60:
        motivos.append("La foto está muy oscura. Busca más luz o activa el flash.")
    if brillo > 248:
        motivos.append("La foto está sobreexpuesta (demasiada luz). Evita reflejos directos.")
    if contraste < 18:
        motivos.append("La foto tiene muy poco contraste: el texto no se distingue del fondo.")
    return {"ok": not motivos, "motivos": motivos, "ancho": ancho, "alto": alto, "nitidez": round(nitidez, 1),
            "brillo": round(brillo, 1), "contraste": round(contraste, 1)}


def jpeg_bytes(img: Image.Image, lado_max: int = 2200, calidad: int = 90) -> bytes:
    """Re-codifica a JPEG limpio (sin EXIF ni datos incrustados)."""
    copia = img.copy()
    copia.thumbnail((lado_max, lado_max), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    copia.convert("RGB").save(buf, "JPEG", quality=calidad, optimize=True)
    return buf.getvalue()


def zonas_libro(img: Image.Image) -> dict:
    """Recorte inteligente por zonas del Libro de Vuelo MO-A3-004 (con solapes para no cortar filas)."""
    doc, _ = recorte_documento(img)
    w, h = doc.size
    definicion = {"encabezado": (0.0, 0.34), "tramos": (0.14, 0.56), "tripulacion_oma": (0.40, 1.0)}
    zonas = {}
    for nombre, (y0, y1) in definicion.items():
        z = doc.crop((0, int(h * y0), w, int(h * y1)))
        if z.width < 1800:
            factor = min(2.5, 1800 / max(1, z.width))
            z = z.resize((int(z.width * factor), int(z.height * factor)), Image.Resampling.LANCZOS)
        zonas[nombre] = z
    return zonas


# ============================================================
# Evidencias seriadas
# ============================================================
def carpeta_evidencia(tipo: str, fecha) -> Path:
    """Carpeta donde se guarda según tipo y fecha."""
    f = R.parse_fecha(fecha) or db.hoy()
    return db.EVIDENCIAS_DIR / f"{f.year:04d}" / f"{f.month:02d}_{R.MESES_ES[f.month]}" / f"{f.day:02d}" / TIPOS_DOC[tipo]["carpeta"]


def nombre_evidencia(tipo, fecha, hora_min, matricula, seq, charter, ext="jpg") -> str:
    """Nombre legible. Ejemplo: Manifiesto_de_vuelo_2026-12-17_1040_HK4844_1.pdf (los chárter terminan en _charter)."""
    f = R.parse_fecha(fecha) or db.hoy()
    hhmm = f"{int(hora_min) // 60:02d}{int(hora_min) % 60:02d}" if not R.es_vacio(hora_min) else "0000"
    mat = re.sub(r"[^A-Z0-9]", "", R.matricula_compacta(matricula)) or "SIN-MATRICULA"
    return f"{TIPOS_DOC[tipo]['prefijo']}_{f:%Y-%m-%d}_{hhmm}_{mat}_{int(seq)}{'_charter' if charter else ''}.{ext}"


def ruta_segura(rel) -> Path | None:
    """Resuelve una ruta relativa SOLO si queda dentro de DATA_DIR (evita path traversal)."""
    if R.es_vacio(rel):
        return None
    try:
        p = (db.DATA_DIR / str(rel)).resolve()
        p.relative_to(db.DATA_DIR)
        return p
    except (ValueError, OSError):
        return None


def guardar_evidencia(jpeg: bytes, tipo: str, fecha, hora_min, matricula, seq: int, charter: bool, ext: str = "jpg") -> dict:
    """Guarda la foto o el PDF con su huella SHA-256."""
    carpeta = carpeta_evidencia(tipo, fecha)
    carpeta.mkdir(parents=True, exist_ok=True)
    seq = max(1, int(seq or 1))
    while True:
        nombre = nombre_evidencia(tipo, fecha, hora_min, matricula, seq, charter, ext)
        destino = carpeta / nombre
        if not destino.exists():
            break
        seq += 1
    fd, tmp = tempfile.mkstemp(dir=carpeta, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(jpeg)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, destino)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    sha = hashlib.sha256(destino.read_bytes()).hexdigest()
    if sha != hashlib.sha256(jpeg).hexdigest():
        destino.unlink(missing_ok=True)
        raise IOError("La verificación de integridad del archivo falló. Intente de nuevo.")
    return {"ruta_archivo": str(destino.relative_to(db.DATA_DIR)).replace("\\", "/"), "sha256": sha, "nombre": nombre, "seq": seq}


def eliminar_evidencia(rel):
    """Borra un archivo guardado."""
    p = ruta_segura(rel)
    if p and p.is_file():
        p.unlink(missing_ok=True)


def leer_evidencia(rel) -> bytes | None:
    """Contenido de un archivo guardado, o None."""
    p = ruta_segura(rel)
    return p.read_bytes() if p and p.is_file() else None


def verificar_evidencia(rel, sha) -> str:
    """¿El archivo sigue igual que cuando se guardó?"""
    p = ruta_segura(rel)
    if not p or not p.is_file():
        return "FALTANTE"
    if sha and hashlib.sha256(p.read_bytes()).hexdigest() != sha:
        return "ALTERADA"
    return "OK"


def guardar_archivo_privado(contenido: bytes, subcarpeta: str, ext: str) -> str:
    """Guarda un archivo con nombre aleatorio (fotos de perfil, adjuntos de solicitudes y del buzón). Devuelve la ruta relativa."""
    import secrets
    carpeta = db.DATA_DIR / subcarpeta
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / f"{secrets.token_hex(12)}.{ext}"
    destino.write_bytes(contenido)
    return str(destino.relative_to(db.DATA_DIR)).replace("\\", "/")


def limpiar_adjunto(raw: bytes) -> tuple[bytes, str]:
    """Deja el adjunto SIN metadatos (autor, GPS, cámara, fechas): las fotos se re-codifican y los PDF se rearman solo
    con la imagen de sus páginas. Devuelve (contenido, extensión)."""
    if PDF.es_pdf(raw):
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(raw)
        try:
            n = len(doc)
        finally:
            doc.close()
        if n > 30:
            raise ImagenInvalida("El PDF adjunto tiene más de 30 páginas.")
        return PDF.pdf_desde_imagenes([PDF.imagen_pagina(raw, i, 130) for i in range(n)]), "pdf"
    return jpeg_bytes(abrir_imagen(raw), 2000, 85), "jpg"


def paginas_documento(raw: bytes, nombre: str) -> list[dict]:
    """
    Separa lo que subió la persona en documentos: una foto = 1 documento; un PDF = 1 documento por página con información.
    Cada uno trae: raw (lo que se archiva), ext, jpeg (para ver y leer), pagina, paginas, sha_origen, digital (PDF con texto).
    """
    if not raw:
        raise ImagenInvalida("El archivo está vacío.")
    if len(raw) > MAX_BYTES:
        raise ImagenInvalida("El archivo supera 25 MB. Súbalo por partes o con menor resolución.")
    huella = hashlib.sha256(raw).hexdigest()
    if not PDF.es_pdf(raw):
        jpeg = jpeg_bytes(abrir_imagen(raw))
        return [{"raw": jpeg, "ext": "jpg", "jpeg": jpeg, "pagina": 1, "paginas": 1, "sha_origen": f"{huella}#1", "digital": False,
                 "nombre": nombre}]
    utiles = PDF.paginas_utiles(raw)
    out = []
    for i in utiles:
        digital = len(PDF.texto_pagina(raw, i).strip()) > 200
        out.append({"raw": raw if len(utiles) == 1 else PDF.separar_pagina(raw, i), "ext": "pdf",
                    "jpeg": jpeg_bytes(PDF.imagen_pagina(raw, i, 200)), "pagina": i + 1, "paginas": len(utiles),
                    "sha_origen": f"{huella}#{i + 1}", "digital": digital, "nombre": nombre})
    return out


def iata_conocidos() -> set:
    """Aeropuertos que la empresa usa: catálogo de vuelos, rutas de pilotos, aeropuertos registrados y vuelos anteriores."""
    q = ("SELECT origen a FROM catalogo_rutas UNION SELECT destino FROM catalogo_rutas UNION SELECT origen FROM tiempos_ruta_pilotos "
         "UNION SELECT iata FROM aeropuertos UNION SELECT origen FROM operaciones_plano WHERE eliminado=0 "
         "UNION SELECT destino FROM operaciones_plano WHERE eliminado=0")
    base = {"EOH", "CAQ", "BSC", "UIB", "APO", "NQU", "CLO", "CRC", "EBG", "SJE", "BBA", "ACD", "PSO", "ECH", "CAO", "PSC", "UIS",
            "LPD", "MTB"}
    return base | {r["a"] for r in db.consulta(q) if r["a"] and len(r["a"]) == 3}


# ============================================================
# Claude Vision (capa 2)
# ============================================================
def modelo_configurado() -> str:
    """Prioridad: parámetro de Gerencia → variable ANTHROPIC_MODEL → modelo descubierto en la cuenta → recomendado."""
    try:
        param = R.texto(db.get_param("ia_modelo"))
        descubierto = R.texto(db.get_meta("ia_modelo_descubierto"))
    except Exception:
        param = descubierto = ""
    return param or str(db.secret("ANTHROPIC_MODEL", "") or "") or descubierto or MODELOS_RESPALDO[0]


def _cliente():
    """Conexión con el servicio de IA."""
    import anthropic
    return anthropic.Anthropic(api_key=db.secret("ANTHROPIC_API_KEY"), timeout=90.0, max_retries=2)


def modelos_disponibles() -> tuple[list[str], str | None]:
    """Modelos habilitados en la cuenta de Anthropic (API de modelos). ([], mensaje) si no se puede consultar."""
    ok, msg = ia_disponible()
    if not ok:
        return [], msg
    try:
        return [m.id for m in _cliente().models.list(limit=100)], None
    except Exception as exc:  # sin red, clave inválida, etc.
        log.warning("No se pudo listar modelos: %s", exc)
        return [], "No se pudo consultar la lista de modelos de la cuenta."


def _descubrir_modelo(excluir: set) -> str | None:
    """Si los modelos configurados fueron retirados, elige el más reciente disponible (Sonnet → Opus → Haiku)."""
    ids, _ = modelos_disponibles()
    for familia in ("sonnet", "opus", "haiku"):
        for i in ids:
            if familia in i and i not in excluir:
                try:
                    db.set_meta("ia_modelo_descubierto", i)
                except Exception:
                    pass
                return i
    return None


def probar_ia() -> tuple[bool, str]:
    """Prueba la conexión con la IA."""
    texto, err = _llamar([{"type": "text", "text": "Responde solamente con la palabra OK."}], 10,
                         "Eres una prueba de conexión.")
    if err:
        return False, err
    return True, f"Conexión correcta con {modelo_configurado()} (respuesta: {R.texto(texto)[:20]})."


def ia_disponible() -> tuple[bool, str]:
    """¿Hay IA configurada? Devuelve (sí o no, mensaje)."""
    if not db.secret("ANTHROPIC_API_KEY"):
        return False, "La lectura automática no está configurada (falta ANTHROPIC_API_KEY). Puedes registrar los datos a mano."
    if importlib.util.find_spec("anthropic") is None:
        return False, "Falta instalar la librería anthropic. Puedes registrar los datos a mano."
    return True, f"Lectura automática activa ({modelo_configurado()})."


def extraer_json(texto: str) -> dict:
    """Saca los datos de la respuesta de la IA."""
    if not texto:
        return {}
    limpio = re.sub(r"```(?:json)?", "", texto)
    ini, fin = limpio.find("{"), limpio.rfind("}")
    if ini < 0 or fin <= ini:
        return {}
    try:
        r = json.loads(limpio[ini:fin + 1])
        return r if isinstance(r, dict) else {}
    except json.JSONDecodeError:
        return {}


def _llamar(contenido: list, max_tokens: int, system: str) -> tuple[str | None, str | None]:
    """Pide algo a la IA y prueba otro modelo si el primero no está. Devuelve (texto, error)."""
    ok, msg = ia_disponible()
    if not ok:
        return None, msg
    import anthropic
    cliente = _cliente()
    modelos = [modelo_configurado()] + [m for m in MODELOS_RESPALDO if m != modelo_configurado()]
    ultimo_error, probados, descubrir = None, set(), True
    while modelos:
        modelo = modelos.pop(0)
        probados.add(modelo)
        try:
            r = cliente.messages.create(model=modelo, max_tokens=max_tokens, system=system,
                                        messages=[{"role": "user", "content": contenido}])
            texto = "".join(getattr(b, "text", "") for b in r.content if getattr(b, "type", "") == "text")
            return texto, None
        except anthropic.NotFoundError:
            ultimo_error = f"Modelo {modelo} no disponible en la cuenta."
            log.warning("Modelo %s no disponible", modelo)
            if not modelos and descubrir:
                descubrir = False
                nuevo = _descubrir_modelo(probados)
                if nuevo:
                    modelos.append(nuevo)
            continue
        except anthropic.AuthenticationError:
            return None, "La clave ANTHROPIC_API_KEY no es válida. Registra los datos a mano y avisa a Gerencia."
        except (anthropic.APIConnectionError, anthropic.APITimeoutError):
            return None, "No hubo conexión con la lectura automática. Intenta de nuevo o registra a mano."
        except anthropic.RateLimitError:
            return None, "La lectura automática está saturada en este momento. Intenta en un minuto o registra a mano."
        except anthropic.APIStatusError as e:
            log.warning("Error de API Claude: %s", e)
            ultimo_error = "El servicio de lectura respondió con un error. Registra los datos a mano."
            if getattr(e, "status_code", 500) == 400:
                continue
            return None, ultimo_error
        except Exception:
            log.exception("Fallo inesperado en Claude")
            return None, "Fallo inesperado en la lectura automática. Registra los datos a mano."
    return None, ultimo_error or "No fue posible usar la lectura automática."


SISTEMA_JSON = ("Eres un digitador experto en documentos aeronáuticos colombianos de Moon Aerolínea. "
                "Respondes ÚNICAMENTE con un objeto JSON válido, sin texto adicional ni bloques de código. "
                "Nunca inventas datos: si un valor no se ve o no aparece, usas null.")


def llamar_claude_json(imagenes: list[bytes], prompt: str, max_tokens: int = 4096) -> tuple[dict | None, str | None]:
    """Lee imágenes y devuelve datos ordenados."""
    contenido = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                              "data": base64.b64encode(b).decode()}} for b in imagenes]
    contenido.append({"type": "text", "text": prompt})
    texto, err = _llamar(contenido, max_tokens, SISTEMA_JSON)
    if err:
        return None, err
    datos = extraer_json(texto)
    if not datos:
        return None, "No pude interpretar el documento. Repite la foto más recta y con buena luz."
    return datos, None


def llamar_claude_texto(prompt: str, max_tokens: int = 2500) -> tuple[str | None, str | None]:
    """Pide un texto a la IA."""
    return _llamar([{"type": "text", "text": prompt}], max_tokens,
                   "Eres revisor fiscal y auditor aeronáutico de Moon Aerolínea. Escribes en español claro, "
                   "concreto y profesional, con recomendaciones accionables. No inventas cifras.")


_REGLAS = """
Reglas obligatorias:
1. No inventes datos. Si una casilla está vacía, tiene un guion "-" o no se lee, usa null.
2. Horas del día en formato "HH:MM" (24 h) tal como están escritas. Duraciones en "H:MM".
3. Números con punto decimal, sin separadores de miles.
4. "campos_dudosos": lista con los nombres exactos de los campos que no puedas leer con seguridad
   (para tramos usa la forma "tramos[0].hora_salida", índice desde 0).
5. Si la imagen está borrosa, cortada, es otro documento o no se pueden leer los datos esenciales responde
   {"exito": false, "motivo_error": "<mensaje breve y amable explicando qué falló y cómo repetir la foto>"}.
"""

PROMPT_COMBUSTIBLE = """Analiza el RECIBO / TIQUETE DE ENTREGA de combustible de aviación (Terpel u otro proveedor).
El documento tiene CUATRO ZONAS distintas. No mezcles datos entre zonas:
 ZONA 1 · Casillas de arriba, escritas a mano: AEROPUERTO, IATA, CIUDAD, DÍA, MES, AÑO, CLIENTE, MATRÍCULA AVIÓN, TIPO DE AVIÓN,
          VUELO No., DESTINO.
 ZONA 2 · TIRA IMPRESA POR EL MEDIDOR (letra de impresora, en el centro; empieza por ORGANIZACION TERPEL). Trae las líneas
          "INICIAR <fecha> <hora>" y "FINALIZAR <fecha> <hora>", NUMERO DE BOLETO, PRODUCTO y BRUTO ENTREGADO GAL.
 ZONA 3 · NOMBRE OPERADOR y CÓDIGO: es el EMPLEADO DEL PROVEEDOR de combustible. NUNCA es el piloto.
 ZONA 4 · NOMBRE DEL PILOTO O REPRESENTANTE y NÚMERO DE IDENTIFICACIÓN: es la persona de la aerolínea.
Devuelve:
{"exito": true, "motivo_error": "",
 "recibo": "número del 'TIQUETE DE ENTREGA No.' (arriba, ej. 02-1234567)",
 "proveedor": "TERPEL, ENERGIZAR, CODIS u otro nombre de la empresa que vende el combustible",
 "medidor_iniciar": "ZONA 2: copia la línea INICIAR completa, ej. 'Oct 31, 2026 06:43:47'. null si la tira no se ve",
 "medidor_finalizar": "ZONA 2: copia la línea FINALIZAR completa. null si no se ve",
 "numero_boleto": "ZONA 2: NUMERO DE BOLETO",
 "fecha": "ZONA 1: AAAA-MM-DD con DÍA / MES / AÑO",
 "estacion": "ZONA 1: casilla IATA (ej. EOH)",
 "ciudad": "ZONA 1: casilla CIUDAD",
 "matricula": "ZONA 1: MATRÍCULA AVIÓN (ej. HK-4803)",
 "tipo_aeronave": "ZONA 1: TIPO DE AVIÓN",
 "numero_vuelo": "ZONA 1: casilla VUELO No. — null si la casilla está vacía",
 "destino": "ZONA 1: casilla DESTINO (código de 3 letras)",
 "producto": "JET A1 o AVGAS 100LL",
 "galones": número de VOLUMEN ENTREGADO, "galones_medidor": número de BRUTO ENTREGADO GAL de la ZONA 2,
 "unidad": "GAL" o "LT",
 "operador_nombre": "ZONA 3: NOMBRE OPERADOR", "operador_codigo": "ZONA 3: CÓDIGO",
 "piloto_nombre": "ZONA 4: NOMBRE DEL PILOTO O REPRESENTANTE",
 "piloto_identificacion": "ZONA 4: NÚMERO DE IDENTIFICACIÓN (6 a 10 dígitos)",
 "campos_dudosos": []}
Cuidado con estos errores frecuentes:
 - Las casillas "HORA LLEGADA / CONEXIÓN / INICIO / FINAL" con el texto gris "hh:mm" están VACÍAS: no son la hora.
 - Un nombre escrito a mano sobre la tira (por ejemplo el distribuidor) NO es el destino.
 - Aeropuertos que usa la empresa: {IATA}. Si el destino no se parece a ninguno, agrégalo a campos_dudosos.
Si el volumen entregado no se lee con claridad, devuelve los demás datos, pon galones en null y agrégalo a campos_dudosos.
""" + _REGLAS

PROMPT_LV_ENCABEZADO = """Primera imagen: LIBRO DE VUELO MO-A3-004 completo (contexto). Segunda imagen: ZONA AMPLIADA del ENCABEZADO.
Extrae SOLO de la zona ampliada:
{"exito": true, "motivo_error": "",
 "numero_libro": "número rojo junto a Nº",
 "codigo_formato": "código arriba a la derecha (ej. MO-A3-004)", "revision": "ej. 3", "fecha_formato": "ej. 12-12-2024",
 "fecha": "AAAA-MM-DD (casilla FECHA, escrita a mano como DD/MM/AAAA)",
 "matricula": "A/C REG (ej. HK-4854)",
 "escrito_por": "ESCRITO POR",
 "parametros_motor": [{"motor": 1, "torque": n, "prop_rpm": n, "itt": n, "fuel_flow": n, "fuel_press": n, "oil_press": n, "oil_temp": n}],
 "oat": n, "altitud": n, "velocidad": "texto",
 "horas_totales": n, "ciclos_totales": n, "proxima_inspeccion": "texto",
 "campos_dudosos": []}
""" + _REGLAS

PROMPT_LV_TRAMOS = """Primera imagen: LIBRO DE VUELO MO-A3-004 completo (contexto). Segunda imagen: ZONA AMPLIADA de la TABLA DE TRAMOS.
Columnas de izquierda a derecha: VUELO NÚMERO, ORIGEN, DESTINO, GLS. COMB. (galones tanqueados), RECIBO COMBUSTIBLE,
LBS COMB TOTAL, PAX TOTAL, PAX TTO (tránsito), HORA SALIDA, HORA DESPEGUE, HORA ATERRIZAJE, HORA LLEGADA, TIEMPO VUELO,
TIEMPO NOCTURNO, TIEMPO INSTRUM., TIEMPO TOTAL, LBS COMB LLEGADA, LBS COMB USADO. Al final está la fila TOTALES.
Números de vuelo que existen en el catálogo: {VUELOS}. También es válido el número de la matrícula (vuelo chárter).
Aeropuertos que usa la empresa: {IATA}. Elige el valor del catálogo que coincide con lo escrito; si lo escrito no coincide con
ninguno, escribe lo que ves y agrégalo a campos_dudosos. Un "9" y un "7" manuscritos se confunden: 49xx casi siempre es 47xx.
TIEMPO VUELO = aterrizaje − despegue. TIEMPO TOTAL = llegada − salida: úsalo para comprobar tu lectura, sin cambiar lo escrito.
Lee cada fila escrita a mano (ignora filas vacías o tachadas con una línea diagonal) y devuelve:
{"exito": true, "motivo_error": "",
 "tramos": [{"vuelo_numero": "4718", "origen": "EOH", "destino": "EBG", "gls_combustible": 90, "recibo_combustible": "EOH Nº56923",
   "lbs_comb_total": 1600, "pax_total": 8, "pax_transito": null, "hora_salida": "05:55", "hora_despegue": "06:00",
   "hora_aterrizaje": "06:26", "hora_llegada": "06:29", "tiempo_vuelo": "0:26", "tiempo_nocturno": "0:05",
   "tiempo_instrumentos": "0:15", "tiempo_total": "0:34", "lbs_comb_llegada": 1200, "lbs_comb_usado": 400}],
 "totales": {"tiempo_vuelo": "H:MM", "tiempo_nocturno": "H:MM", "tiempo_instrumentos": "H:MM", "tiempo_total": "H:MM",
   "lbs_comb_llegada": n, "lbs_comb_usado": n},
 "campos_dudosos": []}
(El ejemplo solo ilustra el formato; extrae los valores reales de la imagen.)
""" + _REGLAS

PROMPT_LV_TRIPULACION = """Primera imagen: LIBRO DE VUELO MO-A3-004 completo (contexto). Segunda imagen: ZONA AMPLIADA de TRIPULACIÓN y MANTENIMIENTO.
Extrae SOLO de la zona ampliada:
{"exito": true, "motivo_error": "",
 "piloto": {"nombre": "fila PILOTO/INSTRUCTOR", "licencia": "texto completo de la licencia (ej. PTL 1000123456)"},
 "copiloto": {"nombre": "fila COPILOTO/INSTRUCTOR", "licencia": "texto (ej. PCA 7912)"},
 "observaciones_tripulacion": "texto",
 "mantenimiento": [{"item": "ej. 1/M", "reporte": "texto REPORTE", "accion_correctiva": "texto ACCIÓN CORRECTIVA",
   "pn_on": "", "sn_on": "", "pn_off": "", "sn_off": "", "posicion": "LH/RH", "rii": "SI/NO/null",
   "tecnico_nombre": "", "tecnico_licencia": "", "base": ""}],
 "campos_dudosos": []}
Si el bloque de mantenimiento está vacío devuelve "mantenimiento": [].
""" + _REGLAS

PROMPT_FICHA = """Analiza el MANIFIESTO DE PESO Y BALANCE (MO-A10-003) de Moon Aerolínea.
Regla principal: cada valor se toma de la caja que está A LA DERECHA de su etiqueta, EN LA MISMA FILA. Si la caja está vacía
responde null; NUNCA uses el valor de la fila de arriba o de abajo. Las firmas y rayones a mano no son datos.
Puede contener uno o varios vuelos. Para cada vuelo extrae solo números, sin "LBS", "PAX" ni "TRIPADI":
{"exito": true, "motivo_error": "",
 "vuelos": [{"fecha": "AAAA-MM-DD (FECHA DE ELABORACIÓN)", "hora": "HH:MM (a la derecha de la fecha)",
   "numero_vuelo": "debajo de Nº VLO", "origen": "debajo de ORIGEN", "destino": "debajo de DESTINO", "matricula": "debajo de REGISTRO",
   "piloto": "PILOTO", "copiloto": "COPILOTO",
   "pax_total": n (PASAJEROS A BORDO), "tripadis": n (TRIPADI A BORDO), "pax_transito": n (EXENTOS POR TRÁNSITOS), "pagan": n (PAGAN),
   "zona_adulto": n, "zona_nimed": n, "bebes": n (tabla ZONA, fila TOTAL, columnas ADULTO, NIMED y NIBRA),
   "bodega_equipaje_lb": n, "bodega_carga_lb": n (fila BODEGA PPAL, columnas EQUIPAJE y CARGA),
   "pod_equipaje_lb": n, "pod_carga_lb": n (fila POD, columnas EQUIPAJE y CARGA),
   "peso_carga_lb": n (CÁLCULOS DE PESO, PESO DE CARGA, columna LBS), "peso_equipaje_lb": n (PESO DE EQUIPAJE, columna LBS),
   "combustible_basico_lbs": n (COMBUSTIBLE BÁSICO), "observaciones": "texto o null"}],
 "campos_dudosos": []}
Nunca uses la columna TOTAL ni la columna EQUIPAJE para la carga. No copies el valor de PAGAN en EXENTOS POR TRÁNSITOS.
Para campos_dudosos usa la forma "vuelos[0].pax_total".
""" + _REGLAS


def _contexto(prompt: str) -> str:
    """Completa el prompt con los vuelos del catálogo y los aeropuertos que usa la empresa."""
    vuelos = sorted(db.rutas_dict(), key=lambda x: int(x) if x.isdigit() else 0)
    return prompt.replace("{IATA}", ", ".join(sorted(iata_conocidos()))).replace("{VUELOS}", ", ".join(vuelos) or "(sin catálogo)")


def _dudosos(d) -> list[str]:
    """Campos que la IA leyó con duda."""
    return [str(x) for x in (d.get("campos_dudosos") or []) if R.texto(x)]


def interpretar_medidor(linea) -> tuple:
    """'INICIAR Oct 31, 2026 06:43:47' → (fecha 2026-10-31, minutos 403). (None, None) si no se entiende."""
    t = R.sin_tildes(R.texto(linea)).lower()
    h = re.search(r"(\d{1,2}):(\d{2})(?::\d{2})?\s*(am|pm)?", t)
    f = re.search(r"([a-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})", t)
    fecha = None
    if f:
        mes = R._MESES_TXT.get(f.group(1))
        try:
            fecha = date(int(f.group(3)), mes, int(f.group(2))) if mes else None
        except ValueError:
            fecha = None
    else:
        f2 = re.search(r"\d{1,4}[/-]\d{1,2}[/-]\d{1,4}", t)
        fecha = R.parse_fecha(f2.group(0)) if f2 else None
    return fecha, (R.parse_hora(h.group(0)) if h else None)


def interpretar_tiquete(r: dict, conocidos: set | None = None) -> tuple[dict, list[str]]:
    """Convierte la respuesta de la IA en datos del recibo y agrega dudas donde algo no cuadra. No llama a la IA:
    así se puede probar. Reglas de Contabilidad: la hora sale SOLO de la tira impresa y el piloto no es el operador."""
    dud = _dudosos(r)
    gal = R.a_float(r.get("galones"))
    medidor = R.a_float(r.get("galones_medidor"))
    if gal is None and medidor is not None:
        gal = medidor
        dud.append("galones (tomados de la tira del medidor)")
    elif gal is not None and medidor is not None and abs(gal - medidor) > 1:
        dud.append(f"galones (escrito {gal:g}, medidor {medidor:g})")
    if gal is not None and R.texto(r.get("unidad")).upper().startswith("L"):
        gal = round(gal / R.LITROS_POR_GALON, 1)
        dud.append("galones (convertido de litros)")
    f_ini, h_ini = interpretar_medidor(r.get("medidor_iniciar"))
    f_fin, h_fin = interpretar_medidor(r.get("medidor_finalizar"))
    fecha = R.parse_fecha(r.get("fecha")) or f_ini
    if h_ini is None:
        dud.append("hora_inicio (no se ve la tira del medidor: escríbala a mano)")
    elif h_fin is not None and f_ini == f_fin and h_ini >= h_fin:
        dud.append("hora_inicio (no es menor que la hora final)")
    if f_ini and fecha and f_ini != fecha:
        dud.append(f"fecha (casillas {fecha:%d/%m/%Y}, medidor {f_ini:%d/%m/%Y})")
    ident = R.solo_digitos(r.get("piloto_identificacion"))
    if ident and not 6 <= len(ident) <= 10:
        dud.append("piloto_identificacion (debe tener entre 6 y 10 números)")
    if ident and ident == R.solo_digitos(r.get("operador_codigo")):
        ident = ""
        dud.append("piloto_identificacion (era el código del operador)")
    destino, estacion = R.norm_iata(r.get("destino")) or None, R.norm_iata(r.get("estacion")) or None
    for campo, v in (("destino", destino), ("estacion", estacion)):
        if v and conocidos is not None and v not in conocidos:
            dud.append(f"{campo} ({v} no es un aeropuerto conocido)")
    datos = {"recibo": R.texto(r.get("recibo")) or None, "numero_boleto": R.texto(r.get("numero_boleto")) or None,
             "fecha_consumo": fecha, "hora_min": h_ini, "hora_fin_min": h_fin, "estacion": estacion,
             "matricula": R.norm_matricula(r.get("matricula")) or None, "producto": R.norm_producto(r.get("producto")),
             "destino": destino, "numero_vuelo": R.solo_digitos(r.get("numero_vuelo")) or None, "galones": gal,
             "proveedor": R.sin_tildes(R.texto(r.get("proveedor"))).upper() or None,
             "operador_nombre": R.texto(r.get("operador_nombre")) or None,
             "piloto_nombre": R.texto(r.get("piloto_nombre")) or None, "piloto_cedula": ident or None, "observacion": None}
    return datos, dud


def leer_tiquete(jpeg: bytes) -> dict:
    """Lee un recibo de combustible."""
    r, err = llamar_claude_json([jpeg], _contexto(PROMPT_COMBUSTIBLE), 2048)
    if err:
        return {"exito": False, "motivo_error": err, "ia_fallo": True}
    if not r.get("exito"):
        return {"exito": False, "motivo_error": R.texto(r.get("motivo_error"), "La imagen no es clara. Repite la foto.")}
    datos, dud = interpretar_tiquete(r, iata_conocidos())
    return {"exito": True, "motivo_error": "", "datos": datos, "dudosos": dud, "crudo": r}


_MAPA_TRAMO = {"vuelo_numero": "numero_vuelo", "origen": "origen", "destino": "destino",
               "gls_combustible": "galones_tanqueados", "recibo_combustible": "recibo_combustible",
               "lbs_comb_total": "lbs_comb_salida", "pax_total": "pax_total", "pax_transito": "pax_transito",
               "hora_salida": "hora_salida_min", "hora_despegue": "hora_despegue_min",
               "hora_aterrizaje": "hora_aterrizaje_min", "hora_llegada": "hora_llegada_min",
               "tiempo_vuelo": "tiempo_vuelo_min", "tiempo_nocturno": "tiempo_nocturno_min",
               "tiempo_instrumentos": "tiempo_instrumentos_min", "tiempo_total": "tiempo_total_min",
               "lbs_comb_llegada": "lbs_comb_llegada", "lbs_comb_usado": "lbs_comb_usado"}


def _norm_tramo_ia(t: dict) -> dict:
    """Ordena un tramo leído por la IA."""
    out = {}
    for k_ia, k in _MAPA_TRAMO.items():
        v = t.get(k_ia)
        if k.startswith("hora_"):
            out[k] = R.parse_hora(v)
        elif k.startswith("tiempo_"):
            out[k] = R.parse_duracion(v)
        elif k in ("numero_vuelo",):
            out[k] = R.solo_digitos(v) or None
        elif k in ("origen", "destino"):
            out[k] = R.norm_iata(v) or None
        elif k == "recibo_combustible":
            out[k] = R.texto(v) or None
        elif k in ("pax_total", "pax_transito"):
            out[k] = R.a_int(v)
        else:
            out[k] = R.a_float(v)
    return out


def _traducir_dudoso(d: str) -> str:
    """Nombre entendible de un campo dudoso."""
    for k_ia, k in _MAPA_TRAMO.items():
        d = re.sub(rf"\b{k_ia}\b", k, d)
    return d


def leer_libro(img: Image.Image) -> dict:
    """Lectura del Libro de Vuelo por 3 zonas en paralelo y fusión del resultado."""
    contexto = jpeg_bytes(img, 1500, 85)
    zonas = {n: jpeg_bytes(z, 2400, 90) for n, z in zonas_libro(img).items()}
    tareas = {"encabezado": PROMPT_LV_ENCABEZADO, "tramos": _contexto(PROMPT_LV_TRAMOS), "tripulacion_oma": PROMPT_LV_TRIPULACION}
    with ThreadPoolExecutor(max_workers=3) as ex:
        futuros = {n: ex.submit(llamar_claude_json, [contexto, zonas[n]], p, 4096) for n, p in tareas.items()}
        res = {n: f.result() for n, f in futuros.items()}
    errores = [e for _, e in res.values() if e]
    if len(errores) == 3:
        return {"exito": False, "motivo_error": errores[0], "ia_fallo": True}
    enc, _ = res["encabezado"]
    tra, _ = res["tramos"]
    tri, _ = res["tripulacion_oma"]
    enc, tra, tri = enc or {}, tra or {}, tri or {}
    if tra and not tra.get("exito", True) and not tra.get("tramos"):
        return {"exito": False, "motivo_error": R.texto(tra.get("motivo_error"),
                                                        "No se lee la tabla de tramos. Repite la foto de frente y con buena luz.")}
    dud = [f"encabezado.{x}" for x in _dudosos(enc)] + [_traducir_dudoso(x) for x in _dudosos(tra)] + \
          [f"tripulacion.{x}" for x in _dudosos(tri)]
    for nombre, (_, e) in res.items():
        if e:
            dud.append(f"zona {nombre}: no se pudo leer ({e})")
    tramos = [_norm_tramo_ia(t) for t in (tra.get("tramos") or []) if isinstance(t, dict)]
    tramos = [t for t in tramos if any(v is not None for v in t.values())]
    catalogo, mat = db.rutas_dict(), enc.get("matricula")
    for i, t in enumerate(tramos):          # nunca se cambia solo: se marca para que la persona lo revise
        nro, ch = R.normalizar_nro_vuelo(t.get("numero_vuelo"), mat)
        if catalogo and nro and not ch and nro not in catalogo:
            dud.append(f"tramos[{i}].numero_vuelo")
    tot = tra.get("totales") or {}
    totales = {"tot_tiempo_vuelo_min": R.parse_duracion(tot.get("tiempo_vuelo")),
               "tot_tiempo_nocturno_min": R.parse_duracion(tot.get("tiempo_nocturno")),
               "tot_tiempo_instrumentos_min": R.parse_duracion(tot.get("tiempo_instrumentos")),
               "tot_tiempo_total_min": R.parse_duracion(tot.get("tiempo_total")),
               "tot_lbs_usado": R.a_float(tot.get("lbs_comb_usado"))}
    piloto, copiloto = tri.get("piloto") or {}, tri.get("copiloto") or {}
    cabecera = {"numero_libro": R.solo_digitos(enc.get("numero_libro")) or None, "fecha": R.parse_fecha(enc.get("fecha")),
                "matricula": R.norm_matricula(enc.get("matricula")) or None,
                "piloto_nombre": R.texto(piloto.get("nombre")) or None, "piloto_licencia": R.texto(piloto.get("licencia")) or None,
                "copiloto_nombre": R.texto(copiloto.get("nombre")) or None,
                "copiloto_licencia": R.texto(copiloto.get("licencia")) or None,
                "codigo_formato": R.texto(enc.get("codigo_formato")) or None, "revision_formato": R.texto(enc.get("revision")) or None,
                "fecha_formato": R.texto(enc.get("fecha_formato")) or None, "horas_totales": R.a_float(enc.get("horas_totales")), "ciclos_totales": R.a_int(enc.get("ciclos_totales")),
                "proxima_inspeccion": R.texto(enc.get("proxima_inspeccion")) or None,
                "observaciones": R.texto(tri.get("observaciones_tripulacion")) or None}
    mant = []
    for m in tri.get("mantenimiento") or []:
        if not isinstance(m, dict):
            continue
        item = {k: (R.texto(m.get(k)) or None) for k in ("item", "reporte", "accion_correctiva", "pn_on", "sn_on", "pn_off",
                                                         "sn_off", "posicion", "rii", "tecnico_nombre", "tecnico_licencia", "base")}
        if any(item.values()):
            mant.append(item)
    return {"exito": True, "motivo_error": "", "cabecera": cabecera, "totales": totales, "tramos": tramos,
            "mantenimiento": mant, "parametros_motor": enc.get("parametros_motor") or [], "dudosos": dud,
            "crudo": {"encabezado": enc, "tramos": tra, "tripulacion_oma": tri}}


_CAMPOS_FICHA_NUM = ("pax_total", "tripadis", "pax_transito", "pagan", "zona_adulto", "zona_nimed", "bebes")
_CAMPOS_FICHA_LB = ("bodega_equipaje_lb", "bodega_carga_lb", "pod_equipaje_lb", "pod_carga_lb", "peso_carga_lb", "peso_equipaje_lb",
                    "combustible_basico_lbs")


def leer_ficha(jpeg: bytes) -> dict:
    """Manifiesto escaneado o en foto: lectura con IA por casillas."""
    r, err = llamar_claude_json([jpeg], PROMPT_FICHA, 3000)
    if err:
        return {"exito": False, "motivo_error": err, "ia_fallo": True}
    if not r.get("exito"):
        return {"exito": False, "motivo_error": R.texto(r.get("motivo_error"), "El manifiesto no se lee bien. Repita la foto.")}
    vuelos = []
    for v in r.get("vuelos") or []:
        if not isinstance(v, dict):
            continue
        d = {"fecha": R.parse_fecha(v.get("fecha")), "matricula": R.norm_matricula(v.get("matricula")) or None,
             "numero_vuelo": R.solo_digitos(v.get("numero_vuelo")) or None, "origen": R.norm_iata(v.get("origen")) or None,
             "destino": R.norm_iata(v.get("destino")) or None, "hora_min": R.parse_hora(v.get("hora")),
             "piloto_nombre": R.texto(v.get("piloto")) or None, "copiloto_nombre": R.texto(v.get("copiloto")) or None,
             "observaciones": R.texto(v.get("observaciones")) or None}
        d.update({c: R.a_int(v.get(c)) for c in _CAMPOS_FICHA_NUM})
        d.update({c: R.a_float(v.get(c)) for c in _CAMPOS_FICHA_LB})
        for c in ("tripadis", "pax_transito"):           # caja vacía = 0 (nunca el valor de la fila vecina)
            d[c] = d[c] or 0
        vuelos.append(d)
    if not vuelos:
        return {"exito": False, "motivo_error": "No encontré vuelos en el documento. Puede llenarlo a mano."}
    return {"exito": True, "motivo_error": "", "vuelos": vuelos, "observaciones": None, "dudosos": _dudosos(r), "crudo": r}


def leer_manifiesto_digital(raw_pdf: bytes, pagina: int = 0) -> dict | None:
    """Manifiesto en PDF con texto: se lee exacto, al instante y sin gastar IA. None si no es un manifiesto digital."""
    try:
        r = PDF.leer_manifiesto(raw_pdf, pagina)
    except Exception:
        log.exception("No se pudo leer el texto del PDF")
        return None
    if not r or r["datos"].get("pax_total") is None or not r["datos"].get("numero_vuelo"):
        return None
    return {"exito": True, "motivo_error": "", "vuelos": [r["datos"]], "observaciones": None,
            "dudosos": [f"vuelos[0].{c}" for c in r["dudosos"]], "de_donde": r["de_donde"], "crudo": {"metodo": "TEXTO DEL PDF"}}


def leer_documento(tipo: str, doc: dict) -> dict:
    """Lee un documento de paginas_documento() por el mejor camino: texto del PDF si es un manifiesto digital; si no, IA."""
    if tipo == "FV" and doc.get("digital"):
        r = leer_manifiesto_digital(doc["raw"], doc["pagina"] - 1 if doc["paginas"] == 1 else 0)
        if r:
            db.registrar_lectura(tipo, "TEXTO", True)
            return r
    r = {"COMB": lambda: leer_tiquete(doc["jpeg"]), "LV": lambda: leer_libro(abrir_imagen(doc["jpeg"])),
         "FV": lambda: leer_ficha(doc["jpeg"])}[tipo]()
    if not (r.get("ia_fallo") and not ia_disponible()[0]):
        db.registrar_lectura(tipo, "IA", r.get("exito"), modelo_configurado())
    return r


def jpeg_evidencia(rel) -> bytes | None:
    """Imagen JPEG de un documento guardado, sea foto o PDF (primera página útil). None si no existe o está dañado."""
    raw = leer_evidencia(rel)
    if not raw:
        return None
    if PDF.es_pdf(raw):
        try:
            return jpeg_bytes(PDF.imagen_pagina(raw, PDF.paginas_utiles(raw)[0], 170))
        except Exception:
            return None
    return raw


def releer_documento(tipo: str, rel: str) -> dict:
    """Relectura independiente para la revisión automática (compara el documento contra lo guardado)."""
    raw = leer_evidencia(rel)
    if not raw:
        return {"exito": False, "motivo_error": "Documento no disponible."}
    try:
        return leer_documento(tipo, paginas_documento(raw, Path(str(rel)).name)[0])
    except (ImagenInvalida, PDF.PdfInvalido) as exc:
        return {"exito": False, "motivo_error": str(exc)}


def preguntar_ia(sistema: str, mensajes: list[dict], modelo: str | None = None, max_tokens: int = 500) -> tuple[str | None, str | None]:
    """Conversación corta de solo texto (la usa el asistente MIA). Prueba el modelo económico y, si no está, el de lectura."""
    ok, msg = ia_disponible()
    if not ok:
        return None, msg
    cliente = _cliente()
    for m in dict.fromkeys(x for x in (modelo, MODELOS_RESPALDO[-1], modelo_configurado()) if x):
        try:
            r = cliente.messages.create(model=m, max_tokens=max_tokens, system=sistema, messages=mensajes)
            return "".join(getattr(b, "text", "") for b in r.content if getattr(b, "type", "") == "text").strip(), None
        except Exception as exc:
            log.warning("MIA con %s: %s", m, exc)
    return None, "El asistente no respondió."
