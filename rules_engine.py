# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Motor de reglas (rules_engine.py)

Lógica pura (sin base de datos ni interfaz) para:
  * Normalizadores tolerantes: matrículas, horas, duraciones, fechas, decimales.
  * Evaluador seguro de fórmulas (AST controlado, sin eval/exec).
  * Regla TIEMPO PILOTOS (FORMULA / RANGOS / MANUAL) y liquidación de horas y pesos.
  * Archivo plano Aerocivil MO-A3-013 (27 columnas A..AA), UTC, chárter, depuración de pasajeros.
  * Validaciones matemáticas del Libro de Vuelo MO-A3-004 y conciliación de combustible.

Regla de oro: si un parámetro no existe (None/blanco) NUNCA se lanza excepción; se devuelve None
y el campo queda pendiente para diligenciamiento manual.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import operator
import re
import unicodedata
from datetime import date, datetime, time, timedelta

# ============================================================
# Constantes
# ============================================================
OFFSET_UTC_COLOMBIA_H = 5
LITROS_POR_GALON = 3.78541
PRODUCTOS = ["JET A1", "AVGAS 100LL", "OTRO"]
TIPOS_VUELO = {"R": "Regular", "A": "Adicional", "C": "Chárter"}
MESES_ES = {1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio", 7: "Julio",
            8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"}
_MESES_TXT = {"ene": 1, "jan": 1, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "may": 5, "jun": 6, "jul": 7,
              "ago": 8, "aug": 8, "sep": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12, "dec": 12}

# (letra, clave interna, encabezado oficial) — hoja MES de la plantilla MO-A3-013
PLANO_COLUMNAS = [
    ("A", "tip", "TIP"), ("B", "nro", "NRO"), ("C", "sigla", "SIGLA"), ("D", "fecha_mmaaaa", "FECHA"),
    ("E", "fecha_utc", "FECHA OPERA. UTC"), ("F", "hora_utc", "HORA OPERA. UTC"), ("G", "origen", "ORIGEN"),
    ("H", "destino", "DESTINO"), ("I", "matricula", "MATRÍCULA"), ("J", "tipo_equipo", "TIPO DE EQUIPO"),
    ("K", "nro_vuelo", "NRO VUELO"), ("L", "sillas_ofrecidas", "SILLA OFRECIDAS"),
    ("M", "carga_ofrecida", "CARGA OFRECIDA"), ("N", "pax_bordo", "PASAJEROS A BORDO"),
    ("O", "carga_bordo", "CARGA A BORDO"), ("P", "correo_bordo", "CORREO A BORDO"),
    ("Q", "pax_transito", "PASAJEROS TRÁNSIT."), ("R", "carga_transito", "CARGA TRÁNSIT."),
    ("S", "horas_bloque", "HORAS BLOQUE"), ("T", "tipo_vuelo", "TIPO VUELO"), ("U", "tipo_trafico", "TIPO TRÁFICO"),
    ("V", "uso_aeronave", "USO AERONAVE"), ("W", "tipo_combustible", "TIPO COMBUSTIBLE"),
    ("X", "metodo_medicion", "MÉTODO MEDICIÓN COMBUSTIBLE"), ("Y", "combustible_consumido", "COMBUSTIBLE CONSUMIDO"),
    ("Z", "horas_vuelo", "HORAS VUELO"), ("AA", "carga_real", "CARGA REAL"),
]
PLANO_CLAVES = [c for _, c, _ in PLANO_COLUMNAS]
PLANO_HEADERS = {c: h for _, c, h in PLANO_COLUMNAS}
PLANO_LETRAS = {c: l for l, c, _ in PLANO_COLUMNAS}
PLANO_OFICIALES = PLANO_CLAVES[:19]          # A..S  → archivo limpio Aerocivil
PLANO_INTERNAS = PLANO_CLAVES[19:]           # T..AA → control interno (rojo en la plantilla)
PLANO_TEXTO = {"tip", "sigla", "fecha_mmaaaa", "fecha_utc", "hora_utc", "origen", "destino", "matricula",
               "tipo_equipo", "nro_vuelo", "horas_bloque", "tipo_vuelo", "tipo_trafico", "uso_aeronave",
               "tipo_combustible", "metodo_medicion", "horas_vuelo"}
PLANO_NUMERICAS = [c for c in PLANO_CLAVES if c not in PLANO_TEXTO and c != "nro"]
# Celdas que el despacho diligencia a mano (grupo de despacho): nunca se bloquean.
PLANO_SIEMPRE_EDITABLES = {"correo_bordo", "carga_transito", "combustible_consumido", "carga_real"}

VARS_TIEMPO_PILOTOS = ("tiempo_vuelo", "tiempo_total", "tiempo_nocturno", "tiempo_instrumentos", "ajuste_min", "pax_total")
VARS_LIQUIDACION = ("min_piloto", "min_copiloto", "min_volados", "min_smlv", "min_excedentes", "valor_hora",
                    "valor_minuto", "tarifa_ptl", "tarifa_pca", "horas_excedentes")
FORMULA_LIQUIDACION_DEFECTO = "min_excedentes * valor_minuto"

LIQ_COLUMNAS = ["CEDULA", "NOMBRE", "CATEGORIA", "MIN PILOTO", "MIN COPILOTO", "MIN VOLADOS", "MIN SMLV",
                "TOTAL MIN EXCEDENTES", "VALOR HORA", "VALOR MINUTO", "HORAS", "MIN", "TOTAL A PAGAR (COP)",
                "TRAMOS", "TRAMOS SIN TIEMPO PILOTOS", "AJUSTES MANUALES"]
LIQ_EDITABLES = {"CATEGORIA": "categoria", "MIN PILOTO": "min_piloto", "MIN COPILOTO": "min_copiloto",
                 "MIN SMLV": "min_smlv", "VALOR HORA": "valor_hora", "TOTAL A PAGAR (COP)": "total_pagar"}


# ============================================================
# Utilidades numéricas y de texto
# ============================================================
def es_vacio(v) -> bool:
    """True para None, NaN, NaT, pd.NA, cadenas vacías o guiones de formulario."""
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip().lower() in ("", "-", "--", "—", "n/a", "na", "nan", "none", "nat", "null", "<na>")
    if isinstance(v, (list, tuple, dict, set)):
        return len(v) == 0
    try:
        if isinstance(v, float) and math.isnan(v):
            return True
        import pandas as pd  # import local: el motor no depende de pandas para funcionar
        r = pd.isna(v)
        if isinstance(r, bool):
            return r
        if hasattr(r, "ndim") and r.ndim == 0:
            return bool(r)
        return False
    except Exception:
        return False


def safe_div(num, den, default=0.0):
    """División protegida: nunca lanza ZeroDivisionError ni devuelve NaN/inf."""
    try:
        n, d = float(num), float(den)
        if d == 0 or math.isnan(n) or math.isnan(d):
            return default
        r = n / d
        return r if math.isfinite(r) else default
    except (TypeError, ValueError):
        return default


def a_float(v, default=None):
    """Convierte '1.234,5', '1,234.5', '320,5', '320 gal', 12, None → float (o default)."""
    if es_vacio(v):
        return default
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        f = float(v)
        return f if math.isfinite(f) else default
    if hasattr(v, "item"):
        try:
            return a_float(v.item(), default)
        except Exception:
            return default
    s = re.sub(r"[^\d,.\-]", "", str(v).strip())
    if not s or s in ("-", ".", ","):
        return default
    neg = s.startswith("-")
    s = s.replace("-", "")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})+", s) else s.replace(",", ".")
    elif "." in s and (s.count(".") > 1 or _parece_miles(s)):
        s = s.replace(".", "")
    try:
        f = float(s)
    except ValueError:
        return default
    f = -f if neg else f
    return f if math.isfinite(f) else default


def _parece_miles(s: str) -> bool:
    """'19.500' o '1.600' se interpretan como miles (formato colombiano); '320.5' o '6.70' no."""
    partes = s.split(".")
    return (len(partes) >= 2 and 1 <= len(partes[0]) <= 3 and not partes[0].startswith("0")
            and all(len(p) == 3 for p in partes[1:]))


def a_int(v, default=None):
    """Valor → entero, o el valor por defecto."""
    f = a_float(v, None)
    return default if f is None else int(round(f))


def texto(v, default="") -> str:
    """Valor → texto sin espacios sobrantes ('' si está vacío)."""
    return default if es_vacio(v) else str(v).strip()


def sin_tildes(s: str) -> str:
    """Quita las tildes."""
    return "".join(c for c in unicodedata.normalize("NFKD", str(s or "")) if not unicodedata.combining(c))


def nombre_clave(s) -> str:
    """Clave para comparar nombres de personas sin tildes, espacios dobles ni mayúsculas."""
    return re.sub(r"\s+", " ", sin_tildes(texto(s)).upper()).strip()


def solo_digitos(s) -> str:
    """Deja solo los números."""
    return re.sub(r"\D", "", texto(s))


def huella(datos: dict) -> str:
    """SHA-256 canónico (claves ordenadas, sin espacios) para hash_integridad."""
    def _norm(v):
        if es_vacio(v):
            return None
        if isinstance(v, bool):
            return int(v)
        if isinstance(v, float):
            # 5.0 y 5 deben producir la misma huella (la base y pandas pueden devolver uno u otro)
            return int(v) if v.is_integer() else round(v, 6)
        if isinstance(v, (date, datetime, time)):
            return v.isoformat()
        if hasattr(v, "item"):
            try:
                return _norm(v.item())
            except Exception:
                return str(v)
        return v
    canon = json.dumps({k: _norm(datos[k]) for k in sorted(datos)}, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


# ============================================================
# Matrículas, aeropuertos y números de vuelo
# ============================================================
def norm_matricula(m) -> str:
    """'hk4350', 'HK 4350', 'HK-4350', '4350' → 'HK-4350'."""
    s = re.sub(r"[\s_.]+", "", texto(m).upper())
    if not s:
        return ""
    r = re.match(r"^HK-?([A-Z0-9]+)$", s)
    if r:
        return f"HK-{r.group(1)}"
    if re.fullmatch(r"\d{3,4}[A-Z]?", s):
        return f"HK-{s}"
    return s


def matricula_compacta(m) -> str:
    """'HK-4803' → 'HK4803'."""
    return norm_matricula(m).replace("-", "")


def digitos_matricula(m) -> str:
    """'HK-4803' → '4803'."""
    return solo_digitos(norm_matricula(m))[:4]


def norm_iata(c) -> str:
    """Código de aeropuerto en 3 letras mayúsculas, o None."""
    s = re.sub(r"[^A-Z]", "", sin_tildes(texto(c)).upper())
    return s[:4]


def separar_ruta(ruta) -> tuple[str, str]:
    """'EOH-UIB' → ('EOH', 'UIB')."""
    partes = [norm_iata(p) for p in re.split(r"[-–/>\s]+", texto(ruta)) if norm_iata(p)]
    if len(partes) >= 2:
        return partes[0], partes[-1]
    return (partes[0], "") if partes else ("", "")


def normalizar_nro_vuelo(nro, matricula) -> tuple[str | None, bool]:
    """
    Devuelve (número para el plano, es_chárter).
    Chárter = el número de vuelo corresponde a los 4 dígitos de la matrícula (4947, o seriado 494700/494701).
    """
    s = solo_digitos(nro)
    if not s:
        return None, False
    dig = digitos_matricula(matricula)
    if dig and (s == dig or (len(s) == len(dig) + 2 and s.startswith(dig))):
        return dig, True
    return s, False


def norm_producto(p) -> str:
    """Nombre del combustible como está en la lista."""
    s = texto(p).upper().replace("-", " ")
    if "JET" in s:
        return "JET A1"
    if "AVGAS" in s or "100LL" in s.replace(" ", ""):
        return "AVGAS 100LL"
    return "OTRO" if s else "JET A1"


# ============================================================
# Horas, duraciones y fechas
# ============================================================
def parse_hora(v) -> int | None:
    """Hora del día → minutos desde medianoche. Acepta HH:MM, H:MM, HHMM, HMM, '5h55', time, fracción Excel."""
    if es_vacio(v):
        return None
    if isinstance(v, datetime):
        return v.hour * 60 + v.minute
    if isinstance(v, time):
        return v.hour * 60 + v.minute
    if isinstance(v, timedelta):
        m = int(round(v.total_seconds() / 60))
        return m if 0 <= m < 1440 else None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v)
        if not math.isfinite(f) or f < 0:
            return None
        if 0 <= f < 1 and not float(f).is_integer():
            return int(round(f * 1440)) % 1440
        n = int(round(f))
        if n < 24:
            return n * 60
        h, m = divmod(n, 100)
        return h * 60 + m if h < 24 and m < 60 else None
    s = texto(v).lower().replace(" ", "")
    pm = s.endswith("pm") or s.endswith("p.m.")
    am = s.endswith("am") or s.endswith("a.m.")
    s = re.sub(r"(a\.?m\.?|p\.?m\.?|hrs?|horas?)$", "", s)
    s = s.replace("h", ":").replace(".", ":").replace(";", ":").replace(",", ":")
    m = re.fullmatch(r"(\d{1,2}):(\d{1,2})(?::\d{1,2})?:?", s)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
    elif re.fullmatch(r"\d{3,4}", s):
        h, mi = divmod(int(s), 100)
    elif re.fullmatch(r"\d{1,2}", s):
        h, mi = int(s), 0
    else:
        return None
    if pm and h < 12:
        h += 12
    if am and h == 12:
        h = 0
    return h * 60 + mi if 0 <= h < 24 and 0 <= mi < 60 else None


def parse_duracion(v) -> int | None:
    """Duración → minutos. '1:55'→115, '0:26'→26, '0155'→115, '34'→34, '1h55'→115, timedelta, time."""
    if es_vacio(v):
        return None
    if isinstance(v, timedelta):
        m = int(round(v.total_seconds() / 60))
        return m if m >= 0 else None
    if isinstance(v, datetime):
        return v.hour * 60 + v.minute
    if isinstance(v, time):
        return v.hour * 60 + v.minute
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v)
        if not math.isfinite(f) or f < 0:
            return None
        if 0 < f < 1 and not float(f).is_integer():
            return int(round(f * 1440))
        return int(round(f))
    s = texto(v).lower().replace(" ", "")
    s = re.sub(r"(min|mins|minutos)$", "", s)
    s = s.replace("h", ":").replace(";", ":").replace(",", ":")
    m = re.fullmatch(r"(\d{1,3}):(\d{1,2}):?", s)
    if m:
        mi = int(m.group(2))
        return int(m.group(1)) * 60 + mi if mi < 60 else None
    m = re.fullmatch(r"(\d{1,3})\.(\d{2})", s)
    if m and int(m.group(2)) < 60:
        return int(m.group(1)) * 60 + int(m.group(2))
    if re.fullmatch(r"\d{1,2}", s):
        return int(s)
    if re.fullmatch(r"\d{3,4}", s):
        h, mi = divmod(int(s), 100)
        return h * 60 + mi if mi < 60 else None
    return None


def diferencia_min(inicio, fin) -> int | None:
    """Minutos entre dos horas del día (tolera cruce de medianoche)."""
    if inicio is None or fin is None:
        return None
    return (int(fin) - int(inicio)) % 1440


def fmt_hora(m) -> str:
    """Minutos del día → 'HH:MM'."""
    if es_vacio(m):
        return ""
    m = int(m) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def fmt_duracion(m) -> str:
    """Minutos → 'H:MM'."""
    if es_vacio(m):
        return ""
    m = int(round(float(m)))
    signo = "-" if m < 0 else ""
    m = abs(m)
    return f"{signo}{m // 60}:{m % 60:02d}"


def a_plano_hhmm(m) -> str | None:
    """Minutos → 'HHMM' sin dos puntos (formato del archivo plano)."""
    if es_vacio(m):
        return None
    m = int(round(float(m)))
    if m < 0:
        return None
    return f"{m // 60:02d}{m % 60:02d}"


def plano_hhmm_a_min(s) -> int | None:
    """'0142' → 102 minutos."""
    return parse_duracion(s)


def parse_fecha(v) -> date | None:
    """Acepta date/datetime, 'DD/MM/YYYY', 'D-M-YY', 'YYYY-MM-DD', 'DDMMYYYY', 'YYYYMMDD', 'Oct 31, 2026',
    '31 oct 2026' y seriales de Excel. Día primero ante ambigüedad (Colombia)."""
    if es_vacio(v):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if hasattr(v, "to_pydatetime"):
        try:
            return v.to_pydatetime().date()
        except Exception:
            return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        n = int(v)
        if 20000 <= n <= 80000:
            return date(1899, 12, 30) + timedelta(days=n)
        return parse_fecha(str(n))
    s = texto(v).strip()
    s = re.sub(r"[T\s]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?.*$", "", s).strip()

    def _mk(y, mo, d):
        try:
            y = int(y)
            if y < 100:
                y += 2000
            return date(y, int(mo), int(d))
        except (ValueError, TypeError):
            return None

    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        return _mk(m.group(1), m.group(2), m.group(3))
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
    if m:
        return _mk(m.group(3), m.group(2), m.group(1))
    if re.fullmatch(r"\d{8}", s):
        y4 = int(s[:4])
        if 1990 <= y4 <= 2100:
            r = _mk(s[:4], s[4:6], s[6:])
            if r:
                return r
        return _mk(s[4:], s[2:4], s[:2])
    if re.fullmatch(r"\d{6}", s):
        return _mk(s[4:], s[2:4], s[:2])
    low = sin_tildes(s).lower().replace(",", " ").replace(".", " ")
    toks = [t for t in re.split(r"[\s/-]+", low) if t and t != "de"]
    mes = next((_MESES_TXT[t[:3]] for t in toks if t[:3] in _MESES_TXT and not t.isdigit()), None)
    nums = [t for t in toks if t.isdigit()]
    if mes and len(nums) >= 2:
        anio = next((n for n in nums if len(n) == 4), nums[-1])
        dia = next((n for n in nums if n != anio and len(n) <= 2), None)
        if dia:
            return _mk(anio, mes, dia)
    return None


def parse_fecha_plano(v) -> date | None:
    """Fechas del archivo plano: 'DDMMAAAA' tiene prioridad (también 7 dígitos sin el cero inicial)."""
    if not isinstance(v, (date, datetime)) and not es_vacio(v):
        s = solo_digitos(v)
        if len(s) in (7, 8) and re.fullmatch(r"[\d\s./-]+", str(v).strip()):
            s = s.zfill(8)
            try:
                d = date(int(s[4:]), int(s[2:4]), int(s[:2]))
                if 1990 <= d.year <= 2100:
                    return d
            except ValueError:
                pass
    return parse_fecha(v)


def fecha_ddmmaaaa(d) -> str | None:
    """Fecha → '24122026'."""
    d = parse_fecha_plano(d)
    return d.strftime("%d%m%Y") if d else None


def a_utc(fecha_local, hora_min, offset_h=OFFSET_UTC_COLOMBIA_H) -> tuple[str | None, str | None]:
    """Hora Colombia → (fecha UTC 'DDMMAAAA', hora UTC 'HHMM'). Si cruza medianoche cambia la fecha."""
    f = parse_fecha(fecha_local)
    if f is None or hora_min is None:
        return (f.strftime("%d%m%Y") if f else None), None
    dt = datetime.combine(f, time(0, 0)) + timedelta(minutes=int(hora_min)) + timedelta(hours=float(offset_h or 0))
    return dt.strftime("%d%m%Y"), dt.strftime("%H%M")


def desde_utc(fecha_utc, hora_utc, offset_h=OFFSET_UTC_COLOMBIA_H) -> tuple[date | None, int | None]:
    """Inverso de a_utc: ('01112026', '1100') → (date local, minutos locales)."""
    f = parse_fecha_plano(fecha_utc)
    h = parse_hora(hora_utc)
    if f is None:
        return None, None
    if h is None:
        return f, None
    dt = datetime.combine(f, time(0, 0)) + timedelta(minutes=h) - timedelta(hours=float(offset_h or 0))
    return dt.date(), dt.hour * 60 + dt.minute


# ============================================================
# Normalización genérica de valores por tipo de campo
# ============================================================
def normalizar_valor(tipo: str, v):
    """Normaliza un valor digitado según el tipo declarado del campo. Devuelve None si queda en blanco."""
    if es_vacio(v):
        return None
    t = (tipo or "texto").lower()
    if t == "texto":
        return texto(v)[:2000]
    if t == "mayus":
        return texto(v).upper()[:500]
    if t == "matricula":
        return norm_matricula(v) or None
    if t == "matricula_compacta":
        return matricula_compacta(v) or None
    if t == "iata":
        return norm_iata(v) or None
    if t == "fecha":
        d = parse_fecha(v)
        return d.isoformat() if d else None
    if t == "hora":
        # Convención interna: un entero ya es "minutos desde medianoche"; los textos se interpretan (05:55, 0555…)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer() and 0 <= v < 1440:
            return int(v)
        return parse_hora(v)
    if t == "duracion":
        return parse_duracion(v)
    if t == "plano_hhmm":
        return a_plano_hhmm(parse_duracion(v))
    if t == "plano_hora":
        h = parse_hora(v)
        return f"{h // 60:02d}{h % 60:02d}" if h is not None else None
    if t == "plano_fecha":
        return fecha_ddmmaaaa(v)
    if t == "real":
        return a_float(v)
    if t == "entero":
        return a_int(v)
    if t == "producto":
        return norm_producto(v)
    if t == "digitos":
        return solo_digitos(v) or None
    if t == "mmaaaa":
        d = solo_digitos(v)
        d = d.zfill(6) if len(d) == 5 else d
        return d if len(d) == 6 and 1 <= int(d[:2]) <= 12 else None
    if t.startswith("enum:"):
        opciones = [o.upper() for o in tipo.split(":", 1)[1].split("|")]   # las opciones se comparan en mayúsculas
        s = sin_tildes(texto(v)).upper().replace(" ", "_") if "_" in tipo else texto(v).upper()
        return s if s in opciones else None
    return texto(v)


# ============================================================
# Evaluador seguro de fórmulas (sin eval/exec)
# ============================================================
class ErrorFormula(ValueError):
    """Error en una fórmula, con un mensaje entendible."""
    pass


def _si(cond, a, b):
    """Función SI de las fórmulas."""
    return a if cond else b


def _redondear(x, n=0):
    """Función REDONDEAR de las fórmulas."""
    return round(float(x), int(n))


FUNCIONES_FORMULA = {
    "min": min, "max": max, "abs": abs, "round": _redondear, "redondear": _redondear,
    "ceil": math.ceil, "techo": math.ceil, "floor": math.floor, "piso": math.floor, "si": _si,
}
_OPS_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}
_OPS_CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
            ast.Gt: operator.gt, ast.GtE: operator.ge}
_MAX_NODOS = 160
_MAX_LARGO = 400


def _eval_nodo(nodo, variables):
    """Calcula una parte de la fórmula; solo permite operaciones seguras."""
    if isinstance(nodo, ast.Expression):
        return _eval_nodo(nodo.body, variables)
    if isinstance(nodo, ast.Constant):
        if isinstance(nodo.value, bool) or isinstance(nodo.value, (int, float)):
            return nodo.value
        raise ErrorFormula("Solo se permiten números en las fórmulas.")
    if isinstance(nodo, ast.Name):
        nombre = nodo.id
        if nombre in ("verdadero", "true", "True"):
            return True
        if nombre in ("falso", "false", "False"):
            return False
        if nombre not in variables:
            raise ErrorFormula(f"Variable no permitida: {nombre}")
        val = variables[nombre]
        if es_vacio(val):
            raise ErrorFormula(f"La variable '{nombre}' no tiene valor (dato pendiente).")
        return float(val) if not isinstance(val, bool) else val
    if isinstance(nodo, ast.BinOp):
        a = _eval_nodo(nodo.left, variables)
        b = _eval_nodo(nodo.right, variables)
        if type(nodo.op) in _OPS_BIN:
            return _OPS_BIN[type(nodo.op)](a, b)
        if isinstance(nodo.op, ast.Div):
            return safe_div(a, b, 0.0)
        if isinstance(nodo.op, ast.FloorDiv):
            return math.floor(safe_div(a, b, 0.0))
        if isinstance(nodo.op, ast.Mod):
            return 0.0 if float(b) == 0 else float(a) % float(b)
        if isinstance(nodo.op, ast.Pow):
            if abs(float(b)) > 10 or abs(float(a)) > 1e6:
                raise ErrorFormula("Potencia fuera de rango permitido.")
            return float(a) ** float(b)
        raise ErrorFormula("Operador no permitido.")
    if isinstance(nodo, ast.UnaryOp):
        v = _eval_nodo(nodo.operand, variables)
        if isinstance(nodo.op, ast.USub):
            return -v
        if isinstance(nodo.op, ast.UAdd):
            return +v
        if isinstance(nodo.op, ast.Not):
            return not v
        raise ErrorFormula("Operador unario no permitido.")
    if isinstance(nodo, ast.BoolOp):
        vals = [_eval_nodo(x, variables) for x in nodo.values]
        return all(vals) if isinstance(nodo.op, ast.And) else any(vals)
    if isinstance(nodo, ast.Compare):
        izq = _eval_nodo(nodo.left, variables)
        for op, comp in zip(nodo.ops, nodo.comparators):
            der = _eval_nodo(comp, variables)
            if type(op) not in _OPS_CMP:
                raise ErrorFormula("Comparación no permitida.")
            if not _OPS_CMP[type(op)](izq, der):
                return False
            izq = der
        return True
    if isinstance(nodo, ast.Tuple):
        raise ErrorFormula("Use punto decimal (1.5), no coma.")
    if isinstance(nodo, ast.IfExp):
        return _eval_nodo(nodo.body if _eval_nodo(nodo.test, variables) else nodo.orelse, variables)
    if isinstance(nodo, ast.Call):
        if not isinstance(nodo.func, ast.Name) or nodo.func.id not in FUNCIONES_FORMULA:
            raise ErrorFormula("Función no permitida. Use: " + ", ".join(sorted(FUNCIONES_FORMULA)))
        if nodo.keywords or len(nodo.args) > 12:
            raise ErrorFormula("Argumentos no permitidos en la función.")
        if nodo.func.id == "si":
            if len(nodo.args) != 3:
                raise ErrorFormula("si(condición, valor_si, valor_no) requiere 3 argumentos.")
            cond = _eval_nodo(nodo.args[0], variables)
            return _eval_nodo(nodo.args[1] if cond else nodo.args[2], variables)
        args = [_eval_nodo(a, variables) for a in nodo.args]
        if not args:
            raise ErrorFormula("La función requiere argumentos.")
        return FUNCIONES_FORMULA[nodo.func.id](*args)
    raise ErrorFormula(f"Elemento no permitido en la fórmula: {type(nodo).__name__}")


def _parsear_formula(expr: str):
    """Convierte el texto de la fórmula en algo que se puede calcular."""
    s = texto(expr)
    if len(s) > _MAX_LARGO:
        raise ErrorFormula(f"La fórmula supera {_MAX_LARGO} caracteres.")
    s = s.replace("^", "**").replace("×", "*").replace("÷", "/")
    if re.search(r"__|\bimport\b|\blambda\b|\[|\]|\{|\}|;|:=|\bexec\b|\beval\b", s):
        raise ErrorFormula("La fórmula contiene elementos no permitidos.")
    try:
        arbol = ast.parse(s, mode="eval")
    except SyntaxError:
        raise ErrorFormula("Sintaxis inválida. Use punto decimal (1.5) y operadores + - * / ( ).") from None
    if sum(1 for _ in ast.walk(arbol)) > _MAX_NODOS:
        raise ErrorFormula("La fórmula es demasiado compleja.")
    return arbol


def evaluar_formula(expr, variables: dict, default=None):
    """Evalúa una expresión aritmética controlada. Devuelve (valor, error). Nunca lanza excepción.
    Fórmula vacía = modo manual → (default, None)."""
    if es_vacio(expr):
        return default, None
    try:
        r = _eval_nodo(_parsear_formula(expr), variables or {})
        if isinstance(r, bool):
            r = 1.0 if r else 0.0
        r = float(r)
        if not math.isfinite(r):
            return default, "El resultado no es un número válido."
        return r, None
    except ErrorFormula as e:
        return default, str(e)
    except (TypeError, ValueError, OverflowError, RecursionError, MemoryError):
        return default, "No se pudo evaluar la fórmula con los datos disponibles."


def validar_formula(expr, permitidas) -> str | None:
    """Valida sintaxis y variables. Devuelve None si es válida o el mensaje de error."""
    if es_vacio(expr):
        return None
    try:
        arbol = _parsear_formula(expr)
    except ErrorFormula as e:
        return str(e)
    nombres = {n.id for n in ast.walk(arbol) if isinstance(n, ast.Name)}
    funciones = {n.func.id for n in ast.walk(arbol) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    desconocidas = nombres - set(permitidas) - set(FUNCIONES_FORMULA) - {"verdadero", "falso", "true", "false", "True", "False"}
    if desconocidas:
        return "Variables no permitidas: " + ", ".join(sorted(desconocidas)) + ". Disponibles: " + ", ".join(permitidas)
    _, err = evaluar_formula(expr, {v: 60.0 for v in permitidas})
    if err and "Función no permitida" in err:
        return err
    if funciones - set(FUNCIONES_FORMULA):
        return "Función no permitida."
    return err


# ============================================================
# Libro de Vuelo MO-A3-004: completar y validar
# ============================================================
TRAMO_CAMPOS = ["numero_vuelo", "origen", "destino", "galones_tanqueados", "recibo_combustible", "lbs_comb_salida",
                "pax_total", "pax_transito", "hora_salida_min", "hora_despegue_min", "hora_aterrizaje_min",
                "hora_llegada_min", "tiempo_vuelo_min", "tiempo_nocturno_min", "tiempo_instrumentos_min",
                "tiempo_total_min", "lbs_comb_llegada", "lbs_comb_usado"]


def completar_tramo(t: dict) -> set:
    """Rellena SOLO los campos vacíos que pueden deducirse de otros. Devuelve el conjunto de campos calculados."""
    calc = set()
    if es_vacio(t.get("tiempo_vuelo_min")):
        v = diferencia_min(t.get("hora_despegue_min"), t.get("hora_aterrizaje_min"))
        if v is not None:
            t["tiempo_vuelo_min"], _ = v, calc.add("tiempo_vuelo_min")
    if es_vacio(t.get("tiempo_total_min")):
        v = diferencia_min(t.get("hora_salida_min"), t.get("hora_llegada_min"))
        if v is not None:
            t["tiempo_total_min"], _ = v, calc.add("tiempo_total_min")
    if es_vacio(t.get("lbs_comb_usado")):
        a, b = a_float(t.get("lbs_comb_salida")), a_float(t.get("lbs_comb_llegada"))
        if a is not None and b is not None and a >= b:
            t["lbs_comb_usado"], _ = a - b, calc.add("lbs_comb_usado")
    return calc


def validar_tramo(t: dict, idx: int = 0) -> list[str]:
    """Coherencia interna del tramo. Devuelve advertencias (no bloquean)."""
    avisos, n = [], f"Tramo {idx + 1}"
    tv, tt = t.get("tiempo_vuelo_min"), t.get("tiempo_total_min")
    calc_v = diferencia_min(t.get("hora_despegue_min"), t.get("hora_aterrizaje_min"))
    calc_t = diferencia_min(t.get("hora_salida_min"), t.get("hora_llegada_min"))
    if not es_vacio(tv) and calc_v is not None and abs(int(tv) - calc_v) > 1:
        avisos.append(f"{n}: tiempo de vuelo {fmt_duracion(tv)} ≠ aterrizaje − despegue ({fmt_duracion(calc_v)}).")
    if not es_vacio(tt) and calc_t is not None and abs(int(tt) - calc_t) > 1:
        avisos.append(f"{n}: tiempo total {fmt_duracion(tt)} ≠ llegada − salida ({fmt_duracion(calc_t)}).")
    if not es_vacio(tv) and not es_vacio(tt) and int(tv) > int(tt):
        avisos.append(f"{n}: el tiempo de vuelo supera el tiempo total (bloque).")
    a, b, u = a_float(t.get("lbs_comb_salida")), a_float(t.get("lbs_comb_llegada")), a_float(t.get("lbs_comb_usado"))
    if None not in (a, b, u) and abs((a - b) - u) > 1:
        avisos.append(f"{n}: libras usadas {u:,.0f} ≠ salida − llegada ({a - b:,.0f}).")
    pt, ptr = a_int(t.get("pax_total")), a_int(t.get("pax_transito"))
    if pt is not None and ptr is not None and ptr > pt:
        avisos.append(f"{n}: pasajeros en tránsito mayores que el total.")
    if es_vacio(t.get("origen")) or es_vacio(t.get("destino")):
        avisos.append(f"{n}: falta origen o destino.")
    return avisos


def validar_totales_libro(tramos: list[dict], totales: dict) -> list[dict]:
    """Compara la suma vertical de los tramos contra la fila TOTALES del libro."""
    conceptos = [("Tiempo de vuelo", "tiempo_vuelo_min", True), ("Tiempo nocturno", "tiempo_nocturno_min", True),
                 ("Tiempo instrumentos", "tiempo_instrumentos_min", True), ("Tiempo total (bloque)", "tiempo_total_min", True),
                 ("Libras de combustible usadas", "lbs_comb_usado", False)]
    out = []
    for etiqueta, campo, es_tiempo in conceptos:
        vals = [a_float(t.get(campo)) for t in tramos]
        vals = [v for v in vals if v is not None]
        suma = sum(vals) if vals else None
        tot = a_float(totales.get(campo)) if totales else None
        if suma is None and tot is None:
            continue
        if tot is None:
            estado = "COMPLETAR"
        elif suma is None:
            estado = "SIN DETALLE"
        else:
            estado = "OK" if abs(suma - tot) <= (1 if es_tiempo else 1.0) else "DESCUADRE"
        fmt = fmt_duracion if es_tiempo else (lambda x: f"{x:,.0f}")
        out.append({"CONCEPTO": etiqueta, "CAMPO": campo, "SUMA TRAMOS": fmt(suma) if suma is not None else "",
                    "FILA TOTALES": fmt(tot) if tot is not None else "", "ESTADO": estado,
                    "_suma": suma, "_total": tot})
    return out


# ============================================================
# TIEMPO PILOTOS y liquidación de horas y pesos
# ============================================================
def variables_tramo(t: dict, ajuste_min=0) -> dict:
    """Variables de un vuelo que se pueden usar en las fórmulas."""
    return {"tiempo_vuelo": a_float(t.get("tiempo_vuelo_min")), "tiempo_total": a_float(t.get("tiempo_total_min")),
            "tiempo_nocturno": a_float(t.get("tiempo_nocturno_min"), 0.0),
            "tiempo_instrumentos": a_float(t.get("tiempo_instrumentos_min"), 0.0),
            "ajuste_min": a_float(ajuste_min, 0.0), "pax_total": a_float(t.get("pax_total"), 0.0)}


def minutos_ruta(rutas, origen, destino, fecha=None) -> int | None:
    """Minutos fijos que se pagan por una ruta en esa fecha (None si la ruta no está en la tabla)."""
    o, d, f = norm_iata(origen), norm_iata(destino), parse_fecha(fecha)
    cand = [r for r in rutas or [] if norm_iata(r.get("origen")) == o and norm_iata(r.get("destino")) == d
            and (f is None or _vigente(r, f))]
    return a_int(max(cand, key=lambda r: texto(r.get("vigente_desde"))).get("minutos")) if o and d and cand else None


def tiempo_pilotos_efectivo(t: dict, cfg: dict) -> tuple[int | None, str]:
    """
    Valor de TIEMPO PILOTOS para un tramo y su origen:
      MANUAL (digitado por Contabilidad), RUTA (tiempo fijo de la ruta + adicionales), FORMULA, RANGO o PENDIENTE.
    cfg = {modo: RUTA|MANUAL|FORMULA|RANGOS, rutas:[{origen,destino,minutos,vigente_desde…}], respaldo, formula, rangos, base}
    Regla de Contabilidad: "tiempo fijo por ruta, no importa lo que vuelen"; lo manual es para chárter y novedades.
    """
    manual = a_float(t.get("tiempo_pilotos_min"))
    if manual is not None:
        return max(0, int(round(manual))), "MANUAL"
    cfg = cfg or {}
    modo = texto(cfg.get("modo"), "MANUAL").upper()
    if modo == "RUTA":
        fijo = minutos_ruta(cfg.get("rutas"), t.get("origen"), t.get("destino"), t.get("fecha"))
        if fijo is not None:
            extra = 0 if texto(t.get("tipo_novedad")).upper() == "NO RECONOCIDO" else (a_int(t.get("minutos_adicionales"), 0) or 0)
            return fijo + max(0, extra), "RUTA + ADICIONAL" if extra > 0 else "RUTA"
        modo = texto(cfg.get("respaldo"), "MANUAL").upper()
    variables = variables_tramo(t, cfg.get("ajuste_min"))
    if modo == "FORMULA":
        val, err = evaluar_formula(cfg.get("formula"), variables)
        if err or val is None:
            return None, "PENDIENTE"
        return max(0, int(round(val))), "FORMULA"
    if modo == "RANGOS":
        base = variables.get(texto(cfg.get("base"), "tiempo_vuelo"))
        if base is None:
            return None, "PENDIENTE"
        for r in cfg.get("rangos") or []:
            d, h = a_float(r.get("desde")), a_float(r.get("hasta"))
            if (d is None or base >= d) and (h is None or base <= h):
                val, err = evaluar_formula(texto(r.get("resultado")), variables)
                if err or val is None:
                    return None, "PENDIENTE"
                return max(0, int(round(val))), "RANGO"
        return None, "PENDIENTE"
    return None, "PENDIENTE"


def _clave_persona(cedula, nombre) -> str:
    """Identifica a un tripulante por cédula o, si falta, por nombre."""
    ced = solo_digitos(cedula)
    return ced if len(ced) >= 5 else ("NOMBRE:" + nombre_clave(nombre) if texto(nombre) else "")


def liquidar_tripulacion(asignaciones: list[dict], params: dict, ajustes: dict | None = None,
                         categorias: dict | None = None) -> list[dict]:
    """
    asignaciones: [{cedula, nombre, rol_vuelo: 'PTL'|'PCA', minutos: int|None}]
    params: {min_smlv, tarifa_ptl, tarifa_pca, formula_total}
    ajustes: {clave_persona: {campo: valor}}  (overrides manuales auditados)
    categorias: {cedula: 'PTL'|'PCA'} desde usuarios
    """
    ajustes, categorias = ajustes or {}, categorias or {}
    grupos: dict[str, dict] = {}
    for a in asignaciones:
        clave = _clave_persona(a.get("cedula"), a.get("nombre"))
        if not clave:
            continue
        g = grupos.setdefault(clave, {"cedula": solo_digitos(a.get("cedula")) or "", "nombre": texto(a.get("nombre")),
                                      "min_piloto": 0, "min_copiloto": 0, "tramos": 0, "pendientes": 0,
                                      "n_ptl": 0, "n_pca": 0, "orden": []})
        if not g["nombre"] and texto(a.get("nombre")):
            g["nombre"] = texto(a.get("nombre"))
        g["tramos"] += 1
        g["n_pca" if texto(a.get("rol_vuelo")).upper() == "PCA" else "n_ptl"] += 1
        m = a_float(a.get("minutos"))
        if m is None:
            g["pendientes"] += 1
            continue
        g["orden"].append((int(round(m)), texto(a.get("rol_vuelo")).upper() == "PCA"))
        if texto(a.get("rol_vuelo")).upper() == "PCA":
            g["min_copiloto"] += int(round(m))
        else:
            g["min_piloto"] += int(round(m))
    formula = params.get("formula_total")
    formula = FORMULA_LIQUIDACION_DEFECTO if formula is None else formula
    filas = []
    for clave, g in grupos.items():
        aj = {k: v for k, v in (ajustes.get(clave) or {}).items() if not es_vacio(v)}
        mp = a_int(aj.get("min_piloto"), g["min_piloto"])
        mc = a_int(aj.get("min_copiloto"), g["min_copiloto"])
        volados = mp + mc
        cat = texto(aj.get("categoria")).upper() or texto(categorias.get(g["cedula"])).upper()
        if cat not in ("PTL", "PCA"):
            cat = "PTL" if (mp > mc or (mp == mc and g["n_ptl"] >= g["n_pca"])) else "PCA"
        smlv = a_float(aj.get("min_smlv"), a_float(params.get("min_smlv")))
        # Tarifa: personal vigente (tabla de tarifas de tripulación) → por categoría PTL/PCA → en blanco
        tarifa = a_float((params.get("tarifas_personas") or {}).get(g["cedula"]))
        if tarifa is None:
            tarifa = a_float(params.get("tarifa_ptl")) if cat == "PTL" else a_float(params.get("tarifa_pca"))
        valor_hora = a_float(aj.get("valor_hora"), tarifa)
        valor_min = safe_div(valor_hora, 60.0) if valor_hora is not None else None      # sin redondear: igual que el Excel
        exced = max(0, int(round(volados - smlv))) if smlv is not None else None
        horas, mins = divmod(exced, 60) if exced is not None else (None, None)
        total = a_float(aj.get("total_pagar"))
        if total is None and params.get("pagar_por_silla") and smlv is not None:
            # Opción: los minutos en silla de copiloto se pagan a la tarifa de copiloto (en el orden en que se volaron)
            acum = total = 0.0
            for minutos, pca in g["orden"]:
                pagos = max(0.0, acum + minutos - smlv) - max(0.0, acum - smlv)
                acum += minutos
                total += pagos * (a_float(params.get("tarifa_pca") if pca else valor_hora, 0.0) or 0.0) / 60
            total = round(total)
        if total is None:
            variables = {"min_piloto": mp, "min_copiloto": mc, "min_volados": volados, "min_smlv": smlv,
                         "min_excedentes": exced, "valor_hora": valor_hora, "valor_minuto": valor_min,
                         "tarifa_ptl": a_float(params.get("tarifa_ptl")), "tarifa_pca": a_float(params.get("tarifa_pca")),
                         "horas_excedentes": safe_div(exced, 60.0) if exced is not None else None}
            total, _ = evaluar_formula(formula, variables)
            total = round(total) if total is not None else None
        filas.append({"CLAVE": clave, "CEDULA": g["cedula"], "NOMBRE": g["nombre"], "CATEGORIA": cat,
                      "MIN PILOTO": mp, "MIN COPILOTO": mc, "MIN VOLADOS": volados, "MIN SMLV": smlv,
                      "TOTAL MIN EXCEDENTES": exced, "VALOR HORA": valor_hora, "VALOR MINUTO": valor_min,
                      "HORAS": horas, "MIN": mins, "TOTAL A PAGAR (COP)": total, "TRAMOS": g["tramos"],
                      "TRAMOS SIN TIEMPO PILOTOS": g["pendientes"], "AJUSTES MANUALES": ", ".join(sorted(aj)) or ""})
    filas.sort(key=lambda r: (-(r["MIN VOLADOS"] or 0), r["NOMBRE"]))
    return filas


# ============================================================
# Archivo plano Aerocivil MO-A3-013
# ============================================================
def galones_charter(basico_lbs, reserva_lbs, factor_lbs_gal, decimales=0) -> tuple[float | None, str]:
    """Galones = (Combustible básico lbs + Reserva fija lbs) / Factor lbs/gal. None si falta un parámetro."""
    b, r, f = a_float(basico_lbs), a_float(reserva_lbs), a_float(factor_lbs_gal)
    if b is None:
        return None, "Falta el combustible básico (lbs) del manifiesto de peso y balance."
    if r is None:
        return None, "Reserva fija (lbs) sin parametrizar para el modelo."
    if f is None or f <= 0:
        return None, "Factor de conversión lbs/gal sin parametrizar para el modelo."
    return round(safe_div(b + r, f), int(decimales or 0)), "Fórmula chárter (básico + reserva) / factor"


def pax_a_bordo(pax_total, tripadis=None, bebes=None, transito=None) -> tuple[int | None, str]:
    """PASAJEROS A BORDO = Pax total − Tripadis − Bebés (Nibra) − Pasajeros en tránsito (nunca negativo)."""
    t = a_int(pax_total)
    if t is None:
        return None, "Sin pasajeros totales."
    v = t - (a_int(tripadis, 0) or 0) - (a_int(bebes, 0) or 0) - (a_int(transito, 0) or 0)
    if v < 0:
        return 0, "Los descuentos superan el total de pasajeros: revisar."
    return v, ""


def construir_fila_plano(tramo: dict, modelo: dict | None, ruta: dict | None, ficha: dict | None,
                         ruta_charter: dict | None, params: dict, aeronave: dict | None = None,
                         sugerido: str | None = None) -> tuple[dict, list[str], list[str]]:
    """
    Construye una fila MO-A3-013 (27 columnas) cruzando: tramo del libro de vuelo + manifiesto (ficha) + catálogo de
    vuelos (ruta) + avión y modelo. Devuelve (fila, pendientes, notas). Lo que no se sabe queda en None (celda editable).
    Reglas de Operaciones 22-dic-2026: pasajeros, carga y tránsitos salen SOLO del manifiesto; el número de vuelo y la ruta
    impresos en el manifiesto prevalecen sobre la letra del libro; el combustible chárter se llena a mano.
    """
    modelo, ruta, ficha, params, aeronave = modelo or {}, ruta or {}, ficha or {}, params or {}, aeronave or {}
    notas = []
    matricula = norm_matricula(tramo.get("matricula"))
    fecha = parse_fecha(tramo.get("fecha"))
    hora = tramo.get("hora_salida_min")
    if es_vacio(hora):
        hora = tramo.get("hora_despegue_min")
    hora = None if es_vacio(hora) else int(hora)
    fecha_utc, hora_utc = a_utc(fecha, hora, a_float(params.get("offset_utc_horas"), OFFSET_UTC_COLOMBIA_H))

    nro_plano, es_charter = normalizar_nro_vuelo(ficha.get("numero_vuelo") or tramo.get("numero_vuelo"), matricula)
    origen = norm_iata(ficha.get("origen")) or norm_iata(tramo.get("origen")) or norm_iata(ruta.get("origen")) or None
    destino = norm_iata(ficha.get("destino")) or norm_iata(tramo.get("destino")) or norm_iata(ruta.get("destino")) or None
    if ruta and origen and destino and (norm_iata(ruta.get("origen")), norm_iata(ruta.get("destino"))) != (origen, destino):
        notas.append(f"Revise la ruta: el catálogo dice {ruta.get('origen')}-{ruta.get('destino')} para el vuelo {nro_plano}.")

    tipo_vuelo = "C" if es_charter else (texto(ruta.get("tipo_vuelo")).upper() or None)
    sugerencia = None
    if nro_plano and not es_charter and not ruta:
        notas.append("El número de vuelo no está en el catálogo." + (f" ¿Será el {sugerido}?" if sugerido else ""))
        sugerencia = f"VUELO:{sugerido}" if sugerido else None

    combustible = None
    if tipo_vuelo == "C":
        gal = a_float((ruta_charter or {}).get("combustible_galones"))
        if gal is None:
            gal, _ = galones_charter(ficha.get("combustible_basico_lbs"), modelo.get("reserva_combustible_lbs"),
                                     modelo.get("factor_conversion_lbs_gal"), a_int(params.get("combustible_decimales"), 0))
            notas.append("Chárter: escriba el combustible consumido." + (f" Cálculo del manifiesto: {gal:g} gal." if gal else ""))
        else:
            notas.append(f"Chárter: escriba el combustible consumido. La ruta guardada sugiere {gal:g} gal.")
        sugerencia = f"GALONES:{gal:g}" if gal else None
    elif not es_vacio(ruta.get("combustible_estandar")):
        combustible = a_float(ruta.get("combustible_estandar"))

    # Pasajeros y carga: solo del manifiesto
    if ficha:
        pax = pax_a_bordo(ficha.get("pax_total"), ficha.get("tripadis"),
                          ficha.get("bebes") if a_int(params.get("restar_nibra_en_neto"), 0) else 0, ficha.get("pax_transito"))
        if pax[1]:
            notas.append(pax[1])
        if a_int(ficha.get("valido"), 1) == 0:
            notas.append("El manifiesto no cuadra: " + texto(ficha.get("motivo_validacion")))
    else:
        pax = (None, "")
        notas.append("Falta el manifiesto de vuelo: pasajeros y carga quedan pendientes.")
    if not modelo:
        notas.append("Matrícula sin modelo: elija el modelo del avión para completar equipo, sillas y carga ofrecida.")

    def flota(campo_avion, campo_modelo, defecto):
        return texto(aeronave.get(campo_avion)) or texto(modelo.get(campo_modelo)) or texto(params.get(defecto)) or None

    fila = {
        "tip": texto(params.get("plano_tip"), "TE") or None,
        "sigla": texto(params.get("plano_sigla"), "3CA") or None,
        "fecha_mmaaaa": fecha.strftime("%m%Y") if fecha else None,
        "fecha_utc": fecha_utc, "hora_utc": hora_utc,
        "origen": origen, "destino": destino,
        "matricula": matricula_compacta(matricula) or None,
        "tipo_equipo": texto(modelo.get("codigo")) or None,
        "nro_vuelo": nro_plano,
        "sillas_ofrecidas": a_int(modelo.get("sillas_ofrecidas")),
        "carga_ofrecida": a_float(modelo.get("carga_ofrecida_kg")),
        "pax_bordo": pax[0],
        "carga_bordo": a_float(ficha.get("carga_a_bordo_kg")),
        "correo_bordo": a_float(params.get("correo_default"), 0.0),
        "pax_transito": a_int(ficha.get("pax_transito"), 0) or 0,
        "carga_transito": a_float(ficha.get("carga_transito_kg"), a_float(params.get("carga_transito_default"), 0.0)),
        "horas_bloque": a_plano_hhmm(tramo.get("tiempo_total_min")),
        "tipo_vuelo": tipo_vuelo,
        "tipo_trafico": texto(modelo.get("tipo_trafico_default")) or texto(params.get("defecto_tipo_trafico")) or None,
        "uso_aeronave": flota("uso_aeronave", "uso_aeronave_default", "defecto_uso_aeronave"),
        "tipo_combustible": flota("tipo_combustible", "tipo_combustible_default", "defecto_tipo_combustible"),
        "metodo_medicion": flota("metodo_medicion", "metodo_medicion_default", "defecto_metodo_medicion"),
        "combustible_consumido": combustible,
        "horas_vuelo": a_plano_hhmm(tramo.get("tiempo_vuelo_min")),
        "carga_real": None,
        # metadatos (no salen en el plano)
        "fecha_local": fecha.isoformat() if fecha else None,
        "hora_local_min": hora,
        "es_charter": 1 if es_charter else 0,
        "sugerencia": sugerencia,
    }
    return fila, pendientes_fila(fila), notas


def pendientes_fila(fila: dict) -> list[str]:
    """Columnas vacías de una fila del archivo Aerocivil."""
    return [c for c in PLANO_CLAVES if c != "nro" and es_vacio(fila.get(c))]


def clave_vuelo(fecha, matricula, hora_min, origen, destino) -> str:
    """Llave compuesta Fecha + Matrícula + Hora + Origen + Destino."""
    f = parse_fecha(fecha)
    return "|".join([f.isoformat() if f else "", matricula_compacta(matricula), fmt_hora(hora_min),
                     norm_iata(origen), norm_iata(destino)])


def emparejar_fichas(tramos: list[dict], fichas: list[dict], tolerancia_min=120) -> dict:
    """Empareja cada tramo con su ficha por fecha + matrícula + origen/destino + hora más cercana
    (o por número de vuelo). Cada ficha se usa una sola vez. Devuelve {tramo_id: ficha_id}."""
    candidatos = []
    for t in tramos:
        ft, mt = parse_fecha(t.get("fecha")), matricula_compacta(t.get("matricula"))
        ht = t.get("hora_salida_min") if not es_vacio(t.get("hora_salida_min")) else t.get("hora_despegue_min")
        nt, _ = normalizar_nro_vuelo(t.get("numero_vuelo"), t.get("matricula"))
        for f in fichas:
            if parse_fecha(f.get("fecha")) != ft or matricula_compacta(f.get("matricula")) != mt:
                continue
            score = 0.0
            mismo_od = norm_iata(f.get("origen")) == norm_iata(t.get("origen")) and norm_iata(f.get("destino")) == norm_iata(t.get("destino"))
            if mismo_od and norm_iata(t.get("origen")):
                score += 100
            nf, _ = normalizar_nro_vuelo(f.get("numero_vuelo"), f.get("matricula"))
            if nf and nt and nf == nt:
                score += 40
            hf = f.get("hora_min")
            if not es_vacio(hf) and not es_vacio(ht):
                dif = min(diferencia_min(ht, hf), diferencia_min(hf, ht))
                if dif > tolerancia_min and score < 100:
                    continue
                score += max(0, 60 - dif / 2)
            if score >= 40:
                candidatos.append((score, t.get("id"), f.get("id")))
    candidatos.sort(key=lambda x: -x[0])
    usados_t, usados_f, out = set(), set(), {}
    for score, tid, fid in candidatos:
        if tid in usados_t or fid in usados_f:
            continue
        out[tid] = fid
        usados_t.add(tid)
        usados_f.add(fid)
    return out


def ordenar_plano(filas: list[dict]) -> list[dict]:
    """Orden del despacho: fecha → matrícula → hora; asigna NRO consecutivo 1..n."""
    def _k(f):
        d = parse_fecha(f.get("fecha_local")) or desde_utc(f.get("fecha_utc"), f.get("hora_utc"))[0] or date.min
        h = f.get("hora_local_min")
        if es_vacio(h):
            h = parse_hora(f.get("hora_utc")) or 0
        return (d, texto(f.get("matricula")), int(h))
    out = sorted(filas, key=_k)
    for i, f in enumerate(out, 1):
        f["nro"] = i
    return out


# ============================================================
# Conciliación de combustible (recibo ↔ libro de vuelo)
# ============================================================
def _ult_digitos(s, n=5) -> str:
    """Últimos números de un recibo, para compararlo."""
    d = solo_digitos(s)
    return d[-n:] if len(d) >= 4 else ""


def conciliar_combustible(recibos: list[dict], tramos: list[dict], tol_pct=2.0, tol_abs=2.0):
    """
    Cruza cada recibo contra los tramos con tanqueo del Libro de Vuelo (misma matrícula y fecha).
    Devuelve (resultado_por_tiquete, tramos_con_tanqueo_sin_tiquete).
    """
    con_tanqueo = [t for t in tramos if a_float(t.get("galones_tanqueados"), 0) > 0 or texto(t.get("recibo_combustible"))]
    usados, res = set(), []
    for q in recibos:
        fq, mq = parse_fecha(q.get("fecha_consumo")), matricula_compacta(q.get("matricula"))
        gq = a_float(q.get("galones"), 0.0)
        recibos_q = {_ult_digitos(q.get("recibo")), _ult_digitos(q.get("numero_boleto"))} - {""}
        mejor, mejor_s = None, 0.0
        for t in con_tanqueo:
            if t.get("id") in usados or matricula_compacta(t.get("matricula")) != mq:
                continue
            ft = parse_fecha(t.get("fecha"))
            if ft is None or fq is None or abs((ft - fq).days) > 1:
                continue
            s = 10.0 if ft == fq else 2.0
            rt = _ult_digitos(t.get("recibo_combustible"))
            if rt and rt in recibos_q:
                s += 100
            gt = a_float(t.get("galones_tanqueados"))
            if gt:
                s += max(0.0, 30 - abs(gt - gq))
            if norm_iata(q.get("estacion")) and norm_iata(q.get("estacion")) == norm_iata(t.get("origen")):
                s += 15
            if s > mejor_s:
                mejor, mejor_s = t, s
        fila = {"tiquete_id": q.get("id"), "tramo_id": None, "libro_id": None, "numero_libro": None,
                "gal_libro": None, "dif_gal": None, "estado": "SIN LIBRO DE VUELO"}
        if mejor is not None and mejor_s >= 20:
            usados.add(mejor.get("id"))
            gt = a_float(mejor.get("galones_tanqueados"))
            dif = round(gq - gt, 1) if gt is not None else None
            tol = max(a_float(tol_abs, 2.0), abs(gq) * a_float(tol_pct, 2.0) / 100.0)
            estado = "CONCILIADO" if dif is not None and abs(dif) <= tol else ("SIN GALONES EN LIBRO" if dif is None else "DIFERENCIA GALONES")
            fila.update({"tramo_id": mejor.get("id"), "libro_id": mejor.get("libro_id"), "numero_libro": mejor.get("numero_libro"),
                         "gal_libro": gt, "dif_gal": dif, "estado": estado})
        res.append(fila)
    sin_tiquete = [t for t in con_tanqueo if t.get("id") not in usados]
    return res, sin_tiquete


# ============================================================
# ============================================================
# VERSIÓN 4 · Permisos, tarifas, OKR/KPI, peso y balance, vencimientos,
#             itinerario, conciliación Terpel y plano contable Siigo
# ============================================================
# ============================================================

# ------------------------------------------------------------
# Permisos por usuario y módulo (lógica pura)
# ------------------------------------------------------------
NINGUNO, VER, EDITAR, DIRECTOR, MAESTRO = 0, 1, 2, 3, 4
NIVEL_NOMBRE = {NINGUNO: "Sin acceso", VER: "Ver", EDITAR: "Editar", DIRECTOR: "Director", MAESTRO: "Maestro"}
NIVEL_DESDE_TXT = {"SIN ACCESO": NINGUNO, "NINGUNO": NINGUNO, "VER": VER, "EDITAR": EDITAR, "DIRECTOR": DIRECTOR}
ROLES = ("PILOTO", "CONTABILIDAD", "OPERACIONES", "OMA", "COLABORADOR", "GERENCIA")
AREAS_BASE = ["GERENCIA", "CONTABILIDAD", "OPERACIONES", "OMA", "TRIPULACION", "COMERCIAL", "ADMINISTRATIVA"]
AREA_POR_ROL = {"PILOTO": "TRIPULACION", "CONTABILIDAD": "CONTABILIDAD", "OPERACIONES": "OPERACIONES", "OMA": "OMA",
                "GERENCIA": "GERENCIA", "COLABORADOR": None}
ROL_BASE_AREA = {"TRIPULACION": "PILOTO", "CONTABILIDAD": "CONTABILIDAD", "OPERACIONES": "OPERACIONES", "OMA": "OMA"}
# Módulos que se pueden otorgar (además de Inicio, OKR propio y Mi cuenta, que tiene todo el personal)
MODULOS_PERMISO = {
    "pilotos": "Subir documentos de vuelo",
    "contabilidad": "Contabilidad",
    "operaciones": "Operaciones",
    "oma": "OMA · Mantenimiento",
    "tablero": "Tablero ejecutivo (cifras financieras y comerciales)",
    "gerencia": "Gerencia (revisión general y cierres)",
    "tarifas": "Editar precios (combustible y tripulación)",
    "formulas": "Editar fórmulas (combustible y pago de pilotos)",
    "bolsa": "Bolsa de combustible (recargas, ajustes y límites)",
    "cxp": "Cuentas por pagar",
    "licencias": "Licencias y cursos del personal",
    "compras_aprobar": "Aprobar solicitudes de compra",
    "compras": "Gestionar solicitudes de compra aprobadas",
    "pqrs": "Atender PQRS de su área",
    "buzon": "Leer el buzón de quejas y denuncias (confidencial)",
}
PERMISOS_ROL = {
    "PILOTO": {"pilotos": EDITAR},
    "CONTABILIDAD": {"contabilidad": EDITAR, "tarifas": EDITAR, "formulas": EDITAR, "bolsa": VER, "cxp": EDITAR},
    "OPERACIONES": {"operaciones": EDITAR, "tarifas": EDITAR, "licencias": EDITAR, "pilotos": EDITAR},
    "OMA": {"oma": EDITAR},
    "COLABORADOR": {},
}
# Lo que gobierna el director de cada área (puede delegarlo a su equipo, sin ser maestro)
MODULOS_AREA = {"CONTABILIDAD": ["contabilidad", "tarifas", "formulas", "bolsa", "cxp", "pqrs"],
                "OPERACIONES": ["operaciones", "tarifas", "licencias", "pilotos", "pqrs"], "OMA": ["oma", "pqrs"],
                "TRIPULACION": ["pilotos", "pqrs"], "ADMINISTRATIVA": ["bolsa", "compras_aprobar", "compras", "pqrs"],
                "COMERCIAL": ["pqrs"]}   # el buzón NO se delega: solo Gerencia elige quién lo lee


def nivel_desde_texto(v) -> int | None:
    """'Ver' → 1 … ; vacío / '— (por rol)' → None (sin asignación explícita)."""
    s = sin_tildes(texto(v)).upper()
    if not s or s.startswith("—") or "POR ROL" in s or s == "-":
        return None
    for k, n in NIVEL_DESDE_TXT.items():
        if s.startswith(k):
            return n
    return None


def nivel_efectivo(rol, modulo, es_director=False, area=None, explicitos: dict | None = None, maestro=False) -> int:
    """Nivel final de un usuario en un módulo. Gerencia y el usuario maestro = MAESTRO.
    Una asignación explícita (de Gerencia o del director) prevalece sobre el perfil del rol."""
    if maestro or texto(rol).upper() == "GERENCIA":
        return MAESTRO
    explicitos = explicitos or {}
    if modulo in explicitos and explicitos[modulo] is not None:
        return int(explicitos[modulo])
    base = PERMISOS_ROL.get(texto(rol).upper(), {}).get(modulo, NINGUNO)
    if es_director and modulo in MODULOS_AREA.get(texto(area).upper(), ["pqrs"]):
        base = max(base, DIRECTOR)
    return base


def permisos_completos(rol, es_director=False, area=None, explicitos=None, maestro=False) -> dict:
    """Nivel final en cada módulo: perfil + dirección + permisos dados a mano."""
    return {m: nivel_efectivo(rol, m, es_director, area, explicitos, maestro) for m in MODULOS_PERMISO}


def es_director_de(usuario: dict) -> bool:
    """Director: marcado como director de su área o con nivel DIRECTOR en algún módulo (Gerencia siempre)."""
    if texto(usuario.get("rol")).upper() == "GERENCIA" or usuario.get("maestro"):
        return True
    if a_int(usuario.get("es_director"), 0):
        return True
    return any(v >= DIRECTOR for v in (usuario.get("permisos") or {}).values())


def validar_delegacion(otorgante: dict, destinatario: dict, modulo: str, nivel: int | None) -> str | None:
    """Devuelve None si la asignación es válida o el motivo del rechazo.
    Gerencia (maestro) asigna cualquier nivel hasta DIRECTOR. Un director solo asigna Ver/Editar/Sin acceso
    en los módulos que dirige, a personas de su área que no sean de Gerencia ni directores."""
    if modulo not in MODULOS_PERMISO:
        return "Módulo no válido."
    if nivel is not None and nivel not in (NINGUNO, VER, EDITAR, DIRECTOR):
        return "Nivel no válido."
    if texto(otorgante.get("cedula")) == texto(destinatario.get("cedula")) and not otorgante.get("maestro"):
        return "Nadie puede asignarse permisos a sí mismo."
    if texto(destinatario.get("rol")).upper() == "GERENCIA":
        return "Gerencia ya tiene el nivel maestro; no requiere asignaciones."
    if nivel_efectivo(otorgante.get("rol"), modulo, a_int(otorgante.get("es_director"), 0), otorgante.get("area"),
                      otorgante.get("permisos_explicitos"), otorgante.get("maestro")) >= MAESTRO:
        return None
    nivel_otorgante = (otorgante.get("permisos") or {}).get(modulo, NINGUNO)
    if nivel_otorgante < DIRECTOR:
        return f"Solo el director del módulo '{MODULOS_PERMISO[modulo]}' o Gerencia puede asignarlo."
    if nivel is not None and nivel >= DIRECTOR:
        return "Solo Gerencia puede nombrar directores."
    if texto(destinatario.get("area")).upper() != texto(otorgante.get("area")).upper():
        return "Solo puede asignar permisos a personas de su propia área."
    if a_int(destinatario.get("es_director"), 0):
        return "Los permisos de otro director los asigna Gerencia."
    return None


# ------------------------------------------------------------
# Periodos (meses y trimestres)
# ------------------------------------------------------------
def periodo_mes(d) -> str:
    """Fecha → '2026-12'."""
    d = parse_fecha(d) or date.today()
    return f"{d.year}-{d.month:02d}"


def periodo_trimestre(d) -> str:
    """Fecha → '2026-T4'."""
    d = parse_fecha(d) or date.today()
    return f"{d.year}-T{(d.month - 1) // 3 + 1}"


def rango_periodo(periodo: str) -> tuple[date | None, date | None]:
    """'2026-11' → (1-nov, 30-nov) · '2026-T4' → (1-oct, 31-dic) · '2026' → año completo."""
    p = texto(periodo).upper()
    m = re.fullmatch(r"(\d{4})-T([1-4])", p)
    if m:
        a, t = int(m.group(1)), int(m.group(2))
        ini = date(a, 3 * (t - 1) + 1, 1)
        fin_mes = 3 * t
        fin = date(a + (fin_mes == 12), fin_mes % 12 + 1, 1) - timedelta(days=1)
        return ini, fin
    m = re.fullmatch(r"(\d{4})-(\d{2})", p)
    if m and 1 <= int(m.group(2)) <= 12:
        a, mes = int(m.group(1)), int(m.group(2))
        return date(a, mes, 1), date(a + (mes == 12), mes % 12 + 1, 1) - timedelta(days=1)
    m = re.fullmatch(r"(\d{4})", p)
    if m:
        a = int(m.group(1))
        return date(a, 1, 1), date(a, 12, 31)
    return None, None


def meses_de_periodo(periodo: str) -> list[str]:
    """Meses que abarca un periodo."""
    ini, fin = rango_periodo(periodo)
    if not ini:
        return []
    out, d = [], ini
    while d <= fin:
        out.append(f"{d.year}-{d.month:02d}")
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return out


def periodos_recientes(hoy_: date, n_meses=12, n_trimestres=6) -> list[str]:
    """Trimestres y meses recientes (más nuevos primero) para selectores."""
    trims, d = [], hoy_
    for _ in range(n_trimestres):
        t = periodo_trimestre(d)
        if t not in trims:
            trims.append(t)
        d = rango_periodo(t)[0] - timedelta(days=1)
    meses, d = [], hoy_.replace(day=1)
    for _ in range(n_meses):
        meses.append(f"{d.year}-{d.month:02d}")
        d = (d - timedelta(days=1)).replace(day=1)
    return trims + meses


def periodos_futuros(hoy_: date, n_meses=3, n_trimestres=2) -> list[str]:
    """Próximos trimestres y meses (para planear objetivos por adelantado)."""
    trims, d = [], hoy_
    for _ in range(n_trimestres):
        d = rango_periodo(periodo_trimestre(d))[1] + timedelta(days=1)
        trims.append(periodo_trimestre(d))
    meses, d = [], hoy_.replace(day=1)
    for _ in range(n_meses):
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        meses.append(f"{d.year}-{d.month:02d}")
    return trims + meses


def nombre_periodo(periodo: str) -> str:
    """'2026-12' → 'Diciembre 2026'."""
    p = texto(periodo).upper()
    m = re.fullmatch(r"(\d{4})-T([1-4])", p)
    if m:
        return f"Trimestre {m.group(2)} · {m.group(1)}"
    m = re.fullmatch(r"(\d{4})-(\d{2})", p)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{MESES_ES[int(m.group(2))]} {m.group(1)}"
    return p


def fecha_en_periodo(fecha, periodo) -> bool:
    """¿La fecha cae en el periodo?"""
    f = parse_fecha(fecha)
    ini, fin = rango_periodo(periodo)
    return bool(f and ini and ini <= f <= fin)


# ------------------------------------------------------------
# Tarifas: combustible por estación/vigencia, valor del combustible y tripulación
# ------------------------------------------------------------
FORMULA_VALOR_COMBUSTIBLE_DEFECTO = "galones * precio_galon"
VARS_VALOR_COMBUSTIBLE = ("galones", "precio_galon", "litros", "sobretasa_galon", "iva_pct", "descuento_pct")


def _vigente(fila: dict, fecha: date) -> bool:
    """¿La fila está vigente en esa fecha?"""
    if not a_int(fila.get("activo"), 1):
        return False
    d, h = parse_fecha(fila.get("vigente_desde")), parse_fecha(fila.get("vigente_hasta"))
    return (d is None or d <= fecha) and (h is None or fecha <= h)


def precio_combustible_vigente(tarifas: list[dict], producto, estacion, fecha, proveedor=None) -> tuple[float | None, dict | None]:
    """Precio por galón vigente: la tarifa de la estación prevalece sobre la general (estación en blanco);
    entre varias, la de vigencia más reciente. (None, None) si no hay tarifa = dato manual pendiente."""
    f = parse_fecha(fecha)
    if f is None:
        return None, None
    prod, est, prov = norm_producto(producto), norm_iata(estacion), sin_tildes(texto(proveedor)).upper()
    candidatos = []
    for t in tarifas or []:
        if norm_producto(t.get("producto")) != prod or a_float(t.get("precio_galon")) is None or not _vigente(t, f):
            continue
        et = norm_iata(t.get("estacion"))
        tp = sin_tildes(texto(t.get("proveedor"))).upper()
        if (et and et != est) or (tp and tp != prov):
            continue
        candidatos.append(((2 if et else 0) + (1 if tp else 0), parse_fecha(t.get("vigente_desde")) or date.min, a_int(t.get("id"), 0), t))
    if not candidatos:
        return None, None
    candidatos.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    mejor = candidatos[0][3]
    return a_float(mejor.get("precio_galon")), mejor


def valor_combustible(galones, precio_galon, formula=None, extra: dict | None = None) -> tuple[float | None, str | None]:
    """Valor total del recibo con la fórmula parametrizable (por defecto galones × precio_galon).
    Variables opcionales en blanco hacen que el resultado quede pendiente (nunca bloquea)."""
    g, p = a_float(galones), a_float(precio_galon)
    if g is None or p is None:
        return None, None
    extra = extra or {}
    variables = {"galones": g, "precio_galon": p, "litros": g * LITROS_POR_GALON,
                 "sobretasa_galon": a_float(extra.get("sobretasa_galon")), "iva_pct": a_float(extra.get("iva_pct")),
                 "descuento_pct": a_float(extra.get("descuento_pct"))}
    expr = texto(formula) or FORMULA_VALOR_COMBUSTIBLE_DEFECTO
    val, err = evaluar_formula(expr, variables)
    if err:
        return None, err
    return (round(val) if val is not None else None), None


def tarifas_tripulacion_periodo(tarifas: list[dict], desde, hasta) -> tuple[dict, dict]:
    """De la tabla de tarifas de tripulación devuelve ({'PTL': v, 'PCA': v}, {cedula: v}) vigentes en el periodo
    (se toma la de vigencia más reciente que se cruce con el periodo)."""
    d, h = parse_fecha(desde) or date.min, parse_fecha(hasta) or date.max
    por_cat, por_persona = {}, {}
    orden = sorted([t for t in tarifas or [] if a_int(t.get("activo"), 1) and a_float(t.get("valor_hora")) is not None],
                   key=lambda t: (parse_fecha(t.get("vigente_desde")) or date.min, a_int(t.get("id"), 0)))
    for t in orden:
        vd, vh = parse_fecha(t.get("vigente_desde")) or date.min, parse_fecha(t.get("vigente_hasta")) or date.max
        if vd > h or vh < d:
            continue
        ced = solo_digitos(t.get("cedula"))
        if ced:
            por_persona[ced] = a_float(t.get("valor_hora"))
        else:
            cat = texto(t.get("categoria")).upper()
            if cat in ("PTL", "PCA"):
                por_cat[cat] = a_float(t.get("valor_hora"))
    return por_cat, por_persona


# ------------------------------------------------------------
# OKR y KPI
# ------------------------------------------------------------
SENTIDOS = {"MAYOR": "Mayor es mejor", "MENOR": "Menor es mejor"}
ESTADOS_TAREA = ("PENDIENTE", "CUMPLIDA", "NO_CUMPLIDA")
VALIDACIONES_TAREA = ("PENDIENTE", "APROBADA", "RECHAZADA")
PESOS_DESEMPENO_DEFECTO = {"okr": 35.0, "kpi": 35.0, "tareas": 15.0, "director": 15.0}


def _sentido(s) -> str:
    """MAYOR o MENOR (por defecto MAYOR)."""
    return "MENOR" if texto(s).upper().startswith("MEN") else "MAYOR"


def progreso_kr(inicial, meta, actual, sentido="MAYOR") -> float | None:
    """Avance 0..1 de un resultado clave. None si falta la meta o el valor actual (pendiente)."""
    m, a = a_float(meta), a_float(actual)
    if m is None or a is None:
        return None
    i = a_float(inicial, 0.0)
    if _sentido(sentido) == "MAYOR":
        if m == i:
            return 1.0 if a >= m else 0.0
        p = safe_div(a - i, m - i, 0.0)
    else:
        if m == i:
            return 1.0 if a <= m else 0.0
        p = safe_div(i - a, i - m, 0.0)
    return max(0.0, min(1.0, p))


def promedio_ponderado(pares: list[tuple[float | None, float | None]]) -> float | None:
    """[(valor, peso)] ignorando valores None; peso vacío = 1."""
    num = den = 0.0
    for v, w in pares:
        if v is None:
            continue
        w = a_float(w, 1.0)
        if w is None or w <= 0:
            w = 1.0
        num += v * w
        den += w
    return num / den if den else None


def progreso_objetivo(krs: list[dict]) -> float | None:
    """Avance de un objetivo: promedio ponderado de sus resultados clave."""
    return promedio_ponderado([(progreso_kr(k.get("valor_inicial"), k.get("meta"), k.get("valor_actual"), k.get("sentido")),
                                k.get("peso")) for k in krs])


def cumplimiento_kpi(valor, meta, sentido="MAYOR", tope=1.5) -> float | None:
    """Razón de cumplimiento (1.0 = meta exacta). Menor-es-mejor: meta/valor. Con tope para no distorsionar."""
    v, m = a_float(valor), a_float(meta)
    if v is None or m is None:
        return None
    if _sentido(sentido) == "MAYOR":
        if m == 0:
            return 1.0 if v >= 0 else 0.0
        r = v / m
    else:
        if v <= 0:
            return tope if m >= 0 else 0.0
        r = m / v
    return max(0.0, min(float(tope), r))


def semaforo(ratio, umbral_amarillo=0.9) -> str | None:
    """VERDE si cumple, AMARILLO si está cerca, ROJO si no."""
    if ratio is None:
        return None
    if ratio >= 1.0:
        return "VERDE"
    return "AMARILLO" if ratio >= a_float(umbral_amarillo, 0.9) else "ROJO"


def evaluar_tareas(tareas: list[dict], hoy_: date) -> dict:
    """Puntaje de tareas: cumplidas (no rechazadas por el director) / evaluables.
    Evaluables = marcadas por el empleado o vencidas sin marcar (cuentan como no cumplidas)."""
    c = {"total": 0, "cumplidas": 0, "no_cumplidas": 0, "vencidas": 0, "pendientes": 0, "por_validar": 0, "rechazadas": 0}
    for t in tareas:
        c["total"] += 1
        est, val = texto(t.get("estado")).upper() or "PENDIENTE", texto(t.get("validacion_director")).upper() or "PENDIENTE"
        lim = parse_fecha(t.get("fecha_limite"))
        if est == "CUMPLIDA":
            if val == "RECHAZADA":
                c["rechazadas"] += 1
                c["no_cumplidas"] += 1
            else:
                c["cumplidas"] += 1
                c["por_validar"] += 1 if val == "PENDIENTE" else 0
        elif est == "NO_CUMPLIDA":
            c["no_cumplidas"] += 1
        elif lim and lim < hoy_:
            c["vencidas"] += 1
        else:
            c["pendientes"] += 1
    evaluables = c["cumplidas"] + c["no_cumplidas"] + c["vencidas"]
    c["evaluables"] = evaluables
    c["puntaje"] = safe_div(c["cumplidas"], evaluables, None) if evaluables else None
    return c


def puntaje_final(componentes: dict, pesos: dict | None = None) -> float | None:
    """Puntaje 0-100 ponderado con los componentes disponibles (los pesos se re-normalizan)."""
    pesos = pesos or PESOS_DESEMPENO_DEFECTO
    pares = []
    for k, v in componentes.items():
        if v is None:
            continue
        pares.append((max(0.0, min(1.0, float(v))) * 100, pesos.get(k, 0) or 0))
    pares = [(v, w) for v, w in pares if w > 0]
    if not pares:
        return None
    return round(sum(v * w for v, w in pares) / sum(w for _, w in pares), 1)


def calificacion_texto(p) -> str:
    """Puntaje → 'Sobresaliente', 'Cumple'…"""
    if p is None:
        return "Sin datos"
    return "Sobresaliente" if p >= 90 else ("Cumple" if p >= 75 else ("En desarrollo" if p >= 60 else "Requiere plan de mejora"))


# ------------------------------------------------------------
# Vencimientos (aeronaves y tripulación)
# ------------------------------------------------------------
DOCS_AERONAVE = ["Certificado de aeronavegabilidad", "Certificado de matrícula", "Póliza de responsabilidad civil",
                 "Licencia de estación de radio", "ELT · batería / registro", "Peso y balance (pesaje)", "Otro"]
DOCS_TRIPULANTE = ["Licencia de piloto", "Certificado médico", "Chequeo de competencia (proficiency)",
                   "Curso recurrente", "Habilitación de tipo", "Otro"]


def estado_vencimiento(fecha_venc, hoy_: date, alerta_dias=30) -> tuple[str, int | None]:
    """VENCIDO, POR VENCER o VIGENTE, con los días que faltan."""
    f = parse_fecha(fecha_venc)
    if f is None:
        return "SIN FECHA", None
    dias = (f - hoy_).days
    if dias < 0:
        return "VENCIDO", dias
    if dias <= int(a_float(alerta_dias, 30) or 30):
        return "POR VENCER", dias
    return "VIGENTE", dias


def documentos_vencidos(docs: list[dict], entidad, fecha) -> list[dict]:
    """Documentos críticos de la entidad (matrícula o cédula) vencidos en la fecha del vuelo."""
    f = parse_fecha(fecha)
    if f is None or es_vacio(entidad):
        return []
    ent = texto(entidad).upper().replace("-", "").replace(" ", "")
    out = []
    for d in docs or []:
        e = texto(d.get("entidad")).upper().replace("-", "").replace(" ", "")
        if e != ent or not a_int(d.get("critico"), 1) or not a_int(d.get("activo"), 1):
            continue
        v = parse_fecha(d.get("fecha_vencimiento"))
        if v is not None and v < f:
            out.append(d)
    return out


# ------------------------------------------------------------
# Peso y balance (MTOW) y restricción por pista
# ------------------------------------------------------------
LBS_A_KG = 0.45359237


def peso_despegue(peso_vacio_kg, tripulantes, peso_tripulante_kg, pax_total, peso_pax_kg, bebes=0, peso_bebe_kg=None,
                  carga_kg=0, carga_transito_kg=0, combustible_lbs=None) -> tuple[float | None, dict, list[str]]:
    """Peso estimado de despegue (kg). Devuelve (peso, detalle, faltantes). Si falta un parámetro esencial
    el peso queda en None (pendiente) y se listan los faltantes: nunca se inventa un peso."""
    falt = []
    bev = a_float(peso_vacio_kg)
    if bev is None:
        falt.append("peso vacío operativo")
    trip = a_float(tripulantes)
    wtrip = a_float(peso_tripulante_kg)
    if trip and wtrip is None:
        falt.append("peso estándar tripulante")
    pax = a_float(pax_total, 0.0) or 0.0
    beb = a_float(bebes, 0.0) or 0.0
    wpax = a_float(peso_pax_kg)
    if pax - beb > 0 and wpax is None:
        falt.append("peso estándar pasajero")
    wbeb = a_float(peso_bebe_kg)
    if beb > 0 and wbeb is None:
        wbeb = 0.0  # si no se parametriza, el bebé de brazos no suma peso propio (va en el adulto)
    fuel = a_float(combustible_lbs)
    if fuel is None:
        falt.append("combustible a bordo (lbs)")
    det = {"peso_vacio_kg": bev, "tripulacion_kg": (trip or 0) * (wtrip or 0),
           "pasajeros_kg": max(0.0, pax - beb) * (wpax or 0) + beb * (wbeb or 0),
           "carga_kg": (a_float(carga_kg, 0.0) or 0.0) + (a_float(carga_transito_kg, 0.0) or 0.0),
           "combustible_kg": (fuel or 0.0) * LBS_A_KG}
    if falt:
        return None, det, falt
    return round(sum(v for v in det.values() if v is not None), 1), det, []


def margen_peso(tow, mtow_modelo, limite_pista=None) -> tuple[float | None, float | None, str]:
    """(límite aplicable, margen kg, estado) — estado: OK / EXCEDE / SIN LÍMITE / PENDIENTE."""
    limites = [x for x in (a_float(mtow_modelo), a_float(limite_pista)) if x]
    if tow is None:
        return (min(limites) if limites else None), None, "PENDIENTE"
    if not limites:
        return None, None, "SIN LÍMITE"
    lim = min(limites)
    m = round(lim - float(tow), 1)
    return lim, m, ("OK" if m >= 0 else "EXCEDE")


# ------------------------------------------------------------
# Itinerario programado vs. ejecutado
# ------------------------------------------------------------
def cruzar_itinerario(programados: list[dict], tramos: list[dict], fichas: list[dict], ahora_local: datetime,
                      horas_alerta=6.0) -> tuple[list[dict], list[dict]]:
    """Cruza cada vuelo programado con el libro (tramo) y la ficha del día. Devuelve (estado_por_programado,
    tramos_no_programados). Un vuelo es alerta cuando ya pasó su hora de llegada + horas_alerta y le faltan soportes."""
    usados_t, usados_f, out = set(), set(), []
    for p in sorted(programados, key=lambda x: (texto(x.get("fecha")), a_int(x.get("hora_salida_min"), 0))):
        fp = parse_fecha(p.get("fecha"))
        if not fp or texto(p.get("estado")).upper() == "CANCELADO":
            out.append({**p, "tramo_id": None, "ficha_id": None, "estado_soportes": "CANCELADO", "faltantes": "", "alerta": False})
            continue
        nro_p = solo_digitos(p.get("numero_vuelo"))
        mat_p = matricula_compacta(p.get("matricula"))
        o, d = norm_iata(p.get("origen")), norm_iata(p.get("destino"))

        def _score(t, fecha_campo, hora_campo, nro_campo):
            if parse_fecha(t.get(fecha_campo)) != fp:
                return -1
            s = 0
            if mat_p and matricula_compacta(t.get("matricula")) and matricula_compacta(t.get("matricula")) != mat_p:
                return -1
            nt = solo_digitos(t.get(nro_campo))
            if nro_p and nt and nt == nro_p:
                s += 60
            if o and d and norm_iata(t.get("origen")) == o and norm_iata(t.get("destino")) == d:
                s += 50
            hp, ht = a_int(p.get("hora_salida_min")), a_int(t.get(hora_campo))
            if hp is not None and ht is not None:
                s += max(0, 30 - abs(hp - ht) / 6)
            return s

        mejor_t = max(((t, _score(t, "fecha", "hora_salida_min", "numero_vuelo")) for t in tramos if t.get("id") not in usados_t),
                      key=lambda x: x[1], default=(None, -1))
        mejor_f = max(((f, _score(f, "fecha", "hora_min", "numero_vuelo")) for f in fichas if f.get("id") not in usados_f),
                      key=lambda x: x[1], default=(None, -1))
        tramo = mejor_t[0] if mejor_t[1] >= 50 else None
        ficha = mejor_f[0] if mejor_f[1] >= 50 else None
        if tramo:
            usados_t.add(tramo.get("id"))
        if ficha:
            usados_f.add(ficha.get("id"))
        falt = [n for n, x in (("Libro de vuelo", tramo), ("Ficha / cierre", ficha)) if x is None]
        estado = "COMPLETO" if not falt else ("SIN SOPORTES" if len(falt) == 2 else "INCOMPLETO")
        llegada = a_int(p.get("hora_llegada_min"))
        ref = llegada if llegada is not None else (a_int(p.get("hora_salida_min"), 0) or 0) + 120
        limite = datetime.combine(fp, time(0, 0)) + timedelta(minutes=ref) + timedelta(hours=a_float(horas_alerta, 6.0) or 6.0)
        out.append({**p, "tramo_id": tramo.get("id") if tramo else None, "ficha_id": ficha.get("id") if ficha else None,
                    "estado_soportes": estado, "faltantes": ", ".join(falt), "alerta": bool(falt) and ahora_local > limite})
    no_prog = [t for t in tramos if t.get("id") not in usados_t]
    return out, no_prog


# ------------------------------------------------------------
# Conciliación a 3 vías con la facturación del proveedor (Terpel)
# ------------------------------------------------------------
CAMPOS_FACTURA = {"numero_factura": "N° factura", "recibo": "Recibo o tiquete", "fecha": "Fecha de entrega",
                  "estacion": "Estación / aeropuerto", "producto": "Producto", "matricula": "Matrícula",
                  "galones": "Galones", "precio_galon": "Precio por galón", "valor_total": "Valor total"}
_ALIAS_FACTURA = {
    "numero_factura": ["factura", "no factura", "nro factura", "numero factura", "n factura", "prefijo"],
    "recibo": ["recibo", "tiquete", "ticket", "remision", "boleta", "boleto", "comprobante entrega", "entrega", "vale", "documento"],
    "fecha": ["fecha entrega", "fecha despacho", "fecha suministro", "fecha consumo", "fecha"],
    "estacion": ["estacion", "aeropuerto", "planta", "sitio", "punto", "base", "ciudad"],
    "producto": ["producto", "combustible", "material", "articulo", "descripcion"],
    "matricula": ["matricula", "aeronave", "placa", "avion", "hk"],
    "galones": ["galones", "cantidad", "volumen", "gal", "cant"],
    "precio_galon": ["precio unitario", "valor unitario", "vr unitario", "precio galon", "unitario", "precio"],
    "valor_total": ["valor total", "total", "importe", "neto", "valor", "subtotal"],
}


def _norm_enc(s) -> str:
    """Título de columna sin tildes, signos ni mayúsculas."""
    s = sin_tildes(texto(s)).lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def detectar_columnas_factura(encabezados: list) -> dict:
    """Asigna cada campo de la factura a la columna más probable del archivo del proveedor (por nombre)."""
    usados, out = set(), {}
    norm = {h: _norm_enc(h) for h in encabezados}
    for campo, alias in _ALIAS_FACTURA.items():
        mejor, mejor_s = None, 0
        for h, n in norm.items():
            if h in usados or not n:
                continue
            for i, a in enumerate(alias):
                if n == a:
                    s = 100 - i
                elif re.search(rf"\b{re.escape(a)}\b", n):
                    s = 60 - i - len(n) / 100
                else:
                    continue
                if s > mejor_s:
                    mejor, mejor_s = h, s
        if mejor is not None:
            out[campo] = mejor
            usados.add(mejor)
    return out


def normalizar_fila_factura(fila: dict, mapa: dict) -> dict:
    """Fila del archivo del proveedor → campos del sistema."""
    g = lambda c: fila.get(mapa[c]) if mapa.get(c) in fila else None
    galones, precio, total = a_float(g("galones")), a_float(g("precio_galon")), a_float(g("valor_total"))
    if precio is None and galones and total:
        precio = round(safe_div(total, galones), 4)
    f = parse_fecha(g("fecha"))
    return {"numero_factura": texto(g("numero_factura")) or None, "recibo": texto(g("recibo")) or None,
            "fecha": f.isoformat() if f else None, "estacion": norm_iata(g("estacion")) or (texto(g("estacion"))[:20] or None),
            "producto": norm_producto(g("producto")) if not es_vacio(g("producto")) else None,
            "matricula": norm_matricula(g("matricula")) or None, "galones": galones, "precio_galon": precio, "valor_total": total}


def conciliar_facturas(facturas: list[dict], recibos: list[dict], conciliacion_libro: dict | None = None,
                       tol_pct=2.0, tol_abs=2.0) -> list[dict]:
    """Cruce factura ↔ recibo (y el recibo ↔ libro ya calculado). Prioriza el número de recibo;
    si no coincide, fecha + estación + galones (+ matrícula)."""
    conciliacion_libro = conciliacion_libro or {}
    usados, res = set(), []
    for fa in facturas:
        rf = _ult_digitos(fa.get("recibo"), 6)
        ff, gf = parse_fecha(fa.get("fecha")), a_float(fa.get("galones"))
        mejor, mejor_s = None, 0.0
        for q in recibos:
            if q.get("id") in usados:
                continue
            s = 0.0
            rq = {_ult_digitos(q.get("recibo"), 6), _ult_digitos(q.get("numero_boleto"), 6)} - {""}
            if rf and rf in rq:
                s += 120
            fq = parse_fecha(q.get("fecha_consumo"))
            if ff and fq:
                dd = abs((ff - fq).days)
                if dd > 3 and s < 120:
                    continue
                s += max(0, 20 - dd * 8)
            gq = a_float(q.get("galones"))
            if gf is not None and gq is not None:
                s += max(0.0, 30 - abs(gf - gq) * 3)
            if fa.get("estacion") and norm_iata(q.get("estacion")) == norm_iata(fa.get("estacion")):
                s += 15
            if fa.get("matricula") and matricula_compacta(q.get("matricula")) == matricula_compacta(fa.get("matricula")):
                s += 15
            if s > mejor_s:
                mejor, mejor_s = q, s
        fila = {**fa, "tiquete_id": None, "gal_tiquete": None, "dif_gal": None, "estado_factura": "SIN TIQUETE",
                "estado_libro": None, "estado_3v": "SIN TIQUETE"}
        if mejor is not None and mejor_s >= 45:
            usados.add(mejor.get("id"))
            gq = a_float(mejor.get("galones"))
            dif = round(gf - gq, 1) if gf is not None and gq is not None else None
            tol = max(a_float(tol_abs, 2.0), abs(gq or 0) * a_float(tol_pct, 2.0) / 100.0)
            ok_gal = dif is not None and abs(dif) <= tol
            libro = (conciliacion_libro.get(mejor.get("id")) or {}).get("estado")
            e3 = "CONCILIADO 3 VÍAS" if ok_gal and libro == "CONCILIADO" else (
                "DIFERENCIA GALONES" if not ok_gal else ("FALTA LIBRO DE VUELO" if libro in (None, "SIN LIBRO DE VUELO") else "REVISAR LIBRO"))
            fila.update({"tiquete_id": mejor.get("id"), "gal_tiquete": gq, "dif_gal": dif,
                         "estado_factura": "CONCILIADO" if ok_gal else "DIFERENCIA GALONES", "estado_libro": libro, "estado_3v": e3})
        res.append(fila)
    return res


# ------------------------------------------------------------
# Plano contable para Siigo (comprobantes contables)
# ------------------------------------------------------------
SIIGO_CAMPOS = {"tipo_comprobante": "Tipo de comprobante", "consecutivo": "Número / consecutivo", "fecha": "Fecha (DD/MM/AAAA)",
                "cuenta": "Cuenta contable (PUC)", "tercero": "Identificación del tercero", "sucursal": "Sucursal",
                "detalle": "Concepto / detalle", "debito": "Débito", "credito": "Crédito", "centro_costo": "Centro de costos",
                "base": "Base gravable", "vacio": "(dejar vacía)"}
# Orden por defecto: verificar contra la plantilla que descarga Siigo (cambia entre Siigo Nube, Pyme y Contador)
SIIGO_LAYOUT_DEFECTO = [["Tipo de comprobante", "tipo_comprobante"], ["Número", "consecutivo"], ["Fecha", "fecha"],
                        ["Cuenta contable", "cuenta"], ["Tercero", "tercero"], ["Concepto / detalle", "detalle"],
                        ["Débito", "debito"], ["Crédito", "credito"], ["Centro de costos", "centro_costo"]]
_ALIAS_SIIGO = {"tipo_comprobante": ["tipo de comprobante", "tipo comprobante", "comprobante"],
                "consecutivo": ["consecutivo", "numero", "no comprobante", "número"],
                "fecha": ["fecha elaboracion", "fecha"], "cuenta": ["cuenta contable", "codigo cuenta", "cuenta"],
                "tercero": ["identificacion tercero", "nit", "tercero", "identificacion"], "sucursal": ["sucursal"],
                "detalle": ["descripcion", "concepto", "detalle", "observaciones"], "debito": ["debito", "débito", "debe"],
                "credito": ["credito", "crédito", "haber"], "centro_costo": ["centro costo", "centro de costos", "subcentro", "centro"],
                "base": ["base gravable", "base"]}


def layout_desde_encabezados(encabezados: list) -> list[list]:
    """Lee la fila de encabezados de la plantilla real de Siigo y asigna cada columna a un campo conocido."""
    out = []
    for h in encabezados:
        n = _norm_enc(h)
        campo, mejor = "vacio", 0
        for c, alias in _ALIAS_SIIGO.items():
            for a in alias:
                na = _norm_enc(a)
                if n == na:
                    s = 1000
                elif na and re.search(rf"\b{re.escape(na)}\b", n):
                    s = len(na) + (50 if n.startswith(na) else 0)   # el alias más largo y al inicio gana
                else:
                    continue
                if s > mejor:
                    campo, mejor = c, s
        out.append([texto(h), campo])
    return out


def asientos_combustible(recibos: list[dict], cfg: dict, centros: dict | None = None) -> list[dict]:
    """Un comprobante por recibo valorizado: Débito gasto combustible (centro de costo = aeronave) /
    Crédito cuenta por pagar al proveedor. Cuentas en blanco quedan pendientes (no se inventan)."""
    centros = centros or {}
    out, n = [], a_int(cfg.get("consecutivo_inicial"), 1) or 1
    for q in recibos:
        valor = a_float(q.get("valor_total"))
        if not valor:
            continue
        f = parse_fecha(q.get("fecha_consumo"))
        det = f"Combustible {texto(q.get('producto'))} {texto(q.get('matricula'))} recibo {texto(q.get('recibo'))} {a_float(q.get('galones'), 0):,.1f} gal".strip()
        comun = {"tipo_comprobante": cfg.get("tipo_comprobante"), "consecutivo": n, "fecha": f.strftime("%d/%m/%Y") if f else None,
                 "sucursal": cfg.get("sucursal"), "detalle": det[:250], "origen": "COMBUSTIBLE", "registro_id": q.get("id")}
        cc = centros.get(norm_matricula(q.get("matricula"))) or cfg.get("centro_costo_defecto")
        out.append({**comun, "cuenta": cfg.get("cuenta_gasto_combustible"), "tercero": cfg.get("nit_proveedor"),
                    "debito": round(valor, 2), "credito": 0.0, "centro_costo": cc})
        out.append({**comun, "cuenta": cfg.get("cuenta_proveedor"), "tercero": cfg.get("nit_proveedor"),
                    "debito": 0.0, "credito": round(valor, 2), "centro_costo": None})
        n += 1
    return out


def asientos_honorarios(liquidacion: list[dict], periodo: str, cfg: dict, consecutivo_inicial=1) -> list[dict]:
    """Un comprobante por tripulante: Débito gasto honorarios / Crédito retención (si se parametriza %) y
    Crédito honorarios por pagar, todos con el tercero = cédula del piloto."""
    out, n = [], a_int(consecutivo_inicial, 1) or 1
    _, fin = rango_periodo(periodo)
    fecha = fin.strftime("%d/%m/%Y") if fin else None
    pct = a_float(cfg.get("retencion_honorarios_pct"))
    for r in liquidacion:
        total = a_float(r.get("TOTAL A PAGAR (COP)"))
        ced = solo_digitos(r.get("CEDULA"))
        if not total:
            continue
        comun = {"tipo_comprobante": cfg.get("tipo_comprobante"), "consecutivo": n, "fecha": fecha, "sucursal": cfg.get("sucursal"),
                 "detalle": f"Honorarios tripulación {texto(r.get('CATEGORIA'))} {texto(r.get('NOMBRE'))} {nombre_periodo(periodo)}"[:250],
                 "origen": "HONORARIOS", "registro_id": ced or texto(r.get("NOMBRE"))}
        ret = round(total * pct / 100.0) if pct else 0.0
        out.append({**comun, "cuenta": cfg.get("cuenta_gasto_honorarios"), "tercero": ced or None, "debito": round(total, 2),
                    "credito": 0.0, "centro_costo": cfg.get("centro_costo_tripulacion")})
        if ret:
            out.append({**comun, "cuenta": cfg.get("cuenta_retencion_honorarios"), "tercero": ced or None, "debito": 0.0,
                        "credito": float(ret), "centro_costo": None})
        out.append({**comun, "cuenta": cfg.get("cuenta_honorarios_por_pagar"), "tercero": ced or None, "debito": 0.0,
                    "credito": round(total - ret, 2), "centro_costo": None})
        n += 1
    return out


def validar_asientos(lineas: list[dict]) -> list[str]:
    """Comprobantes descuadrados y celdas obligatorias pendientes (no bloquea: informa)."""
    avisos, sumas = [], {}
    for li in lineas:
        k = (li.get("origen"), li.get("consecutivo"))
        d, c = a_float(li.get("debito"), 0.0) or 0.0, a_float(li.get("credito"), 0.0) or 0.0
        s = sumas.setdefault(k, [0.0, 0.0])
        s[0] += d
        s[1] += c
    for (orig, num), (d, c) in sumas.items():
        if abs(d - c) > 0.5:
            avisos.append(f"Comprobante {orig} #{num} descuadrado: débitos {d:,.0f} ≠ créditos {c:,.0f}.")
    faltan = {}
    for li in lineas:
        for campo in ("tipo_comprobante", "cuenta", "tercero", "fecha"):
            if es_vacio(li.get(campo)):
                faltan[campo] = faltan.get(campo, 0) + 1
    for campo, n in faltan.items():
        avisos.append(f"{n} línea(s) con '{SIIGO_CAMPOS[campo]}' en blanco (complételo en Contabilidad → Siigo → Configuración contable).")
    return avisos


def filas_siigo(lineas: list[dict], layout: list[list]) -> tuple[list[str], list[list]]:
    """Aplica el diseño de columnas (encabezado de la plantilla → campo) a las líneas contables."""
    enc = [texto(h) for h, _ in layout]
    filas = []
    for li in lineas:
        filas.append([None if c == "vacio" else li.get(c) for _, c in layout])
    return enc, filas
