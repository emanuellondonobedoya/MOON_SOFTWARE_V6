# -*- coding: utf-8 -*-
"""Pruebas de la capa de datos: bitácora inmutable, permisos, usuario maestro, ediciones, tablas de gestión y OKR."""
import sqlite3
from datetime import timedelta

import pytest

import rules_engine as R


def test_init_idempotente_y_cadena(base):
    base.init_db()
    r = base.verificar_cadena_auditoria()
    assert r["ok"], r["mensaje"]


def test_bitacora_inmutable(base, gerencia):
    # En la versión 5 el historial viene APAGADO: para probar la inmutabilidad se enciende primero (como lo haría Gerencia).
    ok, _ = base.cambiar_estado_bitacora(True, gerencia)
    assert ok
    base.auditar(gerencia, "PRUEBA", None, None, "PARAMETRO", motivo="evento de prueba")
    with pytest.raises(sqlite3.DatabaseError):
        with base.conexion(True) as con:
            con.execute("UPDATE audit_logs SET motivo_cambio='alterado'")
    with pytest.raises(sqlite3.DatabaseError):
        with base.conexion(True) as con:
            con.execute("DELETE FROM audit_logs")
    # Devolver la bitácora a su estado por defecto (apagada) para no afectar otras pruebas.
    base.cambiar_estado_bitacora(False, gerencia)


def test_usuario_maestro(base):
    u, msg = base.autenticar("999000111", "Propietarios#Moon2026!")
    assert u and u["maestro"] and u["es_maestro"] and u["rol"] == "GERENCIA"
    assert base.autenticar("999000111", "otra-clave")[0] is None
    assert base.crear_usuario("999000111", "Intruso", "GERENCIA", u)[0] is False   # la cédula maestra está reservada
    ok, msg, temp = base.resetear_clave("1000000000", u, "Gerencia olvidó su clave")
    assert ok and temp


def test_permisos_delegados_y_visibilidad(base, equipo):
    d, aux = equipo["directora"], equipo["auxiliar"]
    assert d["director"] and d["permisos"]["contabilidad"] == R.DIRECTOR
    ok, msg = base.asignar_permiso(d, aux["cedula"], "contabilidad", R.VER, "Solo consulta en inducción")
    assert ok, msg
    assert base.nivel(base.enriquecer_usuario(base.obtener_usuario(aux["cedula"])), "contabilidad") == R.VER
    assert base.asignar_permiso(d, aux["cedula"], "oma", R.VER, "Intento fuera de su área")[0] is False
    assert base.asignar_permiso(d, equipo["comercial"]["cedula"], "contabilidad", R.VER, "Persona de otra área")[0] is False
    ok, msg = base.asignar_permiso(d, aux["cedula"], "contabilidad", None, "Vuelve al perfil del rol")
    assert ok and base.nivel(base.enriquecer_usuario(base.obtener_usuario(aux["cedula"])), "contabilidad") == R.EDITAR
    assert set(base.equipo_de(d)["cedula"]) == {aux["cedula"]}


def test_edicion_rechaza_hora_invalida_sin_borrar(base, equipo):
    pil = equipo["piloto"]
    cab = {"numero_libro": "900", "fecha": base.hoy(), "matricula": "HK-4854", "piloto_nombre": "Darío Ejemplo"}
    lid = base.registrar_libro(cab, [{"numero_vuelo": "4718", "origen": "EOH", "destino": "EBG", "hora_salida_min": 355,
                                      "tiempo_vuelo_min": 26}], [], None, pil, "PILOTO")
    tid = base.consulta("SELECT id FROM tramos_vuelo WHERE libro_id=?", (lid,))[0]["id"]
    ok, msg, n = base.actualizar_registro("tramos_vuelo", tid, {"hora_salida_min": "25:99"}, pil, "Corrección de prueba", "CONTABILIDAD")
    assert not ok and "no es válido" in msg
    assert base.consulta("SELECT hora_salida_min FROM tramos_vuelo WHERE id=?", (tid,))[0]["hora_salida_min"] == 355
    ok, msg, n = base.actualizar_registro("tramos_vuelo", tid, {"hora_salida_min": "06:10"}, pil, "Corrección de prueba", "CONTABILIDAD")
    assert ok and n == 1 and base.consulta("SELECT hora_salida_min FROM tramos_vuelo WHERE id=?", (tid,))[0]["hora_salida_min"] == 370


def test_guardado_de_gestion_es_todo_o_nada(base, gerencia):
    antes = len(base.df_gestion("tarifas_combustible"))
    ok, msg, errores = base.guardar_gestion("tarifas_combustible",
                                            [{"producto": "JET A1", "vigente_desde": "2026-01-01", "precio_galon": 14800},
                                             {"producto": "JET A1", "vigente_desde": "no-es-fecha", "precio_galon": 15000}],
                                            {}, [], gerencia, "Carga de tarifas", "GERENCIA")
    assert not ok and errores and len(base.df_gestion("tarifas_combustible")) == antes


def test_tiquete_toma_tarifa_de_su_estacion(base, gerencia, equipo):
    base.guardar_gestion("tarifas_combustible", [{"producto": "JET A1", "vigente_desde": "2020-01-01", "precio_galon": 14000},
                                                 {"producto": "JET A1", "estacion": "EOH", "vigente_desde": "2020-01-01", "precio_galon": 15500}],
                         {}, [], gerencia, "Tarifas de prueba", "GERENCIA")
    rid = base.registrar_tiquete({"recibo": "T-1", "fecha_consumo": base.hoy(), "estacion": "EOH", "matricula": "HK-4854",
                                  "producto": "JET A1", "galones": 100}, None, equipo["piloto"], "PILOTO")
    q = base.consulta("SELECT valor_unit, valor_total FROM combustible_tiquetes WHERE id=?", (rid,))[0]
    assert q["valor_unit"] == 15500 and q["valor_total"] == 1_550_000


def test_okr_visibilidad_y_tareas(base, equipo):
    d, aux, com = equipo["directora"], equipo["auxiliar"], equipo["comercial"]
    per = R.periodo_trimestre(base.hoy())
    ok, msg, _ = base.guardar_gestion("okr_tareas", [{"empleado_cedula": aux["cedula"], "area": "CONTABILIDAD", "titulo": "Conciliar noviembre",
                                                      "fecha_limite": base.hoy() + timedelta(days=2)}], {}, [], d, "Tarea del mes", "OKR")
    assert ok, msg
    tid = base.consulta("SELECT id FROM okr_tareas WHERE titulo='Conciliar noviembre'")[0]["id"]
    assert base.marcar_tarea(com, tid, "CUMPLIDA", "no es mía")[0] is False                  # otra persona no la marca
    assert base.marcar_tarea(aux, tid, "CUMPLIDA", "lista")[0]
    assert base.validar_tarea(aux, tid, "APROBADA", "")[0] is False                         # el empleado no se auto-valida
    assert base.validar_tarea(d, tid, "APROBADA", "bien")[0]
    assert len(base.okr_datos(com, per)["tareas"]) == 0                                      # cada quien ve lo suyo
    assert len(base.okr_datos(d, None)["tareas"]) >= 1
    res = base.resumen_desempeno(d, R.periodo_mes(base.hoy()))
    assert aux["cedula"] in res["CEDULA"].tolist() and com["cedula"] not in res["CEDULA"].tolist()
    ok, msg = base.guardar_evaluacion(d, aux["cedula"], per, {"puntaje_director": 90, "fortalezas": "Rigor"}, True)
    assert ok, msg


def test_siigo_y_factura(base, gerencia, equipo):
    import io
    import pandas as pd
    buf = io.BytesIO()
    pd.DataFrame([{"Fecha Entrega": base.hoy().strftime("%d/%m/%Y"), "No. Remisión": "T-1", "Aeropuerto": "EOH",
                   "Cantidad (Gal)": 100, "Vr. Unitario": 15600, "Valor Total": 1560000}]).to_excel(buf, index=False)
    datos, enc = base.leer_archivo_factura("terpel.xlsx", buf.getvalue())
    mapa = R.detectar_columnas_factura(enc)
    ok, msg, n = base.importar_factura("terpel.xlsx", buf.getvalue(), mapa, gerencia, "Factura de prueba")
    assert ok and n == 1
    assert base.importar_factura("terpel.xlsx", buf.getvalue(), mapa, gerencia, "Factura de prueba")[0] is False   # mismo archivo
    res = base.conciliacion_tres_vias(base.hoy() - timedelta(days=1), base.hoy())
    fila = res[res["recibo"] == "T-1"].iloc[0]
    assert fila["estado_factura"] == "CONCILIADO"
    k, errores = base.aplicar_precios_factura([fila.to_dict()], gerencia, "Precio facturado")
    assert k == 1 and not errores
    lineas, avisos = base.plano_siigo(R.periodo_mes(base.hoy()), True, False)
    assert lineas and any("en blanco" in a for a in avisos)   # cuentas aún sin parametrizar: avisa, no bloquea
