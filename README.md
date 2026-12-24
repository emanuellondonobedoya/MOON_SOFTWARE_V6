# Moon Aerolínea · Sistema de gestión · Versión 6

Aplicación web hecha en Python con Streamlit y una base SQLite. La lectura automática de documentos y la asistente MIA usan Claude (Anthropic) y son opcionales.

- **¿Va a instalarla o actualizarla?** Siga este archivo.
- **¿Va a cambiar el código?** Lea [GUIA_TECNICA.md](GUIA_TECNICA.md).

## 1. Módulos

| Menú | Qué hace |
|---|---|
| 🏠 Inicio | Avisos del día y accesos. |
| 📤 Subir documentos de vuelo | Recibo de combustible, manifiesto y libro de vuelo, en foto, PDF o a mano. |
| 🛫 Operaciones | Archivo para la Aerocivil, manifiestos, itinerario, bases de datos, peso y balance, cierres. |
| 💼 Contabilidad | Combustible, IVA y facturas, pago de pilotos, tiempos por ruta, cuentas por pagar, precios, Siigo, cierres. |
| ⛽ Bolsa de combustible | Saldo por proveedor, control de anticipos (13 columnas), recargas y consolidados guardados. |
| 🪪 Licencias y cursos | Vencimientos, renovaciones, personas sin acceso al sistema y empresas que prestan el servicio. |
| 📨 PQRS · 🛒 Compras · 🔒 Buzón | Solicitudes con estado, entrega estimada y semáforo; quejas y denuncias anónimas. |
| 📇 Directorio · 🎯 Metas y tareas · 👥 Mi equipo | Contacto y organigrama; objetivos, indicadores y tareas por persona o grupo; personas y permisos. |
| 📈 Tablero ejecutivo | Cifras y comparador entre meses, empleados, áreas, rutas y aviones. |
| 🏛️ Gerencia | Configuración, revisión de errores, uso de la IA, consolidados e historial de cambios. |
| 🗑️ Papelera | Recuperar lo borrado, borrar por fechas y vaciar. |
| 🌙 MIA | Luna flotante en todas las pantallas: resuelve dudas del sistema. |

## 2. Probar en Streamlit Community Cloud

1. Suba **todos** los archivos a un repositorio **privado** de GitHub, con las carpetas `assets`, `tests` y `.streamlit`.
2. En share.streamlit.io cree la aplicación con el archivo principal `app.py`.
3. En **Manage app → Settings → Secrets** pegue el contenido de `.streamlit/secrets.toml.example` y complete los valores.
   `GERENCIA_PASSWORD` es **obligatoria**: sin una clave propia nadie puede ingresar (la pantalla de ingreso explica qué falta).
4. Entre con la cédula y la clave de Gerencia. El sistema le pide cambiarla.

> **Streamlit Community Cloud es solo para mirar y probar.** No guarda los datos: cuando la aplicación se reinicia, la base y las fotos se pierden. Para trabajar de verdad use un servidor con disco propio o active la copia externa.

## 3. Instalar en un servidor o en un computador

```bash
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # complete los valores
streamlit run app.py
```

En un servidor defina además `MOON_DATA_DIR` con una carpeta fija (por ejemplo `/var/data/moon`): ahí quedan la base, las fotos, los PDF y las copias.

## 4. Actualizar desde la versión 4 o 5

La aplicación actualiza la base sola la primera vez que se abre, y antes guarda una copia en `respaldos/`. Si prefiere hacerlo a mano y ver los conteos:

```bash
python3 migrar_a_v6.py --solo-contar     # solo mira
python3 migrar_a_v6.py                   # copia, actualiza y compara
```

No se borra ni se renombra nada. Si una tabla perdiera registros, el programa restaura la copia.

**Cambia para las personas:** editar ya no incluye borrar. Gerencia y los directores del módulo pueden borrar; los demás necesitan el permiso en *Mi equipo → Permisos → Borrar*.

## 5. Dónde quedan las cosas

| Qué | Dónde |
|---|---|
| Base de datos | `moon_aerolinea.db` |
| Fotos y PDF | `evidencias/AÑO/MES/…` |
| Fotos de perfil y adjuntos | subcarpetas privadas de la carpeta de datos |
| Copias diarias | `respaldos/` |
| Claves y llaves | Secrets de Streamlit o `.streamlit/secrets.toml`. **Nunca** en GitHub |

## 6. Pruebas automáticas

```bash
pip install -r requirements-dev.txt
python3 -m pytest
```

Usan una base temporal con personas y vuelos inventados. Las que comparan contra Excel reales de la empresa solo corren si indica la carpeta con `MOON_GOLDEN_DIR`; esos archivos no van en el repositorio.

Para ver el sistema lleno de datos de mentira:

```bash
MOON_DATA_DIR=/tmp/moon_demo GERENCIA_PASSWORD='Demo#Moon2026x' python3 tests/datos_demo.py
MOON_DATA_DIR=/tmp/moon_demo GERENCIA_PASSWORD='Demo#Moon2026x' streamlit run app.py
```

## 7. Pendiente de la empresa

- Formato oficial de cada banco para el archivo de pagos. Las plantillas actuales son una propuesta: Gerencia → Configuración → Sistema y copias → Todos los parámetros → `bancos_plantillas`.
- Código, revisión y fecha vigentes del formato MO-A3-013: Operaciones → Archivo Aerocivil → Datos del formato.
- Cuentas contables y columnas de Siigo: Contabilidad → Siigo.
- Manual de marca, si quieren colores o letras distintos de los actuales: `ui_styles.py`.
