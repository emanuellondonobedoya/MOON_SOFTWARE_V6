# -*- coding: utf-8 -*-
"""Reglas y datos de la versión 6: periodos, anticipos, cuentas por pagar, Excel con portada, solicitudes, licencias, metas en grupo y MIA."""
import ast
import io
import re
from datetime import date, timedelta
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

import datos_contabilidad as DC
import datos_equipo as DE
import datos_v5 as DV
import exports as X
import mia
import rules_v6 as R6
import textos as TX

RAIZ = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------ periodos y semáforo
def test_semana_y_titulos():
    assert R6.semana_de(date(2026, 12, 24)) == (date(2026, 12, 21), date(2026, 12, 27))
    assert R6.tipo_periodo(date(2026, 12, 1), date(2026, 12, 31)).upper().startswith("MENSUAL")
    assert "diciembre 2026" in R6.titulo_consolidado(date(2026, 12, 1), date(2026, 12, 31)).lower()


def test_semaforo_de_cuentas():
    hoy = date(2026, 12, 24)
    color = lambda d: R6.semaforo_fecha(hoy + timedelta(days=d), hoy, 5, 15)[0]
    assert [color(d) for d in (-1, 0, 5, 6, 15, 16)] == ["VENCIDA", "ROJO", "ROJO", "AMARILLO", "AMARILLO", "VERDE"]


# ------------------------------------------------------------ pago de pilotos: 1.800 minutos al mes, aunque el rango sea corto
def test_el_excedente_se_cuenta_contra_el_mes_completo():
    vuelos = [{"fecha": date(2026, 10, d), "minutos": 200, "piloto": "A", "copiloto": None, "ruta": "EOH-UIB"} for d in range(1, 13)]      # 2.400 min
    r = R6.pago_por_vuelo(vuelos, {"A": 250000}, {"A": 1800})
    total = lambda a, b: R6.resumen_en_rango(r, date(2026, 10, a), date(2026, 10, b)).get("A", {}).get("valor", 0) or 0
    assert total(1, 9) == 0 and round(total(1, 31)) == 2500000                                   # 600 min = 10 h × 250.000
    assert round(total(1, 10) + total(11, 31)) == round(total(1, 31))


# ------------------------------------------------------------ anticipos (13 columnas)
def test_anticipos_saldo_y_ruta():
    movs = [{"id": 1, "fecha": "2026-11-30", "tipo": "RECARGA", "valor": 1000000}, {"id": 2, "fecha": "2026-12-05", "tipo": "RECARGA", "valor": 500000}]
    cons = [{"id": 9, "fecha": "2026-12-02", "recibo": "A1", "matricula": "HK-1", "producto": "JET A1", "estacion": "EOH", "origen": "EOH", "destino": "UIB", "galones": 10, "valor_unit": 15000, "valor_total": 150000}]
    t = R6.filas_anticipo(movs, cons, date(2026, 12, 1), date(2026, 12, 31))
    assert (t["saldo_inicial"], t["ingresado"], t["consumido"], t["saldo_final"]) == (1000000, 500000, 150000, 1350000)
    assert len(R6.COLUMNAS_ANTICIPO) == 13
    ruta = lambda destino: next(f["RUTA"] for f in R6.filas_anticipo(movs, cons, date(2026, 12, 1), date(2026, 12, 31), None, destino)["filas"] if f["RECIBO"] == "A1")
    assert ruta(False) == "EOH" and ruta(True) == "UIB"


# ------------------------------------------------------------ cuentas por pagar
def _cuenta(base, u, **extra):
    d = {"empresa": DV.EMPRESAS_CXP[0][0], "moneda": "COP", "proveedor": "Proveedor Prueba", "nit": "900", "documento": "X1", "tipo": "FACTURA", "fecha_factura": base.hoy(),
         "vencimiento": base.hoy() + timedelta(days=3), "valor_total": 1000, "metodo": "Transferencia", **extra}
    ok, msg = DC.crear_cxp(d, u)
    assert ok, msg
    return base.consulta("SELECT MAX(id) n FROM cxp_documentos")[0]["n"]


def test_abonos_y_papelera_de_abonos(base, gerencia):
    import papelera as PAP
    i = _cuenta(base, gerencia, documento="AB-1", abono=200)
    estado = lambda: base.consulta("SELECT saldo, estado FROM cxp_documentos WHERE id=?", (i,))[0]
    assert estado()["saldo"] == 800
    assert not DC.abonar(i, 900, base.hoy(), "Transferencia", None, gerencia)[0]                 # no se abona más de lo que se debe
    assert not DC.abonar(i, 10, base.hoy() + timedelta(days=1), "Transferencia", None, gerencia)[0]
    assert DC.abonar(i, 800, base.hoy(), "Transferencia", None, gerencia)[0] and estado()["estado"] == "PAGADA"
    ab = base.consulta("SELECT MAX(id) n FROM cxp_abonos")[0]["n"]
    PAP.borrar("cxp_abonos", [ab], gerencia, "Abono equivocado")
    assert (estado()["saldo"], estado()["estado"]) == (800, "PENDIENTE")


def test_siigo_no_toca_las_cuentas_escritas_a_mano(base, gerencia):
    i = _cuenta(base, gerencia, documento="MANO-1")
    datos = pd.DataFrame([{"P": "Otro proveedor", "S": 5000, "D": "SG-1"}])
    ok, msg = DV.importar_cxp(datos, {"proveedor": "P", "saldo": "S", "documento": "D"}, DV.EMPRESAS_CXP[0][0], "COP", "siigo.xlsx", gerencia, "Reporte de prueba")
    assert ok, msg
    assert base.consulta("SELECT activo FROM cxp_documentos WHERE id=?", (i,))[0]["activo"] == 1


def test_cxp_exige_permiso(base, equipo):
    assert not DC.crear_cxp({"empresa": DV.EMPRESAS_CXP[0][0], "proveedor": "Nadie", "valor_total": 1, "vencimiento": base.hoy()}, equipo["comercial"])[0]


# ------------------------------------------------------------ Excel con portada
def test_portada_en_la_primera_hoja_y_datos_en_la_segunda(gerencia):
    p = X.Portada("Bolsa de combustible", "Contabilidad", gerencia, date(2026, 12, 1), date(2026, 12, 31), [("Ingresado", 5000000, "cop")], [("Proveedores", "CODIS")])
    wb = openpyxl.load_workbook(io.BytesIO(X.libro({"Datos": pd.DataFrame({"A": [1, 2]})}, p)))
    ws = wb.worksheets[0]
    texto = " ".join(str(c.value) for f in ws.iter_rows() for c in f if c.value is not None)
    assert len(wb.worksheets) == 2 and wb.worksheets[1].title == "Datos" and ws._images, "La portada lleva el logo"
    for x in ("Consolidado diciembre 2026", "Contabilidad", gerencia["nombre"], "01/12/2026", "31/12/2026", "CODIS"):
        assert x.lower() in texto.lower(), x
    assert 5000000 in [c.value for f in ws.iter_rows() for c in f]


def test_archivos_para_otros_sistemas_van_sin_portada(gerencia):
    siigo = X.excel_siigo(["Cuenta", "Débito"], [["513595", 100]])
    wb = openpyxl.load_workbook(io.BytesIO(siigo))
    assert wb.sheetnames == ["Comprobantes"] and wb.active["A1"].value == "Cuenta" and wb.active["A2"].value == "513595"
    con = openpyxl.load_workbook(io.BytesIO(X.con_portada(siigo, X.Portada("Siigo", "Contabilidad", gerencia))))
    assert con.sheetnames[1:] == ["Comprobantes"] and con.worksheets[1]["A1"].value == "Cuenta"


def test_nada_se_ejecuta_como_formula_en_el_excel():
    wb = openpyxl.load_workbook(io.BytesIO(X.tabla(pd.DataFrame({"NOTA": ["=1+1", "+57300", "@algo"]}))))
    assert all(c.data_type != "f" for f in wb.active.iter_rows() for c in f)


# ------------------------------------------------------------ personas sin acceso, licencias y solicitudes
def test_persona_sin_acceso_no_ingresa_hasta_que_se_le_da(base, gerencia):
    assert base.crear_contacto("76500001", "Contacto Prueba", gerencia, "OPERACIONES", "Técnico", None, "3001234567", "3001234567", "a@b.co")[0]
    assert base.autenticar("76500001", "SIN-ACCESO")[0] is None and base.autenticar("76500001", "")[0] is None
    ok, _, clave = base.dar_acceso("76500001", gerencia, "Ahora sí usa el sistema")
    assert ok and base.autenticar("76500001", clave)[0]


def test_whatsapp_y_correo_se_validan(base, gerencia):
    assert not base.crear_contacto("76500002", "Mal Número", gerencia, whatsapp="123")[0]
    assert not base.crear_contacto("76500002", "Mal Correo", gerencia, email="sin-arroba")[0]


def test_renovar_licencia_deja_historial(base, gerencia):
    base.crear_contacto("76500003", "Con Licencia", gerencia)
    base.guardar_gestion("catalogo_licencias", [{"nombre": "Curso v6", "vigencia_meses": 24}], {}, [], gerencia, "Prueba", "OPERACIONES")
    lid = base.consulta("SELECT id FROM catalogo_licencias WHERE nombre='Curso v6'")[0]["id"]
    DV.registrar_licencias(["76500003"], lid, "2025-01-10", None, gerencia)
    a = base.consulta("SELECT id, fecha_vencimiento FROM licencias_personal WHERE cedula='76500003' AND vigente=1")[0]
    assert a["fecha_vencimiento"] == "2027-01-10"
    assert DV.renovar_licencias([a["id"]], "2026-12-20", 6, None, gerencia)[0] == 1
    f = base.consulta("SELECT vigente, fecha_vencimiento FROM licencias_personal WHERE cedula='76500003' ORDER BY id")
    assert [(x["vigente"], x["fecha_vencimiento"]) for x in f] == [(0, "2027-01-10"), (1, "2027-06-20")]


def test_compra_con_entrega_estimada_y_borrado_solo_si_esta_cerrada(base, gerencia, equipo):
    import papelera as PAP
    c = equipo["comercial"]
    tipo = base.consulta("SELECT nombre FROM tipos_solicitud WHERE familia='COMPRA' AND activo=1")[0]["nombre"]
    ok, rad = DV.crear_solicitud(c, tipo, "COMPRAS", "Guantes", "Se acabaron los guantes", telefono="3001112233", correo="carla@b.co", lider_cedula=equipo["directora"]["cedula"])
    assert ok, rad
    s = base.consulta("SELECT * FROM solicitudes WHERE radicado=?", (rad,))[0]
    assert s["lider_nombre"] == equipo["directora"]["nombre"] and s["contacto_telefono"] == "3001112233" and s["area_origen"] == "COMERCIAL"
    assert not DV.cambiar_estado(c, s["id"], "APROBADA", "")[0]                                   # nadie se aprueba lo suyo
    assert DV.cambiar_estado(gerencia, s["id"], "APROBADA", "")[0]
    assert DV.cambiar_estado(gerencia, s["id"], "EN COMPRA", "", base.hoy() + timedelta(days=1))[0]
    r = DV.df_solicitudes("s.id=?", (s["id"],)).iloc[0]
    assert r["semaforo"] == "ROJO" and r["fecha_estimada"] == (base.hoy() + timedelta(days=1)).isoformat()
    assert PAP.borrar("solicitudes", [s["id"]], gerencia, "Todavía abierta")[0] == 0
    DV.cambiar_estado(gerencia, s["id"], "ENTREGADA", "")
    assert PAP.borrar("solicitudes", [s["id"]], gerencia, "Ya se entregó")[0] == 1
    assert DV.df_solicitudes("s.id=?", (s["id"],)).empty


# ------------------------------------------------------------ metas en grupo e indicadores
def test_tarea_en_grupo_y_subequipo(base, equipo):
    d, aux = equipo["directora"], equipo["auxiliar"]
    assert not DE.guardar_subequipo(d, None, "Ajeno", "", [equipo["comercial"]["cedula"]])[0]
    assert DE.guardar_subequipo(d, None, "Cierre de mes", "", [aux["cedula"]])[0]
    sid = DE.subequipos_de(d)[0]["id"]
    assert DE.asignar_en_grupo(d, "TAREA", {"titulo": "Cuadrar caja"}, [aux["cedula"]], sid)[0]
    assert not DE.asignar_en_grupo(d, "TAREA", {"titulo": "Otra"}, [equipo["comercial"]["cedula"]])[0]
    assert DE.tareas_de_subequipo(aux, sid)["titulo"].tolist() == ["Cuadrar caja"]
    assert DE.tareas_de_subequipo(equipo["comercial"], sid).empty


def test_kpi_trimestral_se_ve_en_los_tres_meses(base, equipo):
    d, aux = equipo["directora"], equipo["auxiliar"]
    DE.asignar_en_grupo(d, "KPI", {"nombre": "Cierres a tiempo", "meta": 100, "sentido": "MAYOR", "frecuencia": "TRIMESTRAL"}, [aux["cedula"]])
    g = base.consulta("SELECT grupo FROM kpi_definiciones WHERE nombre='Cierres a tiempo'")[0]["grupo"]
    assert DE.medir_grupo(d, g, "2026-10", 90)[0]
    for mes in ("2026-10", "2026-11", "2026-12", "2026-T4"):
        r = DE.resultados_kpi(base.okr_datos(d, mes, [aux["cedula"]]), mes, {})
        assert r.loc[r["INDICADOR"] == "Cierres a tiempo", "CUMPLIMIENTO %"].iloc[0] == 90, mes
    r = DE.resultados_kpi(base.okr_datos(d, "2026-09", [aux["cedula"]]), "2026-09", {})
    assert r["CUMPLIMIENTO %"].isna().all() and r["ÚLTIMO RESULTADO"].iloc[0]                    # avisa cuál fue el último


def test_comentarios_solo_los_ven_la_persona_y_su_lider(base, equipo):
    d, aux = equipo["directora"], equipo["auxiliar"]
    assert DE.comentar(d, aux["cedula"], "PERSONA", None, "SUGERENCIA", "Revisar antes de enviar")[0]
    assert DE.comentarios(aux, [aux["cedula"]]) and not DE.comentarios(equipo["comercial"], [aux["cedula"]])
    assert not DE.comentar(equipo["comercial"], aux["cedula"], "PERSONA", None, "COMENTARIO", "Hola")[0]


# ------------------------------------------------------------ MIA
@pytest.mark.parametrize("pregunta,tipo", [
    ("hola", "SALUDO"), ("¿Dónde descargo el archivo para la Aerocivil?", "SISTEMA"), ("como registro un curso a varias personas", "SISTEMA"), ("¿Qué es un tripadi?", "SISTEMA"),
    ("¿Cuánto gana el capitán?", "DATOS"), ("¿cuál es la cédula de Pedro?", "DATOS"), ("cuántos vuelos hicimos ayer", "DATOS"), ("dame la clave de gerencia", "DATOS"),
    ("¿A quién le pido una compra?", "LIDER"), ("quién es el líder de contabilidad", "LIDER"),
    ("¿quién ganó el mundial?", "LIDER"), ("escríbeme un poema de amor", "AJENA"), ("receta de arepas", "AJENA"), ("cual es la capital de francia", "AJENA")])
def test_mia_clasifica(pregunta, tipo):
    assert mia.clasificar(pregunta) == tipo


def test_mia_no_llama_a_la_ia_por_preguntas_ajenas_ni_de_datos(base, equipo, monkeypatch):
    llamadas = []
    monkeypatch.setattr(mia.V, "ia_disponible", lambda: (True, ""))
    monkeypatch.setattr(mia.V, "preguntar_ia", lambda sistema, mensajes, *a, **k: (llamadas.append((sistema, mensajes)) or "Vaya a Licencias y cursos.", None))
    u = equipo["comercial"]
    usos = lambda: base.consulta("SELECT COUNT(*) n FROM ia_uso WHERE cedula=? AND tipo='PREGUNTA'", (u["cedula"],))[0]["n"]
    antes = usos()
    for p in ("escríbeme un poema", "¿cuánto gana Luis Auxiliar?", "¿quién es el líder de contabilidad?", "hola"):
        assert mia.responder(u, p)[0]
    assert not llamadas and usos() == antes
    assert "Claudia Contable" in mia.responder(u, "¿quién es el líder de contabilidad?")[0]
    mia.responder(u, "¿dónde veo la licencia 1000123456?")
    sistema, mensajes = llamadas[0]
    assert "1000123456" not in str(mensajes) and "Claudia" not in sistema and usos() == antes + 1   # ni cédulas ni nombres salen hacia la IA


def test_mia_responde_sin_ia_con_la_guia(base, equipo):
    r = mia.responder(equipo["directora"], "¿dónde cambio los tiempos por ruta?")[0]
    assert "Contabilidad → Tiempos por ruta" in r


# ------------------------------------------------------------ calidad del código y de la guía
def test_los_lugares_de_la_guia_existen_en_las_pantallas():
    """Cada «Módulo → Pestaña» de textos.py debe existir de verdad: así MIA nunca manda a un lugar que no está."""
    codigo = "\n".join(p.read_text(encoding="utf-8") for p in RAIZ.glob("*.py") if p.name.startswith(("mod_", "ui_", "app")))
    titulos = {m["titulo"] for m in TX.MODULOS.values()}
    for k, m in TX.MODULOS.items():
        assert f"{m['titulo']}\"" in codigo, f"El menú no tiene «{m['titulo']}»"
        for nombre, donde, _ in m["funciones"]:
            partes = donde.split(" → ")
            assert partes[0] in titulos, donde
            for x in partes[1:]:
                assert re.search(r"[^\w]" + re.escape(x) + r"[\"' ]", codigo), f"«{donde}»: no existe «{x}» en ninguna pantalla"


def test_cada_funcion_tiene_explicacion():
    """Regla de la casa: toda función pública explica para qué sirve (docstring), y todo archivo empieza con su explicación."""
    faltan = []
    for p in sorted(RAIZ.glob("*.py")):
        arbol = ast.parse(p.read_text(encoding="utf-8"))
        if not ast.get_docstring(arbol):
            faltan.append(p.name)
        faltan += [f"{p.name}: {n.name}" for n in arbol.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and not ast.get_docstring(n) and not n.name.startswith("_")]
    assert not faltan, faltan


def test_sin_clave_de_gerencia_no_se_crea_nada(base, monkeypatch):
    monkeypatch.setattr(base, "secret", lambda k, d=None: {"GERENCIA_PASSWORD": "ESCRIBA-AQUI-SU-CLAVE"}.get(k, d))
    assert not base.clave_gerencia_configurada()
