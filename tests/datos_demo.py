# -*- coding: utf-8 -*-
"""
Datos FICTICIOS para probar las pantallas con información (personas, vuelos, recibos, cuentas, licencias, solicitudes y metas).
También sirve para ver el sistema lleno en su computador, con una base de prueba:

    MOON_DATA_DIR=/tmp/moon_demo GERENCIA_PASSWORD='Demo#Moon2026x' python tests/datos_demo.py
"""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

RUTAS = [("4710", "EOH", "UIB", 62, 41), ("4711", "UIB", "EOH", 60, 40), ("4718", "EOH", "BSC", 70, 47), ("4719", "BSC", "EOH", 72, 49),
         ("4730", "EOH", "CZU", 55, 38), ("4731", "CZU", "EOH", 54, 37), ("4742", "EOH", "MTR", 58, 40), ("4743", "MTR", "EOH", 57, 39)]
PILOTOS = [("70000001", "Andrés Pruebas", "PTL"), ("70000002", "Beatriz Ficticia", "PTL"), ("70000003", "Camilo Ejemplo", "PCA"), ("70000004", "Diana Muestra", "PCA")]


def poblar(db, gerencia) -> dict:
    """Llena la base con unos cinco meses de operación inventada. Devuelve las personas creadas, listas para iniciar sesión."""
    import datos_contabilidad as DC
    import datos_equipo as DE
    import datos_v5 as DV

    hoy = db.hoy()
    gente = [("71000001", "Alba Contadora", "CONTABILIDAD", "CONTABILIDAD", "Directora contable", 1), ("71000002", "Óscar Auxiliar", "CONTABILIDAD", "CONTABILIDAD", "Auxiliar contable", 0),
             ("71000003", "Olga Despacho", "OPERACIONES", "OPERACIONES", "Directora de operaciones", 1), ("71000004", "Pedro Rampa", "COLABORADOR", "OPERACIONES", "Auxiliar de rampa", 0),
             ("71000005", "Marta Administra", "COLABORADOR", "ADMINISTRATIVO", "Directora administrativa", 1), ("71000006", "Carla Compras", "COLABORADOR", "ADMINISTRATIVO", "Auxiliar administrativa", 0)]
    areas = db.areas_empresa()
    for ced, nom, rol, area, cargo, d in gente:
        ok, msg, _ = db.crear_usuario(ced, nom, rol, gerencia, area=area if area in areas else areas[0], cargo=cargo, es_director=d, telefono="300" + ced[-7:], whatsapp="300" + ced[-7:],
                                      email=f"persona{ced[-1]}@ejemplo.com")
        assert ok, msg
    for ced, nom, cat in PILOTOS:
        ok, msg, _ = db.crear_usuario(ced, nom, "PILOTO", gerencia, cat, f"{cat} {ced}", area="OPERACIONES", cargo="Piloto" if cat == "PTL" else "Copiloto", jefe_cedula="71000003")
        assert ok, msg
    db.asignar_permiso(gerencia, "71000005", "compras_aprobar", 2, "Aprueba las compras")
    db.asignar_permiso(gerencia, "71000006", "compras", 2, "Gestiona las compras")
    db.crear_contacto("72000001", "Tomás Sin Acceso", gerencia, "OPERACIONES", "Técnico externo", "71000003", "3105550101", "3105550101")
    with db.conexion(True) as con:
        con.execute("UPDATE usuarios SET forzar_cambio_clave=0")
    db.guardar_gestion("tarifas_combustible", [{"producto": "JET A1", "vigente_desde": "2020-01-01", "precio_galon": 14850}], {}, [], gerencia, "Precio de prueba", "CONTABILIDAD")
    db.guardar_gestion("tarifas_tripulacion", [{"categoria": "PTL", "valor_hora": 250000, "vigente_desde": "2020-01-01"}, {"categoria": "PCA", "valor_hora": 110000, "vigente_desde": "2020-01-01"}],
                       {}, [], gerencia, "Valores de prueba", "CONTABILIDAD")
    db.guardar_gestion("tiempos_ruta_pilotos", [{"origen": o, "destino": d, "minutos": m, "vigente_desde": "2020-01-01"} for _, o, d, m, _ in RUTAS[:6]], {}, [], gerencia, "Tiempos de prueba", "CONTABILIDAD")
    db.guardar_gestion("bolsa_combustible_movimientos", [{"proveedor": p, "fecha": hoy - timedelta(days=150 - 30 * i), "tipo": "RECARGA", "valor": 60000000} for p in DV.proveedores()[:2] for i in range(4)],
                       {}, [], gerencia, "Recargas de prueba", "CONTABILIDAD")

    db.guardar_gestion("catalogo_rutas", [{"numero_vuelo": "9" + n[1:], "origen": o, "destino": d, "tipo_vuelo": "R" if i < 6 else "A", "combustible_estandar": 60 + 5 * i} for i, (n, o, d, _, _) in enumerate(RUTAS)],
                       {}, [], gerencia, "Catálogo de prueba", "OPERACIONES")
    RUTAS[:] = [("9" + n[1:], o, d, t, v) for n, o, d, t, v in RUTAS]
    prov, naves = DV.proveedores()[:2], db.df_aeronaves()["matricula"].tolist()[:3]
    libro = 1000
    for atras in range(135, -1, -3):
        f = hoy - timedelta(days=atras)
        for j in range(2):
            libro += 1
            mat, p, c = naves[(atras + j) % len(naves)], PILOTOS[(atras // 3 + j) % 2], PILOTOS[2 + (atras // 3) % 2]
            tramos, salida = [], 360 + 40 * j
            for num, o, d, total, vuelo in RUTAS[4 * j:4 * j + 4]:
                tramos.append({"numero_vuelo": num, "origen": o, "destino": d, "hora_salida_min": salida, "hora_llegada_min": salida + total, "tiempo_vuelo_min": vuelo, "tiempo_total_min": total,
                               "pax_total": 12 + (libro + salida) % 7})
                salida += total + 35
            db.registrar_libro({"numero_libro": str(libro), "fecha": f, "matricula": mat, "piloto_nombre": p[1], "piloto_cedula": p[0], "copiloto_nombre": c[1], "copiloto_cedula": c[0]}, tramos, [], None,
                               gerencia, "OPERACIONES")
            db.registrar_tiquete({"recibo": f"R{libro}", "proveedor": prov[j % len(prov)], "matricula": mat, "producto": "JET A1", "estacion": RUTAS[4 * j][1], "destino": RUTAS[4 * j][2] if libro % 5 else None,
                                  "fecha_consumo": f, "galones": 150 + libro % 60, "valor_unit": 14850 if libro % 17 else None, "numero_vuelo": RUTAS[4 * j][0]}, None, gerencia, "CONTABILIDAD")
            db.registrar_fichas([{"fecha": f, "matricula": mat, "numero_vuelo": RUTAS[4 * j][0], "origen": RUTAS[4 * j][1], "destino": RUTAS[4 * j][2], "pax_total": 14, "pagan": 14, "piloto_nombre": p[1]}], None, gerencia, "OPERACIONES")
    with db.conexion(True) as con:                            # el catálogo del sistema ya empieza este mes: se extiende hacia atrás
        con.execute("UPDATE catalogo_rutas SET vigente_desde='2020-01-01' WHERE numero_vuelo LIKE '97%'")
    db.sincronizar_plano(hoy - timedelta(days=140), hoy, gerencia)

    for i, (p, dias, valor, abono) in enumerate([("Hangar Ejemplo SAS", -6, 4800000, 0), ("Catering de Prueba", 2, 1250000, 250000), ("Seguros Ficticios", 11, 9300000, 0), ("Papelería Demo", 40, 320000, 0)]):
        ok, msg = DC.crear_cxp({"empresa": DV.EMPRESAS_CXP[0][0], "moneda": "COP", "proveedor": p, "nit": f"90000000{i}", "documento": f"FE-{i + 1}", "tipo": "FACTURA", "concepto": "Servicio de prueba",
                                "fecha_factura": hoy - timedelta(days=20), "vencimiento": hoy + timedelta(days=dias), "valor_total": valor, "abono": abono, "metodo": DC.METODOS_PAGO[0]}, gerencia)
        assert ok, msg
    db.guardar_gestion("proveedores_servicio", [{"empresa": "Centro Médico Demo", "servicio": "Certificado médico", "contacto": "Recepción", "whatsapp": "3115550102", "email": "citas@ejemplo.com"}], {}, [],
                       gerencia, "Empresa de prueba", "OPERACIONES")
    pid = db.consulta("SELECT id FROM proveedores_servicio")[0]["id"]
    db.guardar_gestion("catalogo_licencias", [{"nombre": "Certificado médico demo", "vigencia_meses": 12, "proveedor_id": pid}, {"nombre": "Mercancías peligrosas demo", "vigencia_meses": 24}], {}, [], gerencia,
                       "Catálogo de prueba", "OPERACIONES")
    lic = {r["nombre"]: r["id"] for r in db.consulta("SELECT id, nombre FROM catalogo_licencias WHERE nombre LIKE '%demo'")}
    for (ced, *_), dias in zip([*PILOTOS, ("72000001",), ("71000004",)], (-4, 9, 45, 300, 20, 200)):
        DV.registrar_licencias([ced], lic["Certificado médico demo"], hoy - timedelta(days=300), hoy + timedelta(days=dias), gerencia)
    quien = {c: db.enriquecer_usuario(db.obtener_usuario(c)) for c in ("71000001", "71000002", "71000003", "71000004", "71000005", "71000006", "70000001")}
    tc = db.consulta("SELECT nombre FROM tipos_solicitud WHERE familia='COMPRA' AND activo=1")[0]["nombre"]
    tp = db.consulta("SELECT nombre FROM tipos_solicitud WHERE familia='PQRS' AND activo=1")[0]["nombre"]
    for i, (que, dias) in enumerate([("Guantes de carga", 1), ("Resmas de papel", 4), ("Radio portátil", 20), ("Botiquín", -2)]):
        ok, msg = DV.crear_solicitud(quien["71000004"], tc, "COMPRAS", que, "Se necesita para trabajar en la rampa", "NORMAL", 2 + i, hoy + timedelta(days=dias), [], "3005550103", "pedro@ejemplo.com", "71000003")
        assert ok, msg
    sid = db.consulta("SELECT MIN(id) n FROM solicitudes WHERE familia='COMPRA'")[0]["n"]
    assert DV.cambiar_estado(quien["71000005"], sid, "APROBADA", "")[0]
    assert DV.cambiar_estado(quien["71000006"], sid, "EN COMPRA", "", hoy + timedelta(days=1))[0]
    assert DV.cambiar_estado(quien["71000005"], sid + 3, "RECHAZADA", "Ya hay existencias en bodega")[0]
    assert DV.crear_solicitud(quien["71000004"], tp, "CONTABILIDAD", "Corregir mi desprendible", "El valor no coincide con lo esperado")[0]
    assert DV.crear_caso(None, db.consulta("SELECT nombre FROM buzon_categorias WHERE activo=1")[0]["nombre"], "Este es un caso de prueba del buzón", [], [])[0]

    olga, mes = quien["71000003"], f"{hoy:%Y-%m}"
    equipo = ["70000001", "70000002", "70000003", "70000004", "71000004"]
    assert DE.guardar_subequipo(olga, None, "Turno de la mañana", "Primeros vuelos", equipo[:3])[0]
    sub = DE.subequipos_de(olga)[0]["id"]
    assert DE.asignar_en_grupo(olga, "TAREA", {"titulo": "Entregar libros del día", "fecha_limite": hoy + timedelta(days=2), "estado": "PENDIENTE", "validacion_director": "PENDIENTE"}, equipo[:3], sub)[0]
    assert DE.asignar_en_grupo(olga, "KPI", {"nombre": "Puntualidad", "meta": 95, "unidad": "%", "sentido": "MAYOR", "frecuencia": "MENSUAL"}, equipo)[0]
    assert DE.asignar_en_grupo(olga, "OBJETIVO", {"titulo": "Documentos completos el mismo día", "periodo": mes, "estado": "ACTIVO"}, equipo, None,
                               [{"descripcion": "Vuelos con documentos", "valor_inicial": 0, "meta": 100, "unidad": "%", "sentido": "MAYOR"}])[0]
    kpis = db.consulta("SELECT id FROM kpi_definiciones ORDER BY id")
    m, periodos = hoy.replace(day=1), []
    for _ in range(4):
        periodos.append(f"{m:%Y-%m}")
        m = (m - timedelta(days=1)).replace(day=1)
    db.guardar_gestion("kpi_mediciones", [{"kpi_id": k["id"], "periodo": p, "valor": 80 + (k["id"] * 7 + i * 5) % 19} for k in kpis for i, p in enumerate(periodos)], {}, [], olga, "Resultados de prueba", "OKR")
    assert DE.comentar(olga, "70000001", "PERSONA", None, "SUGERENCIA", "Subir el libro apenas termine el vuelo")[0]
    return quien


if __name__ == "__main__":
    import database as base
    base.init_db()
    ced = base.consulta("SELECT cedula FROM usuarios WHERE rol='GERENCIA'")[0]["cedula"]
    poblar(base, base.enriquecer_usuario(base.obtener_usuario(ced)))
    print("Listo. Base de prueba en", base.DATA_DIR)
