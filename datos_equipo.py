# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Datos de equipos, metas en grupo y comentarios (datos_equipo.py)

Para qué sirve:
  * Subequipos: grupos con nombre que arma cada líder con personas de su equipo. Sus miembros ven las tareas del subequipo.
  * Asignar en grupo: el mismo objetivo, indicador o tarea para varias personas a la vez. Cada persona tiene su copia (con su
    propio avance) y todas comparten la misma marca en la columna 'grupo', así el líder las puede medir o borrar juntas.
  * Comentarios y sugerencias sobre una persona, un objetivo, un indicador o una tarea.
  * Series de indicadores para los gráficos.
Quién puede ver y tocar qué: database.cedulas_visibles() y database.puede_gestionar_empleado().
"""
from __future__ import annotations

import secrets

import pandas as pd

import database as db
import rules_engine as R

TABLA_GRUPO = {"OBJETIVO": "okr_objetivos", "KPI": "kpi_definiciones", "TAREA": "okr_tareas"}
SOBRE = {"PERSONA": "En general", "OBJETIVO": "Un objetivo", "KPI": "Un indicador", "TAREA": "Una tarea"}


# ============================================================
# Subequipos
# ============================================================
def _con_miembros(filas: list[dict]) -> list[dict]:
    """Agrega a cada subequipo la lista de cédulas de sus miembros (sin personas borradas o inactivas)."""
    for f in filas:
        f["miembros"] = [r["cedula"] for r in db.consulta("SELECT m.cedula FROM subequipo_miembros m JOIN usuarios u ON u.cedula=m.cedula "
                                                          "WHERE m.subequipo_id=? AND u.activo=1 AND u.eliminado=0 ORDER BY u.nombre", (f["id"],))]
    return filas


def subequipos_de(usuario) -> list[dict]:
    """Subequipos que la persona administra: los que creó; Gerencia, todos."""
    if usuario.get("es_maestro"):
        return _con_miembros(db.consulta("SELECT * FROM subequipos WHERE activo=1 ORDER BY nombre"))
    return _con_miembros(db.consulta("SELECT * FROM subequipos WHERE activo=1 AND lider_cedula=? ORDER BY nombre", (usuario["cedula"],)))


def mis_subequipos(cedula: str) -> list[dict]:
    """Subequipos donde la persona es miembro."""
    return _con_miembros(db.consulta("SELECT s.* FROM subequipos s JOIN subequipo_miembros m ON m.subequipo_id=s.id WHERE s.activo=1 AND m.cedula=? "
                                     "ORDER BY s.nombre", (cedula,)))


def guardar_subequipo(usuario, sid: int | None, nombre: str, descripcion: str, miembros: list[str]) -> tuple[bool, str]:
    """Crea o cambia un subequipo. Solo admite personas del equipo de quien lo arma (o a sí mismo)."""
    if not (usuario.get("director") or usuario.get("es_maestro")):
        return False, "Solo un líder o Gerencia puede armar subequipos."
    if len(R.texto(nombre)) < 2 or not miembros:
        return False, "Escriba el nombre y elija al menos una persona."
    ajenos = [c for c in miembros if c != usuario["cedula"] and not db.puede_gestionar_empleado(usuario, c)]
    if ajenos:
        return False, "Hay personas que no son de su equipo."
    if sid and sid not in {s["id"] for s in subequipos_de(usuario)}:
        return False, "Ese subequipo es de otro líder."
    if sid:
        ok, msg, err = db.guardar_gestion("subequipos", [], {sid: {"nombre": nombre, "descripcion": descripcion}}, [], usuario, "Cambio del subequipo", "EQUIPO")
    else:
        ok, msg, err = db.guardar_gestion("subequipos", [{"nombre": nombre, "descripcion": descripcion, "area": usuario.get("area"), "lider_cedula": usuario["cedula"]}],
                                          {}, [], usuario, "Subequipo nuevo", "EQUIPO")
    if not ok:
        return False, " ".join([msg, *err])
    sid = sid or db.consulta("SELECT MAX(id) n FROM subequipos WHERE lider_cedula=?", (usuario["cedula"],))[0]["n"]
    with db.conexion(True) as con:
        con.execute("DELETE FROM subequipo_miembros WHERE subequipo_id=?", (sid,))
        con.executemany("INSERT INTO subequipo_miembros (subequipo_id, cedula) VALUES (?,?)", [(sid, c) for c in dict.fromkeys(miembros)])
    return True, f"Subequipo «{R.texto(nombre)}» guardado con {len(set(miembros))} persona(s)."


def tareas_de_subequipo(usuario, sid: int) -> pd.DataFrame:
    """Tareas asignadas al subequipo, de todos sus miembros. Solo las ven los miembros, quien lo creó y Gerencia."""
    permitido = {s["id"] for s in mis_subequipos(usuario["cedula"]) + subequipos_de(usuario)}
    if sid not in permitido:
        return pd.DataFrame()
    return db.df_sql("SELECT t.id, t.titulo, t.descripcion, t.fecha_limite, t.estado, t.validacion_director, t.empleado_cedula, u.nombre FROM okr_tareas t "
                     "JOIN usuarios u ON u.cedula=t.empleado_cedula WHERE t.activo=1 AND t.subequipo_id=? AND u.eliminado=0 "
                     "ORDER BY COALESCE(t.fecha_limite,'9999'), t.titulo, u.nombre", (sid,))


# ============================================================
# Asignar en grupo
# ============================================================
def asignar_en_grupo(usuario, tipo: str, datos: dict, cedulas: list[str], subequipo_id=None, resultados: list[dict] | None = None) -> tuple[bool, str]:
    """
    Crea el mismo OBJETIVO, KPI o TAREA para varias personas. datos: campos de la tabla (titulo o nombre, meta, fecha_limite…).
    resultados: resultados clave que se copian a cada objetivo.
    """
    tabla = TABLA_GRUPO[tipo]
    cedulas = list(dict.fromkeys(cedulas))
    if not cedulas:
        return False, "Elija al menos una persona."
    if any(c != usuario["cedula"] and not db.puede_gestionar_empleado(usuario, c) for c in cedulas):
        return False, "Hay personas que no son de su equipo."
    areas = {r["cedula"]: r["area"] for r in db.consulta("SELECT cedula, area FROM usuarios")}
    grupo = f"G-{db.ahora():%y%m%d}-{secrets.token_hex(3)}"
    filas = [{**datos, "empleado_cedula": c, "area": areas.get(c), "grupo": grupo, "subequipo_id": subequipo_id} for c in cedulas]
    ok, msg, err = db.guardar_gestion(tabla, filas, {}, [], usuario, "Asignado en grupo", "OKR")
    if not ok:
        return False, " ".join([msg, *err])
    if tipo == "OBJETIVO" and resultados:
        ids = [r["id"] for r in db.consulta("SELECT id FROM okr_objetivos WHERE grupo=?", (grupo,))]
        ok, msg, err = db.guardar_gestion("okr_resultados", [{**k, "objetivo_id": i} for i in ids for k in resultados], {}, [], usuario, "Resultados del objetivo en grupo", "OKR")
        if not ok:
            return False, "Los objetivos se crearon, pero faltan sus resultados clave: " + " ".join([msg, *err])
    return True, f"{ {'OBJETIVO': 'Objetivo', 'KPI': 'Indicador', 'TAREA': 'Tarea'}[tipo]} para {len(cedulas)} persona(s)."


def medir_grupo(usuario, grupo: str, mes: str, valor, nota=None) -> tuple[bool, str]:
    """Registra el mismo resultado del mes para todas las personas que comparten un indicador de grupo."""
    kpis = [k for k in db.consulta("SELECT id, empleado_cedula FROM kpi_definiciones WHERE activo=1 AND grupo=?", (grupo,))
            if db.puede_gestionar_empleado(usuario, k["empleado_cedula"])]
    if not kpis or R.a_float(valor) is None:
        return False, "Escriba el resultado."
    ya = {r["kpi_id"]: r["id"] for r in db.consulta("SELECT id, kpi_id FROM kpi_mediciones WHERE activo=1 AND periodo=?", (mes,))}
    nuevas = [{"kpi_id": k["id"], "periodo": mes, "valor": valor, "nota": nota} for k in kpis if k["id"] not in ya]
    editadas = {ya[k["id"]]: {"valor": valor, "nota": nota} for k in kpis if k["id"] in ya}
    ok, msg, err = db.guardar_gestion("kpi_mediciones", nuevas, editadas, [], usuario, "Resultado del grupo", "OKR")
    return (True, f"Resultado guardado para {len(kpis)} persona(s).") if ok else (False, " ".join([msg, *err]))


# ============================================================
# Comentarios y sugerencias
# ============================================================
def puede_comentar(usuario, cedula: str) -> bool:
    """La propia persona, su líder y Gerencia."""
    return cedula == usuario.get("cedula") or db.puede_gestionar_empleado(usuario, cedula)


def comentar(usuario, cedula: str, sobre: str, sobre_id, tipo: str, texto: str) -> tuple[bool, str]:
    """Guarda un comentario o una sugerencia. Lo ven la persona, su líder y Gerencia."""
    if not puede_comentar(usuario, cedula):
        return False, "Solo puede comentar sobre usted o su equipo."
    if len(R.texto(texto)) < 2:
        return False, "Escriba el comentario."
    ok, msg, err = db.guardar_gestion("okr_comentarios", [{"empleado_cedula": cedula, "sobre": sobre, "sobre_id": sobre_id, "tipo": tipo, "texto": R.texto(texto)[:2000],
                                                           "autor_cedula": usuario["cedula"], "autor_nombre": usuario.get("nombre"), "fecha": db.ahora_txt()}],
                                      {}, [], usuario, "Comentario", "OKR")
    return (True, "Comentario guardado.") if ok else (False, " ".join([msg, *err]))


def comentarios(usuario, cedulas: list[str]) -> list[dict]:
    """Comentarios sobre estas personas, del más nuevo al más viejo, con el nombre de aquello sobre lo que tratan."""
    ced = [c for c in cedulas if puede_comentar(usuario, c)]
    if not ced:
        return []
    return db.consulta(f"""SELECT c.*, u.nombre persona, CASE c.sobre WHEN 'OBJETIVO' THEN (SELECT titulo FROM okr_objetivos WHERE id=c.sobre_id)
        WHEN 'KPI' THEN (SELECT nombre FROM kpi_definiciones WHERE id=c.sobre_id) WHEN 'TAREA' THEN (SELECT titulo FROM okr_tareas WHERE id=c.sobre_id) END tema
        FROM okr_comentarios c LEFT JOIN usuarios u ON u.cedula=c.empleado_cedula
        WHERE c.activo=1 AND c.empleado_cedula IN ({','.join('?' * len(ced))}) ORDER BY c.id DESC LIMIT 200""", tuple(ced))


# ============================================================
# Indicadores para gráficos
# ============================================================
def resultados_kpi(datos: dict, periodo: str, nombres: dict) -> pd.DataFrame:
    """Una fila por indicador: meta, resultado del periodo, cumplimiento y, si no se midió, el último resultado conocido."""
    umbral = (R.a_float(db.get_param("kpi_umbral_amarillo_pct"), 90.0) or 90.0) / 100
    med, filas = db._lista(datos["mediciones"]), []
    for k in db._lista(datos["kpi"]):
        valor, meses = db.resultado_kpi(k, med, periodo)
        previas = sorted((m for m in med if m["kpi_id"] == k["id"] and R.a_float(m["valor"]) is not None), key=lambda m: m["periodo"])
        r = R.cumplimiento_kpi(valor, k["meta"], k["sentido"])
        estado = "Falta la meta" if R.a_float(k["meta"]) is None else "Sin medir en el periodo" if valor is None else R.semaforo(r, umbral)
        filas.append({"KPI_ID": k["id"], "PERSONA": nombres.get(k["empleado_cedula"], k["empleado_cedula"]), "INDICADOR": k["nombre"], "UNIDAD": k["unidad"],
                      "META": R.a_float(k["meta"]), "MEJOR SI ES": "Menor" if R.texto(k["sentido"]).upper() == "MENOR" else "Mayor", "RESULTADO": None if valor is None else round(valor, 2),
                      "CUMPLIMIENTO %": None if r is None else round(r * 100, 1), "ESTADO": estado, "MEDIDO EN": ", ".join(R.nombre_periodo(m) for m in meses) or None,
                      "ÚLTIMO RESULTADO": f"{previas[-1]['valor']:g} ({R.nombre_periodo(previas[-1]['periodo'])})" if previas else None})
    return pd.DataFrame(filas, columns=["KPI_ID", "PERSONA", "INDICADOR", "UNIDAD", "META", "MEJOR SI ES", "RESULTADO", "CUMPLIMIENTO %", "ESTADO", "MEDIDO EN", "ÚLTIMO RESULTADO"])


def serie_kpi(datos: dict, ids: list[int], nombres: dict) -> pd.DataFrame:
    """Resultado mes a mes de los indicadores elegidos, para el gráfico de evolución."""
    kpis = {k["id"]: k for k in db._lista(datos["kpi"]) if k["id"] in ids}
    filas = [{"PERIODO": m["periodo"], "SERIE": f"{kpis[m['kpi_id']]['nombre']} · {nombres.get(kpis[m['kpi_id']]['empleado_cedula'], '')}".strip(" ·"),
              "RESULTADO": R.a_float(m["valor"]), "META": R.a_float(kpis[m["kpi_id"]]["meta"]),
              "CUMPLIMIENTO %": (lambda r: None if r is None else round(r * 100, 1))(R.cumplimiento_kpi(m["valor"], kpis[m["kpi_id"]]["meta"], kpis[m["kpi_id"]]["sentido"]))}
             for m in db._lista(datos["mediciones"]) if m["kpi_id"] in kpis and R.a_float(m["valor"]) is not None]
    return pd.DataFrame(filas, columns=["PERIODO", "SERIE", "RESULTADO", "META", "CUMPLIMIENTO %"]).sort_values(["PERIODO", "SERIE"]).reset_index(drop=True)
