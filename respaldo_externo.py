# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Respaldo externo automático y cifrado (respaldo_externo.py)

Copia diaria FUERA del servidor (almacenamiento compatible con S3: AWS S3, Cloudflare R2, Backblaze B2, Wasabi, MinIO):
  * Base de datos completa (copia consistente con la API de respaldo de SQLite).
  * Evidencias (fotos) de forma incremental: solo las nuevas o modificadas.
  * Todo se cifra ANTES de salir del servidor con AES-256-GCM por bloques (clave derivada con scrypt
    de la frase BACKUP_CLAVE_CIFRADO). Sin esa frase nadie puede leer las copias, ni el proveedor de nube.
  * Programador en segundo plano (un solo hilo por proceso + candado de archivo): si la copia del día no se ha hecho
    y ya pasó la hora configurada, se ejecuta sola. También se puede lanzar a mano desde Gerencia.

Secretos: BACKUP_S3_BUCKET, BACKUP_S3_ACCESS_KEY, BACKUP_S3_SECRET_KEY, BACKUP_CLAVE_CIFRADO
          (opcionales) BACKUP_S3_ENDPOINT, BACKUP_S3_REGION, BACKUP_PREFIJO.
Si no están configurados, nada falla: la sección muestra cómo activarlo.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import struct
import tempfile
import threading
import time
from datetime import timedelta
from pathlib import Path

import database as db
import rules_engine as R

log = logging.getLogger("moon.respaldo")

MAGIA = b"MOONBK1\x00"
BLOQUE = 4 * 1024 * 1024
_HILO = {"iniciado": False}
_CANDADO_PROCESO = threading.Lock()


# ============================================================
# Cifrado por bloques (AES-256-GCM, scrypt)
# ============================================================
def _clave(frase: str, sal: bytes) -> bytes:
    """Clave de cifrado a partir de la frase."""
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=sal, length=32, n=2 ** 15, r=8, p=1).derive(frase.encode("utf-8"))


def cifrar_archivo(origen: Path, destino: Path, frase: str) -> int:
    """Cifra 'origen' en 'destino'. Cada bloque lleva su número y la marca de último bloque como datos
    autenticados: reordenar, quitar o truncar bloques hace fallar el descifrado. Devuelve bytes escritos."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    sal = os.urandom(16)
    aes = AESGCM(_clave(frase, sal))
    escritos = 0
    tam = origen.stat().st_size
    with open(origen, "rb") as fi, open(destino, "wb") as fo:
        cab = MAGIA + sal + struct.pack(">I", BLOQUE)
        fo.write(cab)
        escritos += len(cab)
        i, leidos = 0, 0
        while True:
            dato = fi.read(BLOQUE)
            leidos += len(dato)
            ultimo = leidos >= tam
            nonce = os.urandom(12)
            ct = aes.encrypt(nonce, dato, struct.pack(">Q?", i, ultimo))
            fo.write(nonce + struct.pack(">I", len(ct)) + ct)
            escritos += 16 + len(ct)
            i += 1
            if ultimo:
                break
    return escritos


def descifrar_archivo(origen: Path, destino: Path, frase: str) -> None:
    """Abre un archivo cifrado del respaldo."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    with open(origen, "rb") as fi:
        if fi.read(8) != MAGIA:
            raise ValueError("El archivo no es un respaldo cifrado de Moon Aerolínea.")
        sal = fi.read(16)
        fi.read(4)
        aes = AESGCM(_clave(frase, sal))
        i, terminado = 0, False
        with open(destino, "wb") as fo:
            while True:
                nonce = fi.read(12)
                if not nonce:
                    break
                n = struct.unpack(">I", fi.read(4))[0]
                ct = fi.read(n)
                dato = None
                for ultimo in (False, True):
                    try:
                        dato = aes.decrypt(nonce, ct, struct.pack(">Q?", i, ultimo))
                        terminado = ultimo
                        break
                    except InvalidTag:
                        continue
                if dato is None:
                    raise ValueError("Frase de cifrado incorrecta o archivo alterado.")
                fo.write(dato)
                i += 1
                if terminado:
                    break
        if not terminado:
            raise ValueError("El respaldo está incompleto (truncado).")


def descifrar_bytes(contenido: bytes, frase: str) -> bytes:
    """Abre un contenido cifrado del respaldo."""
    with tempfile.TemporaryDirectory() as tmp:
        a, b = Path(tmp) / "in.enc", Path(tmp) / "out"
        a.write_bytes(contenido)
        descifrar_archivo(a, b, frase)
        return b.read_bytes()


# ============================================================
# Configuración y cliente S3
# ============================================================
def config() -> dict:
    """Datos de conexión del respaldo externo (de los secretos)."""
    s = db.secret
    return {"bucket": s("BACKUP_S3_BUCKET"), "access": s("BACKUP_S3_ACCESS_KEY"), "secret": s("BACKUP_S3_SECRET_KEY"),
            "endpoint": s("BACKUP_S3_ENDPOINT") or None, "region": s("BACKUP_S3_REGION") or "us-east-1",
            "frase": s("BACKUP_CLAVE_CIFRADO"), "prefijo": (s("BACKUP_PREFIJO") or "moon-aerolinea").strip("/")}


def configurado() -> tuple[bool, str]:
    """¿Están completos los datos del respaldo externo? Devuelve (sí o no, mensaje)."""
    c = config()
    faltan = [n for n, k in (("BACKUP_S3_BUCKET", "bucket"), ("BACKUP_S3_ACCESS_KEY", "access"),
                             ("BACKUP_S3_SECRET_KEY", "secret"), ("BACKUP_CLAVE_CIFRADO", "frase")) if not c[k]]
    if faltan:
        return False, "Respaldo externo no configurado. Faltan: " + ", ".join(faltan) + "."
    if len(str(c["frase"])) < 16:
        return False, "BACKUP_CLAVE_CIFRADO debe tener al menos 16 caracteres."
    import importlib.util
    if importlib.util.find_spec("boto3") is None or importlib.util.find_spec("cryptography") is None:
        return False, "Faltan las librerías boto3 / cryptography (están en requirements.txt)."
    return True, f"Destino: {c['bucket']}/{c['prefijo']}" + (f" · {c['endpoint']}" if c["endpoint"] else "")


def _s3():
    """Conexión con el almacenamiento externo."""
    import boto3
    from botocore.config import Config
    c = config()
    extra = {}
    if c["endpoint"]:
        # Proveedores compatibles (R2, B2, Wasabi): boto3 ≥1.36 envía sumas CRC nuevas por defecto que
        # algunos rechazan; se envían solo cuando la operación las exige (la integridad la da el cifrado GCM).
        extra = {"request_checksum_calculation": "when_required", "response_checksum_validation": "when_required"}
    return boto3.client("s3", aws_access_key_id=c["access"], aws_secret_access_key=c["secret"], endpoint_url=c["endpoint"],
                        region_name=c["region"], config=Config(retries={"max_attempts": 5, "mode": "standard"},
                                                               connect_timeout=20, read_timeout=120, **extra))


def _manifiesto_path() -> Path:
    """Archivo que recuerda qué fotos ya se subieron."""
    return db.DATA_DIR / "respaldo_externo_manifiesto.json"


def _leer_manifiesto() -> dict:
    """Lee qué fotos ya se subieron."""
    try:
        return json.loads(_manifiesto_path().read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _guardar_manifiesto(m: dict):
    """Guarda qué fotos ya se subieron."""
    tmp = _manifiesto_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False), "utf-8")
    os.replace(tmp, _manifiesto_path())


def _sha(p: Path) -> str:
    """Huella SHA-256 de un archivo."""
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


# ============================================================
# Ejecución
# ============================================================
def ejecutar_respaldo(ejecutado_por: str = "SISTEMA", progreso=None) -> dict:
    """Sube la base completa y las evidencias nuevas, cifradas. Devuelve un resumen. Nunca lanza excepción."""
    ok, msg = configurado()
    if not ok:
        return {"ok": False, "mensaje": msg}
    if not _CANDADO_PROCESO.acquire(blocking=False):
        return {"ok": False, "mensaje": "Ya hay un respaldo externo en curso."}
    candado = None
    try:
        import fcntl
        candado = open(db.DATA_DIR / "respaldo_externo.lock", "w")
        try:
            fcntl.flock(candado, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"ok": False, "mensaje": "Otro proceso está haciendo el respaldo externo."}
        return _ejecutar(ejecutado_por, progreso)
    except ImportError:  # Windows: sin fcntl, basta el candado del proceso
        return _ejecutar(ejecutado_por, progreso)
    finally:
        if candado:
            candado.close()
        _CANDADO_PROCESO.release()


def _ejecutar(ejecutado_por, progreso) -> dict:
    """Sube la base y las fotos nuevas, cifradas."""
    c = config()
    s3 = _s3()
    subidos, nbytes = 0, 0
    marca = db.ahora().strftime("%Y%m%d_%H%M%S")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Base de datos (copia consistente) cifrada
            copia = db.respaldo_db("externo")
            enc = Path(tmp) / (copia.name + ".enc")
            nbytes += cifrar_archivo(copia, enc, c["frase"])
            clave_db = f"{c['prefijo']}/base_datos/{copia.name}.enc"
            s3.upload_file(str(enc), c["bucket"], clave_db, ExtraArgs={"Metadata": {"sha256-original": _sha(copia)}})
            subidos += 1
            if progreso:
                progreso(0.2, "Base de datos respaldada")
            # 2) Evidencias incrementales
            man = _leer_manifiesto()
            archivos = sorted(p for p in db.EVIDENCIAS_DIR.rglob("*") if p.is_file()) if db.EVIDENCIAS_DIR.exists() else []
            pend = []
            for p in archivos:
                rel = str(p.relative_to(db.DATA_DIR)).replace("\\", "/")
                st = p.stat()
                previo = man.get(rel) or {}
                if previo.get("tam") == st.st_size and previo.get("mtime") == int(st.st_mtime):
                    continue
                pend.append((p, rel, st))
            for i, (p, rel, st) in enumerate(pend, 1):
                enc_i = Path(tmp) / "ev.enc"
                nbytes += cifrar_archivo(p, enc_i, c["frase"])
                s3.upload_file(str(enc_i), c["bucket"], f"{c['prefijo']}/{rel}.enc")
                man[rel] = {"tam": st.st_size, "mtime": int(st.st_mtime), "sha256": _sha(p), "subido": marca}
                subidos += 1
                if i % 25 == 0:
                    _guardar_manifiesto(man)
                if progreso:
                    progreso(0.2 + 0.7 * i / max(1, len(pend)), f"Evidencias {i}/{len(pend)}")
            _guardar_manifiesto(man)
            # Manifiesto cifrado (permite saber qué hay en la nube sin descifrar todo)
            mp = Path(tmp) / "manifiesto.json"
            mp.write_text(json.dumps(man, ensure_ascii=False), "utf-8")
            enc_m = Path(tmp) / "manifiesto.json.enc"
            cifrar_archivo(mp, enc_m, c["frase"])
            s3.upload_file(str(enc_m), c["bucket"], f"{c['prefijo']}/manifiesto_evidencias.json.enc")
            # 3) Retención de copias de la base en la nube
            borrados = _aplicar_retencion(s3, c)
        db.set_meta("respaldo_externo_ultimo_ok", db.ahora_txt())
        db.set_meta("respaldo_externo_ultimo_dia", db.hoy().isoformat())
        detalle = f"Base + {subidos - 1} evidencia(s) nuevas · {nbytes / 1024 / 1024:,.1f} MB cifrados · {borrados} copia(s) antiguas depuradas"
        db.registrar_respaldo_externo("DIARIO" if ejecutado_por == "SISTEMA" else "MANUAL", f"{c['bucket']}/{c['prefijo']}",
                                      subidos, nbytes, "OK", detalle, ejecutado_por)
        if progreso:
            progreso(1.0, "Respaldo externo terminado")
        return {"ok": True, "mensaje": detalle, "archivos": subidos, "bytes": nbytes}
    except Exception as exc:  # red, credenciales, cubeta inexistente…
        log.exception("Fallo del respaldo externo")
        detalle = f"{type(exc).__name__}: {str(exc)[:300]}"
        try:
            db.set_meta("respaldo_externo_ultimo_error", db.ahora_txt())
            db.registrar_respaldo_externo("DIARIO" if ejecutado_por == "SISTEMA" else "MANUAL", f"{c['bucket']}/{c['prefijo']}",
                                          subidos, nbytes, "ERROR", detalle, ejecutado_por)
        except Exception:
            log.exception("No se pudo registrar el error del respaldo externo")
        return {"ok": False, "mensaje": "El respaldo externo falló: " + detalle}


def _aplicar_retencion(s3, c) -> int:
    """Borra las copias más viejas de lo configurado."""
    dias = R.a_int(db.get_param("respaldo_externo_retencion_dias", 90), 90) or 90
    limite = db.ahora() - timedelta(days=dias)
    borrados = 0
    pag = s3.get_paginator("list_objects_v2")
    for pagina in pag.paginate(Bucket=c["bucket"], Prefix=f"{c['prefijo']}/base_datos/"):
        for o in pagina.get("Contents", []) or []:
            fecha = o["LastModified"].replace(tzinfo=None) - timedelta(hours=5)
            if fecha < limite:
                s3.delete_object(Bucket=c["bucket"], Key=o["Key"])
                borrados += 1
    return borrados


def listar_copias_remotas(limite=60) -> list[dict]:
    """Copias de la base en el almacenamiento externo."""
    ok, _ = configurado()
    if not ok:
        return []
    c = config()
    try:
        r = _s3().list_objects_v2(Bucket=c["bucket"], Prefix=f"{c['prefijo']}/base_datos/")
        objs = sorted(r.get("Contents", []) or [], key=lambda o: o["LastModified"], reverse=True)[:limite]
        return [{"archivo": o["Key"].rsplit("/", 1)[-1], "tamano_mb": round(o["Size"] / 1024 / 1024, 2),
                 "fecha": (o["LastModified"].replace(tzinfo=None) - timedelta(hours=5)).strftime("%Y-%m-%d %H:%M")} for o in objs]
    except Exception as exc:
        log.warning("No se pudo listar la nube: %s", exc)
        return []


def descargar_copia(nombre: str) -> bytes | None:
    """Descarga (cifrada) una copia de la base; se descifra en el navegador del usuario con la frase."""
    c = config()
    try:
        r = _s3().get_object(Bucket=c["bucket"], Key=f"{c['prefijo']}/base_datos/{Path(nombre).name}")
        return r["Body"].read()
    except Exception as exc:
        log.warning("No se pudo descargar %s: %s", nombre, exc)
        return None


# ============================================================
# Programador diario en segundo plano
# ============================================================
def respaldo_pendiente() -> bool:
    """¿Ya es hora de la copia diaria y no se ha hecho?"""
    ok, _ = configurado()
    if not ok:
        return False
    hora = R.a_int(db.get_param("respaldo_externo_hora", 2), 2)
    ahora = db.ahora()
    if db.get_meta("respaldo_externo_ultimo_dia") == ahora.date().isoformat():
        return False
    ultimo_error = db.get_meta("respaldo_externo_ultimo_error")
    if ultimo_error and ultimo_error > (ahora - timedelta(minutes=55)).strftime("%Y-%m-%d %H:%M:%S"):
        return False  # tras un error se reintenta como máximo una vez por hora
    return ahora.hour >= (hora or 0)


def _bucle():
    """Proceso que revisa cada rato si toca hacer la copia."""
    time.sleep(90)  # deja arrancar la aplicación primero
    while True:
        try:
            if respaldo_pendiente():
                ejecutar_respaldo("SISTEMA")
        except Exception:
            log.exception("Error en el programador de respaldos")
        time.sleep(30 * 60)


def iniciar_programador() -> bool:
    """Inicia (una sola vez por proceso) el hilo que hace el respaldo externo diario."""
    if _HILO["iniciado"]:
        return True
    ok, _ = configurado()
    _HILO["iniciado"] = True
    hilo = threading.Thread(target=_bucle, name="moon-respaldo-externo", daemon=True)
    hilo.start()
    return ok
