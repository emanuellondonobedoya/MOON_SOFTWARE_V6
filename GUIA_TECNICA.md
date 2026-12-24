# Guía técnica · Moon Aerolínea versión 6

Para quien va a mantener el código. Supone que sabe Python básico; no necesita conocer Streamlit a fondo.

## 1. Cómo está armado

Todos los archivos `.py` están en una sola carpeta porque el proyecto se sube a GitHub desde la página web. El nombre dice qué es cada uno:

| Prefijo | Qué contiene | Regla |
|---|---|---|
| `app.py` | Menú y arranque | No tiene lógica del negocio |
| `mod_*.py` | Una pantalla por archivo | Dibuja y llama funciones de datos |
| `ui_*.py` | Piezas de pantalla compartidas | `ui_comun` (tablas, periodos, descargas), `ui_styles` (colores, gráficos), `ui_gestion` (equipo, precios, Siigo, sistema), `ui_okr` (metas) |
| `datos_*.py`, `database.py`, `papelera.py` | Leer y guardar | Aquí se revisan los permisos de nuevo |
| `rules_*.py` | Cálculos | No tocan la base ni la pantalla: son fáciles de probar |
| `esquema_v5.py`, `esquema_v6.py` | Tablas, columnas y parámetros | Solo se agrega, nunca se borra |
| `exports.py` | Todos los Excel, PDF y archivos planos | |
| `textos.py` | Todas las ayudas | Las usan las pantallas, la guía y MIA |

**Recorrido de un clic:** Streamlit vuelve a ejecutar `app.py` completo en cada clic. `main()` valida la sesión, dibuja el menú, llama la función del módulo y al final dibuja a MIA. Lo que debe recordarse entre clics va en `st.session_state` (en el código, `ss`).

**Recorrido de un dato:** pantalla (`mod_x`) → función de datos (`datos_x` o `database`) → regla (`rules_x`) → base → historial de cambios. Para entender una pantalla, lea primero la explicación al inicio de su archivo; cada función explica qué hace.

## 2. Mapa por módulo

| Pantalla | Archivo | Datos y reglas | Tablas principales | Permiso |
|---|---|---|---|---|
| Subir documentos | `mod_captura.py` | `vision_ocr`, `lector_pdf`, `database.registrar_*` | `documentos`, `combustible_tiquetes`, `libros_vuelo`, `tramos_vuelo`, `fichas_vuelo` | `pilotos` |
| Operaciones | `mod_operaciones.py` | `database.sincronizar_plano`, `exports.excel_plano_aerocivil` | `operaciones_plano`, `catalogo_rutas`, `itinerario`, `aeronaves` | `operaciones` |
| Contabilidad | `mod_contabilidad.py` | `datos_contabilidad`, `rules_v6.pago_por_vuelo` | `combustible_tiquetes`, `tiempos_ruta_pilotos`, `tarifas_*`, `liquidacion_ajustes` | `contabilidad` |
| IVA y facturas | `mod_iva.py` | `datos_v5.plano_combustible`, `asociar_factura` | `facturas_iva`, `tratamiento_iva_destino`, `facturas_combustible` | `contabilidad` |
| Cuentas por pagar | `mod_cxp.py` | `datos_contabilidad.*cxp*`, `abonar` | `cxp_documentos`, `cxp_abonos` | `cxp` |
| Bolsa de combustible | `mod_bolsa.py` | `rules_v6.filas_anticipo`, `rules_v5.saldo_bolsa` | `proveedores_combustible`, `bolsa_combustible_movimientos`, `bolsa_consolidados` | `bolsa` |
| Licencias | `mod_licencias.py` | `datos_v5.*licencias*` | `licencias_personal`, `catalogo_licencias`, `proveedores_servicio` | `licencias` |
| PQRS y compras | `mod_solicitudes.py` | `datos_v5.*solicitud*`, `rules_v5.FLUJO` | `solicitudes`, `solicitud_eventos`, `solicitud_adjuntos` | `pqrs`, `compras_aprobar`, `compras` |
| Buzón | `mod_buzon.py` | `datos_v5.*caso*` | `buzon_casos`, `buzon_mensajes`, `buzon_adjuntos` | `buzon` |
| Metas | `ui_okr.py` | `datos_equipo`, `database.resumen_desempeno` | `okr_*`, `kpi_*`, `subequipos`, `okr_comentarios` | líderes |
| Mi equipo | `ui_gestion.py` | `database.crear_usuario`, `crear_contacto`, `asignar_permiso` | `usuarios`, `permisos_usuario`, `permisos_borrado` | líderes |
| Tablero y comparador | `mod_tablero.py`, `mod_comparador.py` | `database.dataset_*` | solo lectura | `tablero` |
| Gerencia | `mod_gerencia.py`, `mod_cierres.py`, `audit_ai.py` | `database.cerrar_*`, `set_param` | `parametros`, `consolidados_*`, `audit_logs`, `ia_uso` | `gerencia` |
| Papelera | `mod_papelera.py` | `papelera.py` | `papelera` | permiso de borrar |
| MIA y ayuda | `mia.py`, `mod_ayuda.py` | `textos.py` | `mia_preguntas`, `ia_uso` | todos |

## 3. Permisos

- **Nivel por módulo** (`database.nivel`): 0 nada, 1 ver, 2 editar, 3 director, 4 maestro. Sale del perfil (`rules_engine.PERMISOS_ROL`) más lo que se dio a mano (`permisos_usuario`).
- **Borrar es aparte** (`database.puede_borrar`): Gerencia siempre; el director en sus módulos; los demás, si se les dio en `permisos_borrado`.
- `u["es_maestro"]` es Gerencia o los propietarios. `u["maestro"]` es solo el usuario de los propietarios, que vive en los secretos y nunca en la base.
- Personas con `con_acceso=0` son contactos: están en licencias y directorio, pero no pueden ingresar.

La pantalla oculta lo que no se puede hacer, pero **la función de datos siempre vuelve a revisar**. Si crea una función que guarda, revise el permiso dentro de ella.

## 4. Reglas del negocio que no son evidentes

- **Pago de pilotos.** Cada ruta tiene minutos fijos con fecha de vigencia. El salario cubre 1.800 minutos **al mes**; se paga lo que pase de ahí. En un rango corto (un día o una semana) el excedente se mide contra el acumulado de todo el mes, así la suma de las semanas da el mismo total del mes. Chárter y adicionales llevan tiempo a mano.
- **IVA del combustible.** No es un porcentaje: se toma de la factura electrónica y se reparte por galones. El destino decide si es descontable.
- **Bolsa.** El saldo se calcula cada vez a partir de recargas y recibos; no se guarda. Un consolidado guardado sí es una foto fija, con su huella SHA-256.
- **Carga del manifiesto.** Bodega principal + POD, de libras a kilos. Nunca se suma el equipaje.
- **Archivo Aerocivil.** Se arma con los libros. Lo que alguien corrige a mano o borra no se vuelve a pisar al actualizar.
- **Días cerrados.** Solo Gerencia los reabre. Borrar un consolidado no reabre el periodo.
- **Buzón anónimo.** No se guarda cédula, nombre ni hora, y no se escribe en el historial. El código de seguimiento se guarda como huella. Quien fue denunciado no ve el caso ni sabe que existe.

## 5. Papelera

`papelera.borrar()` oculta el registro (`eliminado=1` o `activo=0`) y lo anota en `papelera` con fecha de vencimiento. `purgar_vencidos()` corre cada hora desde `app.py` y elimina del todo lo vencido, con sus archivos. Queda la constancia y la huella del archivo.

Para que una tabla nueva use papelera, agréguela en `esquema_v6.PAPELERA`. No hay que tocar `papelera.py`.

## 6. Excel

- **Informes:** `X.libro({"Hoja": df}, C.portada("Título", "Área", desde, hasta, resumen, datos))`. La primera hoja es la portada; la información empieza en la segunda.
- **Archivos para otros sistemas** (Aerocivil, Siigo, banco, plantilla de itinerario): use `C.descarga_doble`. Da el archivo exacto y, aparte, la copia con portada.
- `C.descargar` recibe una función: el archivo se arma solo cuando alguien pulsa el botón.

## 7. Inteligencia artificial

- `vision_ocr.py` lee fotos. Un manifiesto en PDF digital se lee sin IA (`lector_pdf.py`).
- `mia.py` clasifica la pregunta **antes** de llamar a la IA. Saludos, datos, líderes y temas ajenos se contestan sin IA. A la IA solo llegan la guía y la pregunta con los números largos tapados.
- Cada uso se cuenta en `ia_uso` (quién, cuándo y para qué). No se guarda el contenido con nombre.
- Sin `ANTHROPIC_API_KEY` todo funciona a mano y MIA busca en la guía.

## 8. Recetas

**Cambiar un texto o el nombre de un módulo.** `textos.py`. Si nombra una pestaña, debe llamarse igual en la pantalla: una prueba lo revisa.

**Cambiar un valor** (días, porcentajes, horas). Casi siempre es un parámetro: Gerencia → Configuración → Sistema y copias → Todos los parámetros. Los valores iniciales están en `PARAMETROS` de los archivos `esquema_*` y en `database.PARAMETROS_DEFECTO`.

**Agregar una columna.** En `esquema_v6.COLUMNAS`. Si se edita en una tabla, súmela también en `CAMPOS_NUEVOS` y en la lista `columnas` de su pantalla.

**Agregar una tabla editable.** `TABLAS` y `TABLAS_GESTION` en `esquema_v6.py`, y en la pantalla:

```python
C.editor_gestion(db.df_gestion("mi_tabla"), tabla="mi_tabla", key="mt", usuario=u, modulo="OPERACIONES",
                 columnas=[("NOMBRE", "nombre", "texto"), ("FECHA", "fecha", "fecha")])
```

Ya trae buscador, filtros, motivo, historial y papelera.

**Agregar un módulo.**
1. Cree `mod_nombre.py` con `modulo_nombre(u)`; empiece con `U.encabezado("nombre")`.
2. Describa el módulo en `textos.MODULOS`.
3. Agregue una línea en `MODULOS` de `app.py`.
4. Si necesita permiso propio, súmelo en `rules_engine.MODULOS_PERMISO` y en `ui_gestion.CORTO_MOD`.
5. Súmelo a `SIN_SECCION` en `tests/test_interfaz.py`.

**Agregar una fuente al comparador.** Una función en `mod_comparador.py` y una línea en `FUENTES`.

**Cambiar colores.** `TOKENS` en `ui_styles.py`: hay un juego para claro y otro para oscuro.

## 9. Antes de publicar un cambio

1. `python3 -m pytest`. Abre todas las pantallas con siete perfiles distintos y arma todos los Excel.
2. Mire la pantalla que cambió en modo claro y oscuro.
3. Pruebe con una **copia** de la base, nunca con la real.
4. Descargue una copia de seguridad antes de actualizar el servidor.

| Archivo de pruebas | Qué revisa |
|---|---|
| `test_reglas.py`, `test_golden_v5.py` | Cálculos con resultado conocido |
| `test_v6.py` | Anticipos, abonos, portada, licencias, compras, metas en grupo, MIA; que la guía coincida con las pantallas y que cada función tenga explicación |
| `test_datos.py`, `test_papelera.py`, `test_respaldo.py` | Permisos, historial, papelera y copias |
| `test_interfaz.py`, `test_flujos.py` | Pantallas y recorridos completos |
| `test_privados.py` | Octubre y CODIS contra los Excel reales (solo con `MOON_GOLDEN_DIR`) |

## 10. Límites conocidos

- SQLite sirve bien para una empresa de este tamaño en **un solo** servidor. Si algún día hay varios servidores a la vez, habría que pasar a PostgreSQL.
- Las tablas en modo oscuro se logran invirtiendo la luz del dibujo; por eso el círculo amarillo se ve ámbar.
- Al actualizar Streamlit, revise el modo oscuro: los nombres internos de sus controles cambian entre versiones. Por eso las versiones están fijas en `requirements.txt`.
