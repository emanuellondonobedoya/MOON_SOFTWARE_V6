# -*- coding: utf-8 -*-
"""Recorridos completos en pantalla: llenar un formulario, pulsar el botón y revisar que quedó guardado."""
import datetime as dt

import pytest

pytest.importorskip("streamlit.testing.v1")
from test_interfaz import correr, sin_errores  # noqa: E402


def _u(base, cedula):
    return base.enriquecer_usuario(base.obtener_usuario(cedula))


def _clic(at, texto):
    """Pulsa el primer botón cuyo nombre contenga ese texto."""
    b = next(b for b in at.button if texto in b.label)
    assert not b.disabled, f"«{b.label}» está deshabilitado"
    b.click()
    at.run()
    sin_errores(at)


def _campo(lista, texto):
    return next(x for x in lista if texto in x.label)


def _confirmar(at, motivo="Motivo de la prueba"):
    """Llena motivo y casilla de confirmación si aparecen."""
    for t in at.text_input:
        if "Motivo" in t.label or "Por qué se borra" in t.label:
            t.set_value(motivo)
    for c in at.checkbox:
        if c.key and c.key.endswith("cl"):
            c.check()
    at.run()
    sin_errores(at)


def test_crear_cuenta_por_pagar_en_pantalla(base, demo):
    at = correr(base, _u(base, "71000002"), {"nav": "contabilidad", "cont_sec": "🧾 Cuentas por pagar"})
    _campo(at.text_input, "Proveedor *").set_value("Flujo de Prueba SAS")
    _campo(at.date_input, "Vence el").set_value(base.hoy() + dt.timedelta(days=4))
    _campo(at.number_input, "Valor total").set_value(500000)
    _campo(at.number_input, "¿Ya abonó?").set_value(100000)
    _clic(at, "Guardar cuenta por pagar")
    r = base.consulta("SELECT saldo, origen, creado_por_cedula FROM cxp_documentos WHERE proveedor='Flujo de Prueba SAS'")
    assert r and r[0]["saldo"] == 400000 and r[0]["origen"] == "MANUAL"


def test_pagar_todas_las_marcadas(base, demo):
    at = correr(base, _u(base, "71000001"), {"nav": "contabilidad", "cont_sec": "🧾 Cuentas por pagar", "cxp_todas": True, "cxp_tipo": "Vencidas y en rojo"})
    antes = base.consulta("SELECT COUNT(*) n FROM cxp_documentos WHERE estado='PAGADA'")[0]["n"]
    _clic(at, "Marcar pagadas")
    assert base.consulta("SELECT COUNT(*) n FROM cxp_documentos WHERE estado='PAGADA'")[0]["n"] > antes


def test_renovar_licencias_en_pantalla(base, demo):
    at = correr(base, _u(base, "71000003"), {"nav": "licencias", "lic_todas": True, "lic_f_col": ["VENCIDA"]})
    _campo(at.number_input, "¿Por cuántos meses?").set_value(12)
    at.run()
    _clic(at, "Marcar renovada")
    r = base.consulta("SELECT fecha_vencimiento FROM licencias_personal WHERE cedula='70000001' AND vigente=1")[0]
    assert r["fecha_vencimiento"] > (base.hoy() + dt.timedelta(days=360)).isoformat()


def test_pedir_una_compra(base, demo):
    at = correr(base, _u(base, "71000004"), {"nav": "compras"})
    _campo(at.text_input, "¿Qué necesita?").set_value("Conos de rampa")
    _campo(at.text_area, "Explique el motivo").set_value("Los actuales están rotos")
    _clic(at, "Enviar solicitud")
    s = base.consulta("SELECT * FROM solicitudes WHERE asunto='Conos de rampa'")[0]
    assert s["area_origen"] == "OPERACIONES" and s["lider_cedula"] is None or s["lider_cedula"]


def test_borrar_y_recuperar_desde_la_papelera(base, demo):
    at = correr(base, _u(base, "71000003"), {"nav": "okr", "okr_sec": "🗑️ Historial", "his_q": "Tareas", "his_Tareas_todas": True})
    n = base.consulta("SELECT COUNT(*) n FROM okr_tareas WHERE activo=1 AND area='OPERACIONES'")[0]["n"]
    assert n
    _confirmar(at)
    _clic(at, "a la papelera")
    assert base.consulta("SELECT COUNT(*) n FROM okr_tareas WHERE activo=1 AND area='OPERACIONES'")[0]["n"] == 0
    at = correr(base, _u(base, "71000003"), {"nav": "papelera", "pap_todas": True})
    _clic(at, "Recuperar")
    assert base.consulta("SELECT COUNT(*) n FROM okr_tareas WHERE activo=1 AND area='OPERACIONES'")[0]["n"] == n


def test_crear_persona_con_contacto(base, demo):
    at = correr(base, _u(base, "71000001"), {"nav": "equipo"})
    at.text_input(key="nu_ced").set_value("79000001")
    at.text_input(key="nu_nom").set_value("Nueva Persona")
    at.text_input(key="nu_cel").set_value("3009998877")
    at.run()
    _confirmar(at)
    _clic(at, "Crear persona")
    p = base.obtener_usuario("79000001")
    assert p["telefono"] == p["whatsapp"] == "3009998877" and p["area"] == "CONTABILIDAD" and p["jefe_cedula"] == "71000001"
    assert "clave temporal" in " ".join(x.value.lower() for x in at.success)


def test_asignar_tarea_a_un_subequipo(base, demo):
    at = correr(base, _u(base, "71000003"), {"nav": "okr", "okr_sec": "🛠️ Crear y asignar", "okr_modo": "👥 Un grupo o todo el equipo", "grp_quien": "Un subequipo"})
    _campo(at.text_input, "Tarea *").set_value("Revisar chalecos")
    _clic(at, "Asignar a 3")
    assert base.consulta("SELECT COUNT(*) n FROM okr_tareas WHERE titulo='Revisar chalecos' AND subequipo_id IS NOT NULL")[0]["n"] == 3
    at = correr(base, _u(base, "70000002"), {"nav": "okr", "okr_sec": "👥 Mis subequipos"})
    sin_errores(at)


def test_preguntarle_a_mia(base, demo):
    at = correr(base, _u(base, "71000004"), {"nav": "inicio"})
    at.text_input(key="mia_q_luna").set_value("¿dónde cambio mi contraseña?")
    _clic(at, "Enviar")
    assert "Mi perfil" in at.session_state["mia_chat"][-1]["texto"]


def test_guardar_y_borrar_consolidado_de_combustible(base, demo):
    at = correr(base, _u(base, "71000001"), {"nav": "bolsa"})
    _clic(at, "Guardar este consolidado")
    assert base.consulta("SELECT COUNT(*) n FROM bolsa_consolidados WHERE eliminado=0")[0]["n"] == 1
    at = correr(base, _u(base, "1000000000"), {"nav": "bolsa", "bol_cs_todas": True})
    _confirmar(at)
    _clic(at, "Enviar 1 a la papelera")
    assert base.consulta("SELECT COUNT(*) n FROM bolsa_consolidados WHERE eliminado=0")[0]["n"] == 0


def test_cerrar_un_dia_y_borrar_su_consolidado(base, demo):
    g = _u(base, "1000000000")
    dia = base.hoy() - dt.timedelta(days=6)
    ok, msg = base.cerrar_dia("OPERACIONES", dia, g)
    assert ok, msg
    at = correr(base, g, {"nav": "gerencia", "ger_sec": "📦 Cierres y consolidados", "ger_cons_area": "OPERACIONES", "gc_OPERACIONES_consolidados_diarios_todas": True})
    _confirmar(at)
    _clic(at, "a la papelera")
    assert base.df_consolidados("DIARIO", "OPERACIONES").empty and base.estado_dia("OPERACIONES", dia) != "ABIERTO"      # se borró la copia, el día sigue cerrado
