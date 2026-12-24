# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Ayuda (mod_ayuda.py)

Para qué sirve: la guía de cada módulo con palabras sencillas y la conversación con MIA. Los textos están en textos.py y MIA en mia.py.
"""
from __future__ import annotations

import streamlit as st

import mia as MIA
import rules_engine as R
import textos as TX
import ui_styles as U


def modulo_ayuda(u):
    """Pestañas: preguntarle a MIA y guía por módulo (solo los que la persona puede usar)."""
    U.encabezado("ayuda")
    t1, t2 = st.tabs(["💬 Preguntarle a MIA", "📘 Guía de cada módulo"])
    with t1:
        st.caption("MIA solo resuelve dudas del sistema. No ve pagos, cédulas ni cifras, y nadie ve con su nombre lo que usted le pregunta.")
        MIA.en_pagina(u)
    with t2:
        _guia([k for k in MIA.modulos_visibles(u) if k != "ayuda"])


def _guia(claves):
    """Módulos con sus pasos y funciones, y las palabras técnicas."""
    buscar = R.sin_tildes(st.text_input("🔎 Buscar en la guía", key="ay_bus", placeholder="Ej.: excel, licencia, papelera")).lower()
    vistos = 0
    for k in claves:
        m = TX.MODULOS[k]
        todo = " ".join([m["titulo"], m["para_que"], *m["pasos"], *(" ".join(f) for f in m["funciones"])])
        if buscar and buscar not in R.sin_tildes(todo).lower():
            continue
        vistos += 1
        with st.expander(f"{m['icono']} {m['titulo']}", expanded=bool(buscar) and vistos == 1):
            st.write(m["para_que"])
            st.caption("Lo usa: " + m["quien"])
            st.markdown("\n".join(f"{i}. {p}" for i, p in enumerate(m["pasos"], 1)))
            if m["funciones"]:
                st.markdown("\n".join(f"- **{n}** → *{d}*. {q}" for n, d, q in m["funciones"]))
    if not vistos:
        st.caption("Nada con esa palabra. Pruebe con otra o pregúntele a MIA.")
    with st.expander("📖 Palabras técnicas"):
        st.markdown("\n".join(f"- **{k}**: {v}" for k, v in TX.GLOSARIO.items()))
    with st.expander("⚠️ Mensajes de error y cómo resolverlos"):
        st.markdown("\n".join(f"- **{k}**: {v}" for k, v in TX.ERRORES.items()))
