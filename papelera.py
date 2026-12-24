# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Papelera general (papelera.py)

Para qué sirve: todo lo que se borra en el sistema pasa por aquí. El recorrido de un dato borrado es:

    1. borrar()               → el registro se OCULTA y queda anotado en la tabla 'papelera' con fecha de vencimiento.
    2. recuperar()            → vuelve a aparecer donde estaba.
    3. purgar_vencidos()      → al cumplir los días (parámetro papelera_dias) se elimina del todo, con sus fotos y PDF.
       eliminar_definitivo()  → lo mismo, pero ya mismo. Solo Gerencia.

Qué se puede borrar, quién puede y qué se va con cada cosa está en esquema_v6.PAPELERA (no hay que tocar este archivo).
De lo eliminado del todo queda una constancia mínima: qué era, quién lo borró, cuándo y la huella SHA-256 de sus archivos.
"""
from __future__ import annotations

import json
import sqlite3

import pandas as pd

import database as db
import esquema_v6 as V6
import rules_engine as R
import rules_v5 as RV

CONSOLIDADOS = ("consolidados_diarios", "consolidados_mensuales", "consolidados_anuales")
SIN_PERMISO = "No tiene permiso para borrar aquí. Pídalo a su director o a Gerencia."


# ============================================================
# Permiso para borrar
# ============================================================
def puede_borrar(usuario, tabla: str) -> bool:
    """¿La persona puede borrar registros de esta tabla? (el permiso se da por módulo)."""
    d = V6.PAPELERA.get(tabla)
    return bool(d and d["permiso"]) and db.puede_borrar(usuario, d["permiso"])


def dar_permiso_borrar(otorgante, cedula: str, modulo: str, permitido: bool) -> tuple[bool, str]:
    """Gerencia da el permiso en cualquier módulo; un director, solo en los que dirige y a personas de su equipo."""
    if modulo not in R.MODULOS_PERMISO:
        return False, "Módulo no válido."
    if cedula == otorgante.get("cedula"):
        return False, "Nadie puede darse permisos a sí mismo."
    if not otorgante.get("es_maestro") and (db.nivel(otorgante, modulo) < R.DIRECTOR or not db.puede_gestionar_empleado(otorgante, cedula)):
        return False, "Solo el director del módulo o Gerencia puede dar este permiso."
    with db.conexion(True) as con:
        con.execute("INSERT INTO permisos_borrado (cedula, modulo, permitido, otorgado_por_cedula, otorgado_por_nombre, fecha) VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT(cedula, modulo) DO UPDATE SET permitido=excluded.permitido, otorgado_por_cedula=excluded.otorgado_por_cedula, "
                    "otorgado_por_nombre=excluded.otorgado_por_nombre, fecha=excluded.fecha",
                    (cedula, modulo, 1 if permitido else 0, otorgante.get("cedula"), otorgante.get("nombre"), db.ahora_txt()))
        db.registrar_auditoria(con, otorgante, "PERMISOS", "permisos_borrado", cedula, "PERMISO", modulo, None,
                               "puede borrar" if permitido else "no puede borrar", "Permiso para borrar")
    return True, "Permiso para borrar actualizado."


# ============================================================
# Enviar a la papelera
# ============================================================
def _impedimento(usuario, tabla: str, fila: dict) -> str | None:
    """Reglas propias de cada tabla. Devuelve el motivo por el que NO se puede borrar, o None."""
    maestro = bool(usuario.get("es_maestro") or usuario.get("rol") == "SISTEMA")
    if tabla == "solicitudes":
        if fila["estado"] not in RV.CERRADOS:
            return f"{fila['radicado']} sigue abierta: ciérrela o recházela antes de borrarla."
        if not db.puede_borrar(usuario, ("compras", "compras_aprobar") if fila["familia"] == "COMPRA" else ("pqrs",)):
            return SIN_PERMISO
        if fila["familia"] == "PQRS" and not maestro and R.texto(fila["area_destino"]) != R.texto(usuario.get("area")):
            return f"{fila['radicado']} es de otra área."
    elif tabla == "buzon_casos":
        if usuario.get("cedula") in json.loads(fila["excluidos"] or "[]"):
            return "Ese caso no existe."                      # quien fue denunciado no puede borrar ni saber del caso
        if fila["estado"] not in RV.CERRADOS:
            return f"El caso #{fila['id']} sigue abierto: ciérrelo antes de borrarlo."
    elif tabla == "usuarios":
        if fila["cedula"] == usuario.get("cedula"):
            return "No puede borrarse a sí mismo."
        if fila["rol"] == "GERENCIA":
            otros = db.consulta("SELECT COUNT(*) n FROM usuarios WHERE rol='GERENCIA' AND activo=1 AND eliminado=0 AND cedula<>?", (fila["cedula"],))
            if not maestro or not otros[0]["n"]:
                return "Debe quedar al menos otra persona de Gerencia activa."
        contacto = not fila["con_acceso"] and db.puede_borrar(usuario, "licencias")
        if not maestro and not contacto and not db.puede_gestionar_empleado(usuario, fila["cedula"]):
            return f"{fila['nombre']} no es de su equipo."
    elif tabla.startswith("okr_") or tabla.startswith("kpi_"):
        ced = fila.get("empleado_cedula")
        if tabla == "okr_resultados":
            ced = (db.consulta("SELECT empleado_cedula c FROM okr_objetivos WHERE id=?", (fila["objetivo_id"],)) or [{"c": None}])[0]["c"]
        elif tabla == "kpi_mediciones":
            ced = (db.consulta("SELECT empleado_cedula c FROM kpi_definiciones WHERE id=?", (fila["kpi_id"],)) or [{"c": None}])[0]["c"]
        propio = tabla == "okr_comentarios" and fila.get("autor_cedula") == usuario.get("cedula")
        if not maestro and not propio and not db.puede_gestionar_empleado(usuario, ced):
            return "Solo puede borrar información de su equipo."
    elif tabla == "subequipos" and not maestro and fila["lider_cedula"] != usuario.get("cedula"):
        return "Ese subequipo lo creó otra persona."
    return None


def borrar(tabla: str, ids: list[int], usuario, motivo: str, modulo: str | None = None) -> tuple[int, list[str]]:
    """Envía registros a la papelera. Devuelve (cuántos, mensajes de lo que no se pudo)."""
    d = V6.PAPELERA.get(tabla)
    if not d or not d["marca"]:
        return 0, ["Eso no se puede borrar."]
    propio = tabla == "okr_comentarios"                       # cada quien puede borrar sus propios comentarios
    if not puede_borrar(usuario, tabla) and not propio:
        return 0, [SIN_PERMISO]
    if len(R.texto(motivo)) < 5:
        return 0, ["Escriba el motivo (mínimo 5 letras)."]
    modulo = modulo or (d["permiso"][0].upper() if d["permiso"] else "SISTEMA")
    n, errores = 0, []
    for rid in dict.fromkeys(int(i) for i in ids):
        fila = db._fila_unica(f"SELECT * FROM {tabla} WHERE id=?", (rid,))
        oculto = not fila or (fila["eliminado"] == 1 if d["marca"] == "eliminado" else fila["activo"] == 0)
        if oculto and not (tabla == "usuarios" and fila and not fila["eliminado"]):
            continue
        err = _impedimento(usuario, tabla, fila)
        if err:
            errores.append(err)
            continue
        if tabla in db.CAMPOS:                                # registros de vuelo y combustible: respeta los cierres y su cascada
            ok, msg = db.eliminar_registro(tabla, rid, usuario, motivo, modulo)
            n += 1 if ok else 0
            if not ok:
                errores.append(msg)
            continue
        with db.conexion(True) as con:
            con.execute(f"UPDATE {tabla} SET {'eliminado=1' if d['marca'] == 'eliminado' else 'activo=0'} WHERE id=?", (rid,))
            if tabla == "usuarios":
                con.execute("UPDATE usuarios SET activo=0 WHERE id=?", (rid,))
            if tabla == "cxp_abonos":
                _mover_saldo(con, fila, +1)
            db._a_papelera(con, tabla, rid, usuario, motivo)
            if tabla != "buzon_casos":                        # del buzón no se deja rastro de quién gestiona qué caso en el historial
                db.registrar_auditoria(con, usuario, modulo, tabla, rid, "ELIMINAR", None, None, None, motivo)
        n += 1
    return n, list(dict.fromkeys(errores))[:8]


def _mover_saldo(con, abono: dict, signo: int) -> None:
    """Al borrar un abono la cuenta vuelve a deber ese valor (+1); al recuperarlo, se descuenta otra vez (-1)."""
    doc = db._fila(con, "SELECT saldo, estado, fecha_carga FROM cxp_documentos WHERE id=?", (abono["documento_id"],))
    if not doc or R.texto(doc["fecha_carga"]) > R.texto(abono.get("fecha_creacion")):
        return                                                # Siigo ya trajo un saldo más nuevo: no se toca
    saldo = max(0.0, (R.a_float(doc["saldo"], 0.0) or 0.0) + signo * (R.a_float(abono["valor"], 0.0) or 0.0))
    estado = "PAGADA" if saldo <= 0.005 else ("PENDIENTE" if doc["estado"] == "PAGADA" else doc["estado"])
    con.execute("UPDATE cxp_documentos SET saldo=?, estado=? WHERE id=?", (saldo, estado, abono["documento_id"]))


# ------------------------------------------------------------
# Borrar por rango de fechas
# ------------------------------------------------------------
_CONDICION_RANGO = {"cxp_documentos": "estado='PAGADA'", "solicitudes": f"estado IN ({','.join(repr(e) for e in RV.CERRADOS)})",
                    "buzon_casos": f"estado IN ({','.join(repr(e) for e in RV.CERRADOS)})"}


def grupos_para(usuario) -> list[str]:
    """Grupos de información que esta persona puede borrar por fechas."""
    return [g for g, t in V6.GRUPOS_RANGO.items() if puede_borrar(usuario, t)]


def ids_en_rango(usuario, grupo: str, desde, hasta) -> list[int]:
    """Registros del grupo entre dos fechas que la persona sí puede borrar."""
    tabla = V6.GRUPOS_RANGO[grupo]
    d = V6.PAPELERA[tabla]
    vivo = "eliminado=0" if d["marca"] == "eliminado" else "activo=1"
    cond = _CONDICION_RANGO.get(tabla)
    filas = db.consulta(f"SELECT * FROM {tabla} WHERE {vivo} AND {d['fecha']} BETWEEN ? AND ?" + (f" AND {cond}" if cond else "") + " ORDER BY id",
                        (str(desde), str(hasta)))
    return [f["id"] for f in filas if _impedimento(usuario, tabla, f) is None]


# ============================================================
# Ver y recuperar
# ============================================================
def _visible(usuario, r: dict) -> bool:
    """¿Esta persona puede ver este renglón de la papelera?"""
    if usuario.get("es_maestro") and r["tabla"] != "buzon_casos":
        return True
    if r["tabla"] == "buzon_casos":
        c = db.consulta("SELECT excluidos FROM buzon_casos WHERE id=?", (r["registro_id"],))
        return db.puede(usuario, "buzon") and bool(c) and usuario.get("cedula") not in json.loads(c[0]["excluidos"] or "[]")
    if r["borrado_por_cedula"] == usuario.get("cedula"):
        return True
    if not puede_borrar(usuario, r["tabla"]):
        return False
    if r["tabla"].startswith(("okr_", "kpi_")) or r["tabla"] in ("usuarios", "subequipos"):
        return False                                          # lo de otros equipos solo lo ve Gerencia
    if r["tabla"] == "solicitudes":
        s = db.consulta("SELECT familia, area_destino FROM solicitudes WHERE id=?", (r["registro_id"],))
        return bool(s) and (s[0]["familia"] == "COMPRA" or R.texto(s[0]["area_destino"]) == R.texto(usuario.get("area")))
    return True


def listar(usuario) -> pd.DataFrame:
    """Lo que está en la papelera y esta persona puede ver, lo más reciente primero."""
    filas = [r for r in db.consulta("SELECT * FROM papelera WHERE estado='EN PAPELERA' ORDER BY id DESC LIMIT 5000") if _visible(usuario, r)]
    for r in filas:
        r["dias"] = max(0, (R.parse_fecha(r["vence"][:10]) - db.hoy()).days)
    return pd.DataFrame(filas, columns=["id", "tabla", "registro_id", "etiqueta", "detalle", "fecha_dato", "borrado_por_nombre", "motivo",
                                        "fecha_borrado", "vence", "dias"])


def recuperar(ids: list[int], usuario) -> tuple[int, list[str]]:
    """Devuelve registros a su lugar. Devuelve (recuperados, errores)."""
    n, errores = 0, []
    for pid in ids:
        r = db._fila_unica("SELECT * FROM papelera WHERE id=? AND estado='EN PAPELERA'", (int(pid),))
        if not r or not _visible(usuario, r):
            errores.append("Ese registro ya no está en la papelera.")
            continue
        d, rid = V6.PAPELERA[r["tabla"]], r["registro_id"]
        try:
            with db.conexion(True) as con:
                fila = db._fila(con, f"SELECT * FROM {r['tabla']} WHERE id=?", (rid,))
                if not fila:
                    raise ValueError(f"{r['etiqueta']} {r['detalle'] or ''}: ya no existe.")
                if d["marca"] == "eliminado":
                    extra = ", activo=1" if r["tabla"] == "usuarios" else ", motivo_eliminacion=NULL" if "motivo_eliminacion" in fila else ""
                    con.execute(f"UPDATE {r['tabla']} SET eliminado=0{extra} WHERE id=?", (rid,))
                else:
                    con.execute(f"UPDATE {r['tabla']} SET activo=1 WHERE id=?", (rid,))
                if fila.get("documento_id"):
                    con.execute("UPDATE documentos SET eliminado=0 WHERE id=?", (fila["documento_id"],))
                if r["tabla"] == "libros_vuelo":
                    con.execute("UPDATE tramos_vuelo SET eliminado=0, motivo_eliminacion=NULL WHERE libro_id=? AND motivo_eliminacion LIKE 'En cascada:%'", (rid,))
                    con.execute("UPDATE mantenimiento_oma SET eliminado=0, motivo_eliminacion=NULL WHERE libro_id=? AND motivo_eliminacion LIKE 'En cascada:%'", (rid,))
                if r["tabla"] in ("libros_vuelo", "tramos_vuelo"):
                    filtro = "tramo_id IN (SELECT id FROM tramos_vuelo WHERE libro_id=?)" if r["tabla"] == "libros_vuelo" else "tramo_id=?"
                    con.execute(f"UPDATE operaciones_plano SET eliminado=0, motivo_eliminacion=NULL WHERE {filtro} AND motivo_eliminacion LIKE 'En cascada:%'", (rid,))
                if r["tabla"] == "cxp_abonos":
                    _mover_saldo(con, fila, -1)
                con.execute("UPDATE papelera SET estado='RECUPERADO', fecha_estado=?, estado_por=? WHERE id=?",
                            (db.ahora_txt(), usuario.get("nombre"), r["id"]))
                if r["tabla"] != "buzon_casos":
                    db.registrar_auditoria(con, usuario, "PAPELERA", r["tabla"], rid, "RESTAURAR", None, None, None, "Recuperado de la papelera")
            n += 1
        except sqlite3.IntegrityError:
            errores.append(f"{r['etiqueta']} {r['detalle'] or ''}: ya existe otro registro activo con esos mismos datos.")
        except ValueError as exc:
            errores.append(str(exc))
    return n, errores


# ============================================================
# Eliminar del todo
# ============================================================
def _se_conserva(con, tabla: str, fila: dict) -> bool:
    """La fila se queda oculta (no ocupa casi nada) cuando otra información viva la necesita."""
    for t, col in V6.PAPELERA[tabla].get("usado_por", []):
        if con.execute(f"SELECT 1 FROM {t} WHERE {col}=? LIMIT 1", (fila["id"],)).fetchone():
            return True
    if tabla == "operaciones_plano" and fila.get("tramo_id"):  # si se quitara, al actualizar el plano el vuelo volvería a aparecer
        return bool(con.execute("SELECT 1 FROM tramos_vuelo WHERE id=? AND eliminado=0", (fila["tramo_id"],)).fetchone())
    return False


def _quitar_fila(con, tabla: str, fila: dict, archivos: list, huellas: list) -> None:
    """Elimina la fila, lo que depende de ella y anota los archivos que quedan sin uso."""
    d = V6.PAPELERA.get(tabla, {})
    for hija, col in d.get("hijos", []):
        if hija in V6.PAPELERA:
            for h in db._filas(con, f"SELECT * FROM {hija} WHERE {col}=?", (fila["id"],)):
                _quitar_fila(con, hija, h, archivos, huellas)
                con.execute("UPDATE papelera SET estado='ELIMINADO', fecha_estado=? WHERE tabla=? AND registro_id=? AND estado='EN PAPELERA'",
                            (db.ahora_txt(), hija, h["id"]))
        else:
            con.execute(f"DELETE FROM {hija} WHERE {col}=?", (fila["id"],))
    if tabla == "fichas_vuelo":
        con.execute("UPDATE operaciones_plano SET ficha_id=NULL WHERE ficha_id=?", (fila["id"],))
    if tabla == "usuarios":
        for t, col in (("licencias_personal", "cedula"), ("permisos_usuario", "usuario_cedula"), ("permisos_borrado", "cedula"), ("subequipo_miembros", "cedula")):
            con.execute(f"DELETE FROM {t} WHERE {col}=?", (fila["cedula"],))
    con.execute(f"DELETE FROM {tabla} WHERE id=?", (fila["id"],))
    if d.get("archivo") and fila.get(d["archivo"]):
        archivos.append(fila[d["archivo"]])
    did = fila.get("documento_id")
    if did and not any(con.execute(f"SELECT 1 FROM {t} WHERE documento_id=? LIMIT 1", (did,)).fetchone()
                       for t in ("combustible_tiquetes", "libros_vuelo", "fichas_vuelo", "mantenimiento_oma")):
        doc = db._fila(con, "SELECT ruta_archivo, sha256 FROM documentos WHERE id=?", (did,))
        if doc:
            con.execute("DELETE FROM documentos WHERE id=?", (did,))
            archivos.append(doc["ruta_archivo"])
            huellas.append(doc["sha256"])


def _purgar(filas: list[dict], usuario, motivo: str) -> int:
    """Elimina del todo lo que indican estas filas de la papelera, con sus fotos y PDF. Devuelve cuántas."""
    import vision_ocr as V
    n, archivos_borrados = 0, 0
    for r in filas:
        d, archivos, huellas = V6.PAPELERA[r["tabla"]], [], []
        with db.conexion(True) as con:
            fila = db._fila(con, f"SELECT * FROM {r['tabla']} WHERE id=?", (r["registro_id"],))
            vivo = fila and (fila["eliminado"] == 0 if d["marca"] == "eliminado" else fila["activo"] == 1)
            if vivo:                                          # se volvió a crear (por ejemplo, un cierre repetido): no se toca
                con.execute("UPDATE papelera SET estado='RECUPERADO', fecha_estado=? WHERE id=?", (db.ahora_txt(), r["id"]))
                continue
            if fila and d.get("vaciar"):
                con.execute(f"UPDATE {r['tabla']} SET {','.join(c + '=NULL' for c in d['vaciar'])} WHERE id=?", (fila["id"],))
            elif fila and not _se_conserva(con, r["tabla"], fila):
                _quitar_fila(con, r["tabla"], fila, archivos, huellas)
            con.execute("UPDATE papelera SET estado='ELIMINADO', fecha_estado=?, estado_por=?, huellas=?, detalle=CASE WHEN tabla IN "
                        "('usuarios','buzon_casos') THEN NULL ELSE detalle END WHERE id=?",
                        (db.ahora_txt(), usuario.get("nombre"), json.dumps(huellas) if huellas else None, r["id"]))
        for ruta in archivos:
            V.eliminar_evidencia(ruta)
        n, archivos_borrados = n + 1, archivos_borrados + len(archivos)
    if n:
        with db.conexion(True) as con:                        # la constancia queda aunque el historial de cambios esté apagado
            db.registrar_auditoria(con, usuario, "PAPELERA", "papelera", None, "ELIMINAR", None, None,
                                   {"registros": n, "archivos": archivos_borrados}, motivo, forzar=True)
        db.liberar_espacio()
    return n


def eliminar_definitivo(ids: list[int], usuario) -> tuple[int, str]:
    """Elimina ya mismo lo elegido. Solo Gerencia. Los casos del buzón esperan su tiempo mínimo."""
    if not usuario.get("es_maestro"):
        return 0, "Solo Gerencia puede eliminar del todo."
    marcas = ",".join("?" * len(ids))
    filas = db.consulta(f"SELECT * FROM papelera WHERE estado='EN PAPELERA' AND id IN ({marcas})", tuple(int(i) for i in ids)) if ids else []
    ahora = db.ahora_txt()
    libres = [r for r in filas if r["tabla"] != "buzon_casos" or (r["vence"] <= ahora and _visible(usuario, r))]
    n = _purgar(libres, usuario, "Eliminado del todo por Gerencia")
    extra = " Los casos del buzón se conservan hasta cumplir su tiempo mínimo." if len(libres) < len(filas) else ""
    return n, f"{n} registro(s) eliminados del todo.{extra}"


def vaciar(usuario) -> tuple[int, str]:
    """Vacía toda la papelera. Solo Gerencia."""
    return eliminar_definitivo([r["id"] for r in db.consulta("SELECT id FROM papelera WHERE estado='EN PAPELERA'")], usuario)


def purgar_vencidos() -> int:
    """Se ejecuta sola una vez al día: elimina del todo lo que ya cumplió su plazo."""
    return _purgar(db.consulta("SELECT * FROM papelera WHERE estado='EN PAPELERA' AND vence<=?", (db.ahora_txt(),)), db.SISTEMA,
                   "Plazo de papelera cumplido")


def cambiar_plazo(dias, usuario) -> tuple[bool, str]:
    """Cambia los días de papelera. Vale para lo que se borre de aquí en adelante."""
    d = R.a_int(dias)
    if not usuario.get("es_maestro") or d is None or not 0 <= d <= 3650:
        return False, "Solo Gerencia cambia el plazo, entre 0 y 3.650 días."
    return db.set_param("papelera_dias", d, usuario, "Cambio del plazo de la papelera")
