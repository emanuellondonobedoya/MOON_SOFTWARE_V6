# -*- coding: utf-8 -*-
"""Papelera: qué se borra, quién puede, qué se recupera y qué se elimina del todo (con sus fotos)."""
from datetime import timedelta

import papelera as PAP
import rules_engine as R


def _recibo(base, u, numero, **extra):
    return base.registrar_tiquete({"recibo": numero, "proveedor": "TERPEL", "matricula": "HK-4803", "producto": "JET A1", "estacion": "EOH", "fecha_consumo": base.hoy(),
                                   "galones": 100, "valor_unit": 10000, **extra}, None, u, "CONTABILIDAD")


def _en_papelera(base, tabla, rid):
    return base.consulta("SELECT * FROM papelera WHERE tabla=? AND registro_id=? ORDER BY id DESC", (tabla, rid))[0]


def test_borrar_recuperar_y_eliminar(base, gerencia):
    rid = _recibo(base, gerencia, "PAP-1")
    assert PAP.borrar("combustible_tiquetes", [rid], gerencia, "no")[0] == 0                      # exige motivo
    assert PAP.borrar("combustible_tiquetes", [rid], gerencia, "Recibo repetido")[0] == 1
    assert "PAP-1" not in base.df_tiquetes(base.hoy(), base.hoy())["recibo"].tolist()
    p = _en_papelera(base, "combustible_tiquetes", rid)
    assert R.parse_fecha(p["vence"][:10]) == base.hoy() + timedelta(days=30)
    assert PAP.recuperar([p["id"]], gerencia)[0] == 1
    assert "PAP-1" in base.df_tiquetes(base.hoy(), base.hoy())["recibo"].tolist()
    PAP.borrar("combustible_tiquetes", [rid], gerencia, "Recibo repetido")
    n, _ = PAP.eliminar_definitivo([_en_papelera(base, "combustible_tiquetes", rid)["id"]], gerencia)
    assert n == 1 and not base.consulta("SELECT 1 FROM combustible_tiquetes WHERE id=?", (rid,))


def test_permiso_de_borrar_lo_da_el_director(base, equipo):
    d, aux = equipo["directora"], equipo["auxiliar"]
    rid = _recibo(base, aux, "PAP-2")
    assert PAP.borrar("combustible_tiquetes", [rid], aux, "Lo quiero borrar")[0] == 0             # editar no es borrar
    assert not PAP.dar_permiso_borrar(aux, aux["cedula"], "contabilidad", True)[0]
    assert not PAP.dar_permiso_borrar(d, equipo["comercial"]["cedula"], "contabilidad", True)[0]  # no es de su equipo
    assert PAP.dar_permiso_borrar(d, aux["cedula"], "contabilidad", True)[0]
    assert PAP.borrar("combustible_tiquetes", [rid], aux, "Lo quiero borrar")[0] == 1
    assert PAP.eliminar_definitivo([_en_papelera(base, "combustible_tiquetes", rid)["id"]], aux)[0] == 0      # eliminar del todo: solo Gerencia
    PAP.dar_permiso_borrar(d, aux["cedula"], "contabilidad", False)


def test_un_libro_se_lleva_sus_vuelos_y_no_reviven(base, gerencia):
    hoy = base.hoy()
    lid = base.registrar_libro({"numero_libro": "PAPL9", "fecha": hoy, "matricula": "HK-4803", "piloto_nombre": "Prueba Papelera"},
                               [{"numero_vuelo": "4711", "origen": "UIB", "destino": "EOH", "hora_salida_min": 700, "hora_llegada_min": 760, "tiempo_vuelo_min": 40}], [], None, gerencia, "OPERACIONES")
    base.sincronizar_plano(hoy, hoy, gerencia)
    tid = base.consulta("SELECT id FROM tramos_vuelo WHERE libro_id=?", (lid,))[0]["id"]
    vivos = lambda: base.consulta("SELECT COUNT(*) n FROM operaciones_plano WHERE tramo_id=? AND eliminado=0", (tid,))[0]["n"]
    assert vivos() == 1
    PAP.borrar("libros_vuelo", [lid], gerencia, "Libro equivocado")
    base.sincronizar_plano(hoy, hoy, gerencia)
    assert vivos() == 0
    PAP.recuperar([_en_papelera(base, "libros_vuelo", lid)["id"]], gerencia)
    assert vivos() == 1
    # borrar solo la fila del plano: al actualizar no debe volver
    pid = base.consulta("SELECT id FROM operaciones_plano WHERE tramo_id=?", (tid,))[0]["id"]
    PAP.borrar("operaciones_plano", [pid], gerencia, "Ese vuelo no se reporta")
    assert base.sincronizar_plano(hoy, hoy, gerencia)["eliminadas"] >= 1 and vivos() == 0


def test_la_foto_se_elimina_con_el_registro(base, gerencia):
    import io

    from PIL import Image

    import vision_ocr as V
    buf = io.BytesIO()
    Image.effect_noise((1000, 1000), 60).convert("RGB").save(buf, "JPEG")
    ev = V.guardar_evidencia(buf.getvalue(), "COMB", base.hoy(), 600, "HK-4803", 99, False)
    with base.conexion(True) as con:
        did = base._insertar_documento(con, {**ev, "tipo": "COMB", "fecha": base.hoy().isoformat(), "matricula": "HK-4803"}, gerencia, "CONTABILIDAD")
    rid = _recibo(base, gerencia, "PAP-3")
    with base.conexion(True) as con:
        con.execute("UPDATE combustible_tiquetes SET documento_id=? WHERE id=?", (did, rid))
        ruta = con.execute("SELECT ruta_archivo FROM documentos WHERE id=?", (did,)).fetchone()[0]
    assert V.leer_evidencia(ruta)
    PAP.borrar("combustible_tiquetes", [rid], gerencia, "Prueba con foto")
    assert V.leer_evidencia(ruta), "En la papelera la foto todavía existe"
    PAP.eliminar_definitivo([_en_papelera(base, "combustible_tiquetes", rid)["id"]], gerencia)
    assert not V.leer_evidencia(ruta) and not base.consulta("SELECT 1 FROM documentos WHERE id=?", (did,))
    assert _en_papelera(base, "combustible_tiquetes", rid)["huellas"], "Debe quedar la huella SHA-256 como constancia"


def test_se_vacia_sola_al_cumplir_el_plazo(base, gerencia):
    rid = _recibo(base, gerencia, "PAP-4")
    PAP.borrar("combustible_tiquetes", [rid], gerencia, "Prueba de plazo")
    with base.conexion(True) as con:
        con.execute("UPDATE papelera SET vence='2020-01-01 00:00:00' WHERE tabla='combustible_tiquetes' AND registro_id=?", (rid,))
    assert PAP.purgar_vencidos() >= 1 and not base.consulta("SELECT 1 FROM combustible_tiquetes WHERE id=?", (rid,))
    assert PAP.cambiar_plazo(45, gerencia)[0] and R.a_int(base.get_param("papelera_dias")) == 45
    PAP.cambiar_plazo(30, gerencia)


def test_buzon_conserva_un_minimo_y_oculta_al_denunciado(base, gerencia, equipo):
    import datos_v5 as DV
    d = equipo["directora"]
    base.asignar_permiso(gerencia, d["cedula"], "buzon", R.EDITAR, "Lectora del buzón")
    d = base.enriquecer_usuario(base.obtener_usuario(d["cedula"]))
    DV.crear_caso(None, "Otro", "Caso sobre la directora para la prueba", [], [d["cedula"]])
    cid = base.consulta("SELECT MAX(id) n FROM buzon_casos")[0]["n"]
    assert PAP.borrar("buzon_casos", [cid], gerencia, "Intento temprano")[0] == 0                 # abierto: no se borra
    with base.conexion(True) as con:
        con.execute("UPDATE buzon_casos SET estado='RESUELTO' WHERE id=?", (cid,))
    PAP.dar_permiso_borrar(gerencia, d["cedula"], "buzon", True)
    n, err = PAP.borrar("buzon_casos", [cid], d, "Borro el mío")
    assert n == 0 and "no existe" in err[0]
    assert PAP.borrar("buzon_casos", [cid], gerencia, "Caso cerrado")[0] == 1
    p = _en_papelera(base, "buzon_casos", cid)
    assert (R.parse_fecha(p["vence"][:10]) - base.hoy()).days > 300
    assert "directora" not in (p["detalle"] or "")                                                # nunca el contenido
    assert PAP.eliminar_definitivo([p["id"]], gerencia)[0] == 0


def test_borrar_por_fechas(base, gerencia):
    _recibo(base, gerencia, "PAP-5", fecha_consumo="2021-03-10")
    _recibo(base, gerencia, "PAP-6", fecha_consumo="2021-04-10")
    ids = PAP.ids_en_rango(gerencia, "Recibos de combustible", "2021-03-01", "2021-03-31")
    assert len(ids) == 1 and PAP.borrar("combustible_tiquetes", ids, gerencia, "Limpieza de marzo de 2021")[0] == 1
