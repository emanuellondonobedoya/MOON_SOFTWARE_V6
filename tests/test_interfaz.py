# -*- coding: utf-8 -*-
"""
Recorre cada módulo y sección de la aplicación con distintos perfiles, con la base LLENA de datos ficticios, y verifica que ninguna
pantalla falle. Si agrega una sección nueva, súmela a SECCIONES (los nombres se leen del código para que no se desactualicen).
"""
import time
from pathlib import Path

import pytest

st_testing = pytest.importorskip("streamlit.testing.v1")
APP = str(Path(__file__).resolve().parent.parent / "app.py")

import mod_contabilidad as MCO  # noqa: E402
import mod_operaciones as MO  # noqa: E402

SECCIONES = {
    "contabilidad": ("cont_sec", MCO.SECCIONES), "operaciones": ("ops_sec", MO.SECCIONES),
    "gerencia": ("ger_sec", ["🛡️ Revisión general", "🏅 Desempeño en el sistema", "🤖 Uso de la IA", "📦 Cierres y consolidados", "📜 Historial de cambios"]),
    "okr": ("okr_sec", ["🙋 Lo mío", "🛠️ Crear y asignar", "✅ Resultados y evaluación", "📊 Tablero", "🗑️ Historial"]),
}
PARAM = ["👥 Usuarios y permisos", "🧩 Módulos encendidos", "💾 Sistema y copias", "✈️ Flota, modelos y aeropuertos", "🗺️ Vuelos y rutas", "💲 Precios y fórmulas", "🧾 Cuentas de Siigo",
         "🎯 Metas, áreas y avisos"]
SIN_SECCION = ["inicio", "pilotos", "bolsa", "licencias", "solicitudes", "compras", "buzon", "directorio", "okr", "tablero", "equipo", "papelera", "ayuda", "cuenta"]


@pytest.fixture(autouse=True)
def descargas_de_verdad(monkeypatch):
    """Los archivos se arman solo cuando alguien pulsa el botón. En las pruebas se arman siempre, para que un Excel dañado se note."""
    import streamlit as st
    from streamlit.delta_generator import DeltaGenerator

    def probar(original):
        def boton(*args, **kw):
            datos = kw.get("data", next((a for a in args if callable(a) and not isinstance(a, DeltaGenerator)), None))
            if callable(datos):
                contenido = datos()
                assert isinstance(contenido, bytes) and len(contenido) > 50, f"Descarga vacía: {args}"
            return original(*args, **kw)
        return boton
    monkeypatch.setattr(DeltaGenerator, "download_button", probar(DeltaGenerator.download_button))
    monkeypatch.setattr(st, "download_button", probar(st.download_button))


def correr(base, usuario, estado):
    """Abre la aplicación como esa persona en la pantalla indicada."""
    at = st_testing.AppTest.from_file(APP, default_timeout=180)
    at.session_state["usuario"] = usuario
    at.session_state["ultimo_mov"] = time.time()
    for k, v in estado.items():
        at.session_state[k] = v
    at.run()
    return at


def sin_errores(at):
    assert not at.exception, [str(e.value)[:900] + "\n" + "\n".join(e.stack_trace[-6:]) for e in at.exception]


def _casos():
    for nav, (clave, secs) in SECCIONES.items():
        for s in secs:
            yield nav, {clave: s}
    for s in PARAM:
        yield "gerencia", {"ger_sec": "⚙️ Configuración", "par_sec": s}
    for modo in ("👥 Un grupo o todo el equipo", "🧩 Armar subequipos"):
        yield "okr", {"okr_sec": "🛠️ Crear y asignar", "okr_modo": modo}
    for que in ("Objetivos", "Indicadores", "Mediciones", "Comentarios"):
        yield "okr", {"okr_sec": "🗑️ Historial", "his_q": que}
    for p in ("Día", "Semana", "Año", "Total"):
        yield "bolsa", {"bol_rg_preset": p}
        yield "contabilidad", {"cont_sec": "⏱️ Pago de pilotos", **{"liq_xl_preset": p}}
    for fuente in ("⛽ Combustible", "👨‍✈️ Pago de pilotos", "🎯 Metas y desempeño"):
        yield "tablero", {"cmp_f": fuente}
    for nav in SIN_SECCION:
        yield nav, {}


@pytest.mark.parametrize("nav,estado", list(_casos()))
def test_gerencia_ve_todo_sin_errores(base, demo, nav, estado):
    sin_errores(correr(base, base.enriquecer_usuario(base.obtener_usuario("1000000000")), {"nav": nav, **estado}))


@pytest.mark.parametrize("cedula", ["71000001", "71000002", "71000003", "71000004", "71000005", "71000006", "70000001"])
@pytest.mark.parametrize("nav", ["inicio", "contabilidad", "operaciones", "cxp", *SIN_SECCION[1:]])
def test_cada_perfil_sin_errores(base, demo, cedula, nav):
    """Ningún perfil ve un error, ni al abrir lo que le corresponde ni al intentar abrir lo que no (el menú lo devuelve a su inicio)."""
    sin_errores(correr(base, base.enriquecer_usuario(base.obtener_usuario(cedula)), {"nav": nav}))


@pytest.mark.parametrize("seccion", PARAM)
def test_configuracion_con_el_usuario_maestro(base, demo, seccion):
    sin_errores(correr(base, base.enriquecer_usuario(base.usuario_maestro()), {"nav": "gerencia", "ger_sec": "⚙️ Configuración", "par_sec": seccion}))


def test_menu_respeta_permisos(base, demo):
    at = correr(base, base.enriquecer_usuario(base.obtener_usuario("71000004")), {"nav": "contabilidad"})
    sin_errores(at)
    opciones = at.sidebar.radio[0].options
    assert "💼 Contabilidad" not in opciones and "🗑️ Papelera" not in opciones and "🎯 Mis metas y tareas" in opciones


def test_modo_oscuro_y_mia_en_todas_las_pantallas(base, demo):
    with base.conexion(True) as con:
        con.execute("UPDATE usuarios SET tema='OSCURO' WHERE cedula='71000004'")
    for nav in ("inicio", "okr", "compras", "directorio"):
        at = correr(base, base.enriquecer_usuario(base.obtener_usuario("71000004")), {"nav": nav})
        sin_errores(at)
        assert any(t.key == "mia_q_luna" for t in at.text_input), f"Falta MIA en {nav}"
