# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Textos de la aplicación (textos.py)

Para qué sirve: es la ÚNICA fuente de los títulos y ayudas. La usan las pantallas, la página de Ayuda y el asistente MIA.
Para cambiar cómo se llama un módulo o qué explica, edite solo este archivo.

Cada módulo tiene:
  titulo, icono  → como aparece en el menú
  para_que       → 2 o 3 líneas: para qué sirve
  quien          → quién lo usa
  pasos          → recorrido corto de 3 pasos (se muestra la primera vez)
  funciones      → [(función, dónde está, explicación)]
"""
from __future__ import annotations

MODULOS = {
    "inicio": {
        "titulo": "Inicio", "icono": "🏠",
        "para_que": "Es su página de llegada: avisos que necesitan su atención y accesos a los módulos que puede usar.",
        "quien": "Todo el personal.",
        "pasos": ["Mire los avisos: licencias por vencer, cuentas, compras, solicitudes y saldos de combustible.", "Entre a un módulo desde el menú de la izquierda.",
                  "Si tiene una duda, pregúntele a MIA en la luna de abajo a la derecha."],
        "funciones": [("Avisos", "Inicio", "Lo que necesita su atención hoy, según sus permisos.")]},
    "pilotos": {
        "titulo": "Subir documentos de vuelo", "icono": "📤",
        "para_que": "Aquí se suben el recibo de combustible, el manifiesto de vuelo y el libro de vuelo, en foto o PDF. "
                    "El sistema los lee; usted compara y guarda. También puede llenarlos a mano.",
        "quien": "Pilotos, Operaciones y Contabilidad.",
        "pasos": ["Elija el tipo de documento y suba una o varias fotos o PDF (o pulse «Llenar a mano»).", "Pulse «Leer» y compare cada dato con el papel. Lo dudoso sale en amarillo.",
                  "Marque la casilla de confirmación y guarde."],
        "funciones": [("Subir varios archivos a la vez", "Subir documentos de vuelo", "Escoja muchas fotos o PDF juntos. Un PDF de varias hojas se separa en un documento por hoja."),
                      ("Llenar a mano", "Subir documentos de vuelo", "Si la foto no se lee o no tiene el documento, llene el formulario. Después puede adjuntar el soporte.")]},
    "operaciones": {
        "titulo": "Operaciones", "icono": "🛫",
        "para_que": "Con los libros y manifiestos guardados, el sistema arma solo el archivo para la Aerocivil. Aquí se revisa, se completa lo que falta y se descarga en Excel.",
        "quien": "Operaciones y despacho.",
        "pasos": ["En «Archivo Aerocivil» elija las fechas y pulse «Actualizar con los documentos».", "Complete las celdas amarillas (los chárter se llenan a mano).",
                  "Descargue el Excel. Se puede bajar aunque falten datos: las celdas vacías salen resaltadas."],
        "funciones": [("Descargar el archivo para la Aerocivil", "Operaciones → Archivo Aerocivil", "Excel de 27 columnas con el formato MO-A3-013. Hay dos botones: para cargar (formato exacto) y con portada informativa."),
                      ("Cambiar el código, la revisión o la fecha del formato", "Operaciones → Archivo Aerocivil", "Recuadro «Datos del formato». Lo edita Operaciones cuando cambie la versión del formato."),
                      ("Devolver el combustible al valor del catálogo", "Operaciones → Archivo Aerocivil", "Si alguien escribió el combustible a mano, un botón lo devuelve al valor del catálogo de vuelos."),
                      ("Manifiestos de vuelo", "Operaciones → Manifiestos de vuelo", "Pasajeros, carga en libras y kilos, y si los números cuadran."),
                      ("Itinerario", "Operaciones → Itinerario", "Programa vuelos, los compara con lo volado y avisa si faltan documentos."),
                      ("Aviones, modelos, catálogo de vuelos (hoja BD) y aeropuertos", "Operaciones → Bases de datos", "Se editan, se descargan y se cargan desde Excel."),
                      ("Peso y balance", "Operaciones → Peso y balance", "Peso estimado de cada vuelo frente al límite del avión y de la pista."),
                      ("Cerrar el día o el mes", "Operaciones → Cierres y consolidados", "Guarda una copia que ya no cambia y se puede descargar.")]},
    "contabilidad": {
        "titulo": "Contabilidad", "icono": "💼",
        "para_que": "Reúne los recibos de combustible con su valor, el IVA y la ruta; calcula el pago de pilotos con los tiempos por ruta; lleva las cuentas por pagar y prepara el archivo para Siigo.",
        "quien": "Contabilidad.",
        "pasos": ["En «Combustible» revise los recibos del periodo.", "En «Pago de pilotos» escriba solo los tiempos de chárter y adicionales; lo demás se calcula solo.",
                  "Descargue el Excel: trae portada, vuelos, resumen, rutas y acumulados."],
        "funciones": [("Ver, corregir y borrar recibos", "Contabilidad → Combustible", "Filtre, corrija con doble clic y marque filas para borrarlas."),
                      ("Archivo contable de combustible por recibo", "Contabilidad → IVA y facturas", "Recibo, ruta, galones, precio, valor, IVA, tratamiento del IVA y cuenta."),
                      ("Repartir el IVA de una factura", "Contabilidad → IVA y facturas", "Cargue el XML de la DIAN: el IVA se reparte entre sus recibos según los galones."),
                      ("Pago de pilotos", "Contabilidad → Pago de pilotos", "Por día, semana, mes o las fechas que quiera. Suma lo que pasa de 1.800 minutos al mes."),
                      ("Minutos de cada ruta", "Contabilidad → Tiempos por ruta", "Escríbalos o cárguelos desde un Excel, con la fecha desde la que valen."),
                      ("Precio del combustible y valor hora de tripulación", "Contabilidad → Precios y fórmulas", "Cada valor tiene fecha de inicio: lo anterior no cambia."),
                      ("Archivo para Siigo", "Contabilidad → Siigo", "Listo para «Subir desde Excel». Ahí mismo se configuran cuentas y columnas."),
                      ("Fotos y PDF", "Contabilidad → Soportes", "Buscar el documento de donde salió cada dato.")]},
    "bolsa": {
        "titulo": "Bolsa de combustible", "icono": "⛽",
        "para_que": "Muestra cuánto dinero queda con cada proveedor de combustible, o cuánto se le debe. Cada recibo guardado se descuenta solo.",
        "quien": "Administración, Contabilidad y Gerencia.",
        "pasos": ["Registre el pago al proveedor en «Recargas y ajustes».", "En «Anticipos» elija proveedores y fechas: verá saldo inicial, ingresado, consumido y saldo final.",
                  "Descargue el Excel o guarde el consolidado."],
        "funciones": [("Registrar un pago al proveedor", "Bolsa de combustible → Recargas y ajustes", "Suma dinero a la bolsa de un proveedor."),
                      ("Excel de control de anticipos", "Bolsa de combustible → Anticipos", "Las 13 columnas de siempre, de un proveedor, de varios o de todos juntos. La columna RUTA puede ser donde se tanqueó o el destino del vuelo."),
                      ("Corregir valor, IVA o borrar un recibo", "Bolsa de combustible → Anticipos", "Doble clic en la celda, o marque la fila para borrarla."),
                      ("Consolidados guardados", "Bolsa de combustible → Consolidados guardados", "Volver a descargarlos o borrarlos."),
                      ("Alerta de saldo bajo", "Bolsa de combustible → Proveedores y límites", "Avisa cuando el saldo baja de un valor o alcanza para pocos días.")]},
    "cxp": {
        "titulo": "Cuentas por pagar", "icono": "🧾",
        "para_que": "Qué se debe, a quién, cuándo vence y cuánto se ha abonado, con semáforo. Las cuentas se escriben a mano o se cargan del reporte de Siigo.",
        "quien": "Contabilidad y Tesorería. Está dentro de Contabilidad.",
        "pasos": ["Escriba la cuenta en «Nueva cuenta» o cargue el reporte de Siigo.", "Revise lo vencido (negro) y lo que está en rojo.", "Marque las cuentas para pagarlas, abonarlas o descargar el archivo del banco."],
        "funciones": [("Registrar una cuenta por pagar a mano", "Cuentas por pagar → Nueva cuenta", "Proveedor, valor, vencimiento, abono y fecha para recordarle."),
                      ("Abonar o marcar pagada una cuenta", "Cuentas por pagar → Tablero y pagos", "Marque la fila y use los botones."),
                      ("Archivo para el banco", "Cuentas por pagar → Tablero y pagos", "Marque las cuentas y abra «Archivo para el banco»."),
                      ("Días del semáforo", "Cuentas por pagar → Semáforo", "Con cuántos días se pone rojo o amarillo.")]},
    "licencias": {
        "titulo": "Licencias y cursos", "icono": "🪪",
        "para_que": "Controla el vencimiento de licencias, certificados médicos y cursos de todo el personal, de aire y de tierra.",
        "quien": "Operaciones y los líderes de cada área.",
        "pasos": ["Mire los colores: negro vencida, rojo urgente, amarillo próxima, verde vigente.", "En «Para hoy» están las personas y empresas por contactar, con WhatsApp.",
                  "Cuando se renueve, marque la fila y escriba por cuánto tiempo."],
        "funciones": [("Marcar una licencia como renovada", "Licencias y cursos → Tablero y lista", "Marque ✔ la fila, escriba la fecha y los meses."),
                      ("Registrar un curso a varias personas", "Licencias y cursos → Registrar licencia o curso", "Elija a las personas o pegue sus cédulas."),
                      ("Agregar una persona que no está en la base", "Licencias y cursos → Personas", "Queda sin acceso al sistema, solo con sus datos y contacto."),
                      ("Empresas que renuevan licencias o dictan cursos", "Licencias y cursos → Empresas que prestan el servicio", "Contacto, WhatsApp y correo."),
                      ("Vigencia de cada curso y días de aviso", "Licencias y cursos → Catálogo y avisos", "Define con cuántos días avisa el sistema.")]},
    "solicitudes": {
        "titulo": "PQRS · Mis solicitudes", "icono": "📨",
        "para_que": "Registre una petición, queja, reclamo, sugerencia o una tarea para otra área. Cada una recibe un número y usted ve en qué va.",
        "quien": "Todo el personal.",
        "pasos": ["En «Nueva PQRS» elija el tipo y el área.", "Escriba qué necesita y adjunte soportes si los tiene.", "Siga el estado y la respuesta en «Mis solicitudes»."],
        "funciones": [("Ver en qué va una solicitud", "PQRS · Mis solicitudes → Mis solicitudes", "Naranja pendiente, azul en trámite, verde resuelta, rojo rechazada."),
                      ("Responder solicitudes", "PQRS · Mis solicitudes → Atender", "Para quienes atienden: responder, asignar responsable, dar fecha y borrar las cerradas.")]},
    "compras": {
        "titulo": "Solicitar una compra", "icono": "🛒",
        "para_que": "Pida lo que necesita para trabajar y explique el motivo. La dirección administrativa la aprueba y Compras la gestiona.",
        "quien": "Todo el personal.",
        "pasos": ["En «Nueva compra» escriba qué necesita, cuánto y por qué.", "La dirección administrativa la aprueba o la rechaza con una respuesta.", "En «Mis solicitudes» ve si está en proceso y cuándo llega."],
        "funciones": [("Ver si mi compra está en proceso", "Solicitar una compra → Mis solicitudes", "Estado, entrega estimada y observaciones."),
                      ("Aprobar y gestionar compras", "Solicitar una compra → Atender", "Semáforo de lo que se vence, observaciones, entrega estimada y borrado de lo cerrado.")]},
    "buzon": {
        "titulo": "Buzón de quejas y denuncias", "icono": "🔒",
        "para_que": "Un espacio confidencial para contar algo que está mal. Si lo envía de forma anónima, el sistema no guarda su nombre, su cédula ni la hora exacta.",
        "quien": "Todo el personal. Solo lo leen las personas que Gerencia eligió.",
        "pasos": ["Cuente qué pasó. Deje encendido «Enviar de forma anónima» si lo prefiere.", "Guarde el código de seguimiento: es la única forma de volver a ver su caso.",
                  "Con el código puede ver el estado y seguir conversando sin identificarse."],
        "funciones": [("Seguir un caso", "Buzón de quejas y denuncias → Consultar con mi código", "Escriba el código BZ-… que recibió.")]},
    "directorio": {
        "titulo": "Directorio y organigrama", "icono": "📇",
        "para_que": "Encuentre a cualquier compañero por nombre, área o cargo y escríbale por WhatsApp. También muestra quién reporta a quién.",
        "quien": "Todo el personal.",
        "pasos": ["Busque por nombre, cargo o área.", "Pulse WhatsApp o mire el teléfono y el correo.", "Actualice su foto y su contacto en «Mi perfil»."],
        "funciones": [("Organigrama", "Directorio y organigrama → Organigrama", "Se arma con el líder directo de cada persona.")]},
    "okr": {
        "titulo": "Mis metas y tareas", "icono": "🎯",
        "para_que": "Objetivos (OKR), indicadores (KPI) y tareas, con gráficos, comentarios y evaluación. Usted marca lo que cumplió y su líder lo valida.",
        "quien": "Todo el personal. Los líderes crean, miden y evalúan.",
        "pasos": ["En «Lo mío» vea sus objetivos, indicadores y tareas.", "Marque «Cumplí» o «No cumplí» y deje un comentario.", "Vea su puntaje y la evaluación publicada."],
        "funciones": [("Marcar una tarea", "Mis metas y tareas → Lo mío", "Botones «Cumplí» y «No cumplí» en cada tarea."),
                      ("Crear objetivos, indicadores o tareas para una persona o un grupo", "Mis metas y tareas → Crear y asignar", "Para una persona, todo el equipo, un subequipo o las que elija."),
                      ("Armar un subequipo", "Mis metas y tareas → Crear y asignar", "En «Armar subequipos». Sus miembros ven las tareas del grupo en «Mis subequipos»."),
                      ("Registrar el resultado de un indicador", "Mis metas y tareas → Resultados y evaluación", "Escriba el resultado del mes: los gráficos se actualizan solos."),
                      ("Borrar tareas o indicadores viejos", "Mis metas y tareas → Historial", "Van a la papelera.")]},
    "equipo": {
        "titulo": "Mi equipo", "icono": "👥",
        "para_que": "Agregue personas, corrija sus datos y contacto, y defina qué puede ver, editar y borrar cada una.",
        "quien": "Directores de área y Gerencia.",
        "pasos": ["En «Agregar» cree la persona, con o sin acceso al sistema.", "En «Permisos» marque lo que puede ver, editar y borrar.", "Si olvida su clave, Gerencia la restablece en «Claves y accesos»."],
        "funciones": [("Agregar una persona", "Mi equipo → Agregar", "Con celular, WhatsApp y correo. El sistema le da una clave temporal."),
                      ("Dar permiso para ver, editar o borrar", "Mi equipo → Permisos", "Una tabla para ver y editar, y otra para borrar."),
                      ("Restablecer una clave", "Mi equipo → Claves y accesos", "Solo Gerencia o el usuario maestro.")]},
    "tablero": {
        "titulo": "Tablero ejecutivo", "icono": "📈",
        "para_que": "Cifras de la operación: galones, costo de combustible, vuelos, pasajeros y pago de tripulación. También compara meses, empleados, áreas, rutas y aviones.",
        "quien": "Gerencia y quienes tengan permiso.",
        "pasos": ["Elija el periodo y los filtros.", "En «Comparar» elija qué medir y entre qué comparar.", "Cada gráfico tiene debajo «Datos en Excel»."],
        "funciones": [("Comparar meses, empleados, rutas o aviones", "Tablero ejecutivo → Comparar", "Elija la información, qué medir y entre qué comparar.")]},
    "papelera": {
        "titulo": "Papelera", "icono": "🗑️",
        "para_que": "Todo lo que se borra queda aquí unos días y se puede recuperar. Al cumplirse el plazo se elimina solo, con sus fotos y PDF.",
        "quien": "Quien tenga permiso para borrar. Cada uno ve lo suyo; Gerencia ve todo.",
        "pasos": ["Busque lo que se borró.", "Marque ✔ y pulse «Recuperar».", "Para liberar espacio use «Borrar por fechas»."],
        "funciones": [("Recuperar algo borrado", "Papelera → En la papelera", "Márquelo y pulse «Recuperar»."),
                      ("Borrar información vieja por fechas", "Papelera → Borrar por fechas", "Descargue antes el Excel del periodo en su módulo."),
                      ("Días que dura la papelera y vaciarla", "Papelera → Días y vaciado", "Solo Gerencia.")]},
    "gerencia": {
        "titulo": "Gerencia y configuración", "icono": "🏛️",
        "para_que": "Configuración del sistema, revisión de errores, desempeño, uso de la IA, consolidados e historial de cambios.",
        "quien": "Gerencia.",
        "pasos": ["En «Configuración» cree usuarios, encienda módulos y ajuste valores.", "En «Revisión general» busque errores y faltantes.", "En «Configuración → Sistema y copias» descargue una copia de seguridad."],
        "funciones": [("Historial de cambios (bitácora)", "Gerencia y configuración → Historial de cambios", "Encenderlo, apagarlo, borrarlo por fechas y recuperarlo."),
                      ("Encender o apagar módulos", "Gerencia y configuración → Configuración → Módulos encendidos", "Un módulo apagado no aparece en el menú, pero conserva sus datos."),
                      ("Cuánto se usa la IA", "Gerencia y configuración → Uso de la IA", "Cantidad de usos por área y por persona."),
                      ("Borrar consolidados diarios, mensuales o anuales", "Gerencia y configuración → Cierres y consolidados", "Abra «Consolidados guardados (ver y borrar)»."),
                      ("Copias de seguridad", "Gerencia y configuración → Configuración → Sistema y copias", "Descargue la base completa o active la copia externa.")]},
    "oma": {
        "titulo": "OMA · Mantenimiento", "icono": "🔧",
        "para_que": "Reportes de mantenimiento, horas y ciclos de los aviones y sus documentos.",
        "quien": "Mantenimiento.", "pasos": ["Revise los reportes abiertos.", "Actualice horas y ciclos.", "Controle los documentos del avión."], "funciones": []},
    "cuenta": {
        "titulo": "Mi perfil", "icono": "👤",
        "para_que": "Cambie su foto, su contacto, su contraseña y el color de la aplicación (claro u oscuro).",
        "quien": "Todo el personal.",
        "pasos": ["Suba su foto y escriba su WhatsApp.", "Decida si sus compañeros pueden ver su contacto.", "Elija modo claro u oscuro."],
        "funciones": [("Modo oscuro", "Mi perfil", "Cambia los colores para descansar la vista. Cada persona elige el suyo."),
                      ("Cambiar mi contraseña", "Mi perfil", "Mínimo 10 caracteres con mayúscula, minúscula, número y símbolo.")]},
    "ayuda": {
        "titulo": "Ayuda y MIA", "icono": "💬",
        "para_que": "Explica cada módulo. MIA, la luna de abajo a la derecha, le dice dónde está cada cosa y a qué líder acudir.",
        "quien": "Todo el personal.", "pasos": ["Pulse la luna y escriba su pregunta.", "O abra el módulo que quiere entender.", "Si no encuentra la respuesta, cree una PQRS."],
        "funciones": [("Preguntarle a MIA", "Ayuda y MIA → Preguntarle a MIA", "Solo resuelve dudas del sistema: no ve datos, pagos ni información de personas.")]},
}

# Palabras técnicas que no se pueden cambiar porque así vienen en los formatos oficiales
GLOSARIO = {
    "Tripadi": "Tripulante de la empresa que viaja como pasajero. No paga y se resta del total de pasajeros.",
    "NIBRA": "Niños en brazos (bebés). El manifiesto los cuenta aparte.",
    "NIMED": "Niños que ocupan silla.",
    "Exentos por tránsitos": "Pasajeros que continúan en el avión hacia otro destino y no pagan tasa.",
    "POD": "Compartimiento de carga externo, debajo del avión.",
    "Bodega ppal": "Bodega principal de carga del avión.",
    "MO-A3-013": "Código del formato del archivo que se envía a la Aerocivil.",
    "UTC": "Hora mundial. Es la hora de Colombia más 5 horas.",
    "Chárter": "Vuelo contratado. Su número es igual al número de la matrícula del avión.",
    "Horas bloque": "Tiempo total: desde que el avión se mueve hasta que se detiene.",
    "Horas vuelo": "Tiempo en el aire: del despegue al aterrizaje.",
}

ERRORES = {
    "Matrícula sin modelo": "Vaya a Operaciones → Bases de datos → Aviones y elija el modelo del avión.",
    "El número de vuelo no está en el catálogo": "Corrija el número en la tabla o agregue el vuelo en Operaciones → Bases de datos → Catálogo de vuelos.",
    "Falta el manifiesto de vuelo": "Suba el manifiesto en «Subir documentos de vuelo». Los pasajeros y la carga salen de ahí.",
    "Ruta sin tiempo fijo": "Escriba el tiempo manual del vuelo en Contabilidad → Pago de pilotos, o agregue la ruta en Contabilidad → Tiempos por ruta.",
    "El recibo ya está registrado": "Ese número de recibo ya existe para ese avión. Búsquelo en Contabilidad → Combustible.",
}

CONFIRMACION = "Revisé estos datos contra el documento y están correctos"


def titulo(clave: str) -> str:
    """'operaciones' → '🛫 Operaciones' (así aparece en el menú)."""
    m = MODULOS[clave]
    return f"{m['icono']} {m['titulo']}"


def texto_ayuda(claves: list[str]) -> str:
    """Ayuda en texto corrido: completa para los módulos que la persona usa y, de los demás, solo para qué sirven. Es lo único que recibe MIA."""
    partes = []
    for k, m in MODULOS.items():
        if k not in claves:
            partes.append(f"## {m['titulo']} (la persona NO tiene permiso: debe pedirlo a su líder)\n{m['para_que']} Quién lo usa: {m['quien']}")
            continue
        partes.append(f"## {m['titulo']}\n{m['para_que']}\nQuién lo usa: {m['quien']}\nPasos: " + " | ".join(m["pasos"]))
        partes += [f"- {n}. Dónde: {d}. {t}" for n, d, t in m["funciones"]]
    partes.append("## Palabras técnicas\n" + "\n".join(f"- {k}: {v}" for k, v in GLOSARIO.items()))
    partes.append("## Mensajes de error\n" + "\n".join(f"- {k}: {v}" for k, v in ERRORES.items()))
    return "\n".join(partes)
