# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Identidad visual y componentes de interfaz (ui_styles.py)

Azul marino #0B1D33 · Azul del logo #222F5E · Azul #356B9A · Dorado #C9A96E/#F4B41A · Manrope (títulos) y DM Sans (texto).

Reglas de contraste (versión 4):
  * Tema claro forzado (config.toml base = "light"): el modo oscuro del sistema operativo ya no invierte textos.
  * Todo bloque que define un fondo define también su color de texto (fondo claro → texto oscuro; fondo oscuro → texto claro).
  * La barra lateral oscura solo aclara sus textos; los campos de entrada conservan texto oscuro sobre blanco.
Gráficos: paleta categórica corporativa validada (separación para daltonismo y contraste) en orden fijo.
"""
from __future__ import annotations

import base64
from functools import lru_cache
from html import escape
from pathlib import Path
from textwrap import dedent

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import textos as TX

# ------------------------------------------------------------
# Tokens de color
# ------------------------------------------------------------
NAVY, NAVY2, LOGO_NAVY, BLUE, SKY = "#0B1D33", "#10243A", "#222F5E", "#356B9A", "#7FA9CF"
GOLD, AMBER = "#C9A96E", "#F4B41A"
INK, MUTED, BG, LINE = "#14243A", "#4E5E73", "#F3F6FA", "#DCE4EE"
OK, WARN, BAD = "#1D7F52", "#A86A00", "#B3362B"          # tintas de estado (texto: contraste ≥ 4.5:1 sobre blanco)
OK_BG, WARN_BG, BAD_BG, INFO_BG = "#E3F3EA", "#FFF1D6", "#FBE4E1", "#E5EEFA"
# Paleta categórica (orden fijo, validada: ΔE CVD adyacente ≥ 8.9, ΔE normal ≥ 25). Azul corporativo y dorado Moon primero.
PALETA = ["#2F6FD8", "#E9A21B", "#0E9E8E", "#E4572E", "#7B4FD6", "#3A9D3E", "#C7417E", "#5AB0E8"]
SERIE = PALETA[0]                                   # una sola serie = un solo tono (nunca color por valor)
RAMPA = ["#86A8E2", "#5F8EDC", "#2F6FD8", "#2152AE", "#163A7C"]   # secuencial (claro → oscuro)
ESCALA = [[i / (len(RAMPA) - 1), c] for i, c in enumerate(RAMPA)]
ESTADO_GRAF = {"VERDE": "#2E9E57", "AMARILLO": "#E9A21B", "ROJO": "#D64545", "GRIS": "#9AA8B8"}
AMARILLO_DUDA = "#FFF0B8"
AMARILLO_MANUAL = "#FFF8E1"
PLOT_CFG = {"displaylogo": False, "modeBarButtonsToRemove": ["lasso2d", "select2d", "autoScale2d"]}
ASSETS = Path(__file__).resolve().parent / "assets"

_CSS = """
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:opsz,wght@9..40,400;9..40,500;9..40,600;9..40,700&family=Manrope:wght@600;700;800&display=swap');
:root { --navy: __PRIM__; --ink: __INK__; --muted: __MUTED__; --gold: __GOLD__; --amber: __AMBER__; --line: __LINE__; }
html, body, .stApp, .stMarkdown, p, label, input, textarea, button, [data-testid="stSidebar"] { font-family: 'DM Sans', sans-serif; }
.stApp { background: __BG__; color: __INK__; }
#MainMenu, footer { visibility: hidden; }
header[data-testid="stHeader"] { background: transparent; }
.block-container { padding-top: 1.6rem; max-width: 1400px; }
h1, h2, h3, h4, h5 { font-family: 'Manrope', sans-serif !important; color: __TITULO__; letter-spacing: -.4px; }
[data-testid="stMain"] [data-testid="stMarkdownContainer"] p, [data-testid="stMain"] [data-testid="stMarkdownContainer"] li { color: __INK__; }
[data-testid="stMain"] [data-testid="stCaptionContainer"], [data-testid="stMain"] .stCaption { color: __MUTED__ !important; }
/* Streamlit pinta los captions con opacity .6: el texto gris quedaba ilegible (≈2.6:1). Opacidad plena → 6.4:1 */
[data-testid="stCaptionContainer"] { opacity: 1 !important; }
a { color: __ENLACE__; }

/* ---------------- Barra lateral (blanca en modo claro, oscura en modo oscuro) ---------------- */
[data-testid="stSidebar"] { background: __SIDE__; border-right: 1px solid __LINE__; }
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"], [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p,
[data-testid="stSidebar"] label, [data-testid="stSidebar"] label p, [data-testid="stSidebar"] small { color: __INK__ !important; }
[data-testid="stSidebar"] hr { border-color: __LINE__; margin: .6rem 0; }
[data-testid="stSidebar"] [role="radiogroup"] { gap: 1px; }
[data-testid="stSidebar"] [role="radiogroup"] label { padding: 7px 12px; border-radius: 10px; margin: 0; width: 100%;
  border-left: 3px solid transparent; transition: background .15s ease; }
[data-testid="stSidebar"] [role="radiogroup"] label:hover { background: __SUAVE__; }
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) { background: __SELEC__; border-left-color: __AMBER__; }
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) p { color: __TITULO__ !important; font-weight: 700; }
[data-testid="stSidebar"] [data-testid="stRadioOption"] > div > div:first-child:not([data-testid]) { display: none; }
[data-testid="stSidebarCollapseButton"] span, [data-testid="stSidebarHeader"] [data-testid="stIconMaterial"],
[data-testid="stExpandSidebarButton"] span, [data-testid="stSidebarCollapsedControl"] span { color: __TITULO__ !important; }
.side-logo { text-align: center; margin: -6px 0 6px 0; padding: 6px 8px 2px 8px; }
.side-logo img { width: 100%; max-width: 160px; }
.side-user { background: __SUAVE__; border: 1px solid __LINE__; border-radius: 14px; padding: 10px 12px;
  font-size: 13px; line-height: 1.45; color: __INK__; }
.side-user b { color: __TITULO__; font-weight: 700; }
.side-user .r { color: __MUTED__; font-size: 12px; }
.side-stat { font-size: 12px; color: __MUTED__; margin: 3px 0; }
.side-maestro { background: __WARN_BG__; border: 1px solid #D9A93A; color: __WARN_TX__; border-radius: 10px;
  padding: 6px 10px; font-size: 12px; font-weight: 700; margin-top: 8px; }

/* ---------------- Encabezado de página ---------------- */
.page-head { display: flex; align-items: center; gap: 14px; margin: 0 0 14px 0; }
.page-head .ico { width: 46px; height: 46px; border-radius: 14px; background: linear-gradient(140deg, #0B1D33, #1C4C80); color: #FFFFFF;
  display: flex; align-items: center; justify-content: center; font-size: 22px; box-shadow: 0 8px 18px rgba(11,29,51,.18); flex: none; }
.page-title { color: __TITULO__; font-family: 'Manrope', sans-serif; font-weight: 800; font-size: clamp(24px, 2.6vw, 32px);
  letter-spacing: -1px; line-height: 1.1; margin: 0; }
.page-sub { color: __MUTED__; font-size: 13.5px; margin-top: 3px; }
.section-heading { color: __TITULO__; font-family: 'Manrope', sans-serif; font-size: 17px; font-weight: 800; letter-spacing: -.3px;
  margin: 22px 0 2px 0; display: flex; align-items: center; gap: 8px; }
.section-heading:before { content: ""; width: 4px; height: 18px; border-radius: 3px; background: linear-gradient(180deg, __AMBER__, __GOLD__); }
.section-sub { color: __MUTED__; font-size: 13px; margin: 0 0 10px 12px; }

/* ---------------- Bienvenida ---------------- */
.hero-panel { position: relative; overflow: hidden; border-radius: 20px; padding: 24px 28px; margin: 4px 0 18px 0; color: __INK__;
  background: __SUAVE__; border: 1px solid __LINE__; border-left: 5px solid __AMBER__; }
.hero-tag { display: inline-block; background: __WARN_BG__; color: __WARN_TX__; border: 1px solid #D9A93A;
  border-radius: 999px; padding: 3px 12px; font-size: 12px; font-weight: 700; margin-bottom: 10px; }
.hero-title { color: __TITULO__; font-family: 'Manrope', sans-serif; font-size: 24px; font-weight: 800; letter-spacing: -.6px; }
.hero-copy { color: __MUTED__; font-size: 14px; margin-top: 6px; line-height: 1.6; }
.hero-mark { position: absolute; right: 26px; top: 50%; transform: translateY(-50%); height: 78%; pointer-events: none; }
.hero-title, .hero-copy { max-width: min(640px, 62%); }
@media (max-width: 900px) { .hero-title, .hero-copy { max-width: 100%; } .hero-mark { display: none; } }

/* ---------------- ¿Para qué sirve? ---------------- */
.sirve { background: __INFO_BG__; border: 1px solid __INFO_LN__; border-radius: 14px; padding: 11px 16px; margin: 0 0 14px 0;
  color: __INK__; font-size: 14px; line-height: 1.55; }
.sirve b { color: __TITULO__; }
.sirve .q { color: __MUTED__; font-size: 12.5px; }
.guia { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; }
.guia .p { background: __CARD__; border: 1px solid __LINE__; border-radius: 14px; padding: 12px 14px; color: __INK__; font-size: 13.5px; }
.guia .p b { display: inline-flex; width: 24px; height: 24px; border-radius: 50%; background: __PRIM__; color: #FFFFFF; font-size: 12px;
  align-items: center; justify-content: center; margin-right: 8px; }

/* ---------------- Directorio, solicitudes y avisos ---------------- */
.gente { display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 12px; margin: 8px 0 14px 0; }
.ficha { background: __CARD__; border: 1px solid __LINE__; border-radius: 16px; padding: 14px; color: __INK__; display: flex; gap: 12px; }
.ficha img, .ficha .ini { width: 58px; height: 58px; border-radius: 50%; object-fit: cover; flex: none; }
.ficha .ini { background: __PRIM__; color: #FFFFFF; display: flex; align-items: center; justify-content: center; font-weight: 800; font-size: 19px; }
.ficha .n { font-family: 'Manrope', sans-serif; font-weight: 800; color: __TITULO__; font-size: 15px; line-height: 1.25; }
.ficha .c { color: __MUTED__; font-size: 12.5px; }
.ficha a { display: inline-block; font-size: 12.5px; font-weight: 700; margin: 7px 10px 0 0; text-decoration: none; }
.aviso { display: flex; gap: 10px; align-items: flex-start; background: __CARD__; border: 1px solid __LINE__; border-left: 4px solid __AMBER__;
  border-radius: 12px; padding: 10px 14px; margin-bottom: 8px; color: __INK__; font-size: 14px; }
.aviso.rojo { border-left-color: #D64545; } .aviso.azul { border-left-color: #2F6FD8; }
.barra-l { margin: 9px 0; font-size: 13px; color: __INK__; }
.barra-l .f { display: flex; justify-content: space-between; gap: 10px; } .barra-l .f span:last-child { font-variant-numeric: tabular-nums; }

/* ---------------- Tarjetas KPI (fondo blanco → texto oscuro) ---------------- */
.metric-card { position: relative; background: __CARD__; color: __INK__; border: 1px solid __LINE__; border-radius: 16px;
  padding: 15px 17px 14px 17px; margin-bottom: 12px; min-height: 100px; container-type: inline-size; box-shadow: 0 2px 10px rgba(11,29,51,.05); overflow: hidden; }
.metric-card:before { content: ""; position: absolute; left: 0; top: 0; right: 0; height: 3px; background: linear-gradient(90deg, #2F6FD8, #7FA9CF); }
.metric-card.alerta:before { background: linear-gradient(90deg, __AMBER__, #FFD978); }
.metric-card.bien:before { background: linear-gradient(90deg, #2E9E57, #8FD3A8); }
.metric-card.mal:before { background: linear-gradient(90deg, #D64545, #F0A39A); }
.metric-card.oro:before { background: linear-gradient(90deg, __GOLD__, __AMBER__); }
.metric-label { color: __MUTED__; font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: .5px; }
.metric-value { color: __TITULO__; font-family: 'Manrope', sans-serif; font-size: 25px; font-weight: 800; margin-top: 6px; line-height: 1.15; white-space: nowrap; }
.kpi-delta { display: inline-block; margin-top: 7px; font-size: 12px; font-weight: 700; color: __ENLACE__; }
.kpi-delta.neg { color: __BAD__; }
.kpi-note { margin-top: 5px; font-size: 12px; color: __MUTED__; }

/* ---------------- Stepper ---------------- */
.stepper { display: flex; gap: 8px; margin: 0 0 14px 0; flex-wrap: wrap; }
.step { padding: 6px 14px; border-radius: 999px; background: __SUAVE__; color: __MUTED__; font-size: 13px; font-weight: 700; }
.step.on { background: __PRIM__; color: #FFFFFF; }
.step.done { background: __OK_BG__; color: __OK__; }

/* ---------------- Confirmación ---------------- */
@keyframes pop { 0% { transform: scale(.6); opacity: 0; } 70% { transform: scale(1.08); } 100% { transform: scale(1); opacity: 1; } }
.ok-card { display: flex; gap: 16px; align-items: center; background: __CARD__; color: __INK__; border: 1px solid #CFE8DC;
  border-left: 5px solid __OK__; border-radius: 14px; padding: 18px 20px; margin: 8px 0 16px 0; }
.ok-icon { width: 44px; height: 44px; border-radius: 50%; background: __OK__; color: #FFFFFF; display: flex; align-items: center;
  justify-content: center; font-size: 22px; font-weight: 800; animation: pop .5s ease-out; flex: none; }
.ok-title { color: __TITULO__; font-family: 'Manrope', sans-serif; font-size: 17px; font-weight: 800; }
.ok-copy { color: __MUTED__; font-size: 14px; margin-top: 2px; word-break: break-word; }

/* ---------------- Cláusula, pendientes y chips (cada fondo con su tinta) ---------------- */
.clausula { background: __SUAVE__; border: 1px solid __LINE__; border-left: 4px solid __GOLD__; border-radius: 12px;
  padding: 10px 14px; margin: 8px 0 6px 0; font-size: 13px; color: __INK__; }
.clausula b { color: __TITULO__; }
.manual { background: __AMARILLO_MANUAL__; border: 1px dashed #D9A93A; border-radius: 10px; padding: 8px 12px; font-size: 13px;
  color: __WARN_TX__; margin: 6px 0; }
.dudoso { background: __AMARILLO_DUDA__; border: 1px solid #E2BE3E; border-radius: 10px; padding: 8px 12px; font-size: 13px;
  color: __WARN_TX__; margin: 6px 0; }
.chip { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; margin: 0 4px 4px 0;
  border: 1px solid transparent; }
.chip.ok { background: __OK_BG__; color: __OK__; border-color: #BFE3CE; }
.chip.warn { background: __WARN_BG__; color: __WARN_TX__; border-color: #F2D394; }
.chip.bad { background: __BAD_BG__; color: __BAD__; border-color: #F1C0B9; }
.chip.info { background: __INFO_BG__; color: __ENLACE__; border-color: #C9DAF2; }
.chip.navy { background: __PRIM__; color: #FFFFFF; }
.chip.gold { background: __WARN_BG__; color: __WARN_TX__; border-color: #F0D58A; }

/* ---------------- Vacío ---------------- */
.vacio { text-align: center; padding: 30px 20px; background: __CARD__; color: __MUTED__; border: 1px dashed __LINE2__; border-radius: 16px; }
.vacio b { display: block; color: __TITULO__; font-family: 'Manrope', sans-serif; font-size: 16px; margin: 6px 0 4px 0; }
.vacio .ico { font-size: 30px; }

/* ---------------- Norte estratégico ---------------- */
.norte-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 14px; margin: 6px 0 16px 0; }
.norte-card { background: __CARD__; color: __INK__; border: 1px solid __LINE__; border-radius: 18px; padding: 18px 18px 16px 20px;
  position: relative; overflow: hidden; box-shadow: 0 2px 10px rgba(11,29,51,.04); }
.norte-card:before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 5px; background: linear-gradient(180deg, __AMBER__, __GOLD__); }
.norte-card.navy { background: linear-gradient(135deg, #0B1D33, #1B4A78); border: none; color: #FFFFFF; }
.norte-card.navy .norte-t { color: #FFFFFF; }
.norte-card.navy .norte-k { color: #FFD978; }
.norte-k { font-family: 'Manrope', sans-serif; color: __WARN_TX__; font-weight: 800; font-size: 12px; letter-spacing: 1.4px; text-transform: uppercase; }
.norte-t { color: __TITULO__; font-family: 'Manrope', sans-serif; font-size: 17px; font-weight: 700; line-height: 1.4; margin-top: 8px; }
.valores { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.valor { background: __WARN_BG__; color: __WARN_TX__; border-radius: 999px; padding: 5px 12px; font-weight: 700; font-size: 13px; }

/* ---------------- Diagrama de gobernanza ---------------- */
.flujo { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 14px; margin: 8px 0 10px 0; }
@media (max-width: 1250px) { .flujo { grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); } }
.paso { position: relative; background: __CARD__; color: __INK__; border: 1px solid __LINE__; border-top: 3px solid #2F6FD8;
  border-radius: 14px; padding: 12px 12px; }
.paso:not(:last-child):after { content: "›"; position: absolute; right: -12px; top: 38%; color: __GOLD__; font-size: 22px; font-weight: 800; }
@media (max-width: 1250px) { .paso:after { display: none; } }
.paso .n { display: inline-flex; width: 24px; height: 24px; border-radius: 50%; background: __PRIM__; color: #FFFFFF; font-size: 12px;
  font-weight: 800; align-items: center; justify-content: center; margin-right: 6px; }
.paso .t { font-family: 'Manrope', sans-serif; font-weight: 800; color: __TITULO__; font-size: 14px; }
.paso .d { color: __MUTED__; font-size: 12.5px; margin-top: 6px; line-height: 1.45; }
.cimiento { background: linear-gradient(90deg, #0B1D33, #1B4A78); color: #E9EFF7; border-radius: 14px; padding: 12px 16px; font-size: 13px; margin-top: 4px; }
.cimiento b { color: #FFD978; }

/* ---------------- Accesos rápidos e indicadores personales ---------------- */
.accesos { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin: 6px 0 14px 0; }
.acceso { background: __CARD__; color: __INK__; border: 1px solid __LINE__; border-radius: 16px; padding: 14px 16px; }
.acceso .i { font-size: 22px; } .acceso .t { font-family: 'Manrope', sans-serif; font-weight: 800; color: __TITULO__; margin-top: 4px; }
.acceso .d { color: __MUTED__; font-size: 12.5px; margin-top: 2px; }

/* ---------------- Flota ---------------- */
.flota { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; margin: 6px 0 14px 0; }
.avion { background: __CARD__; color: __INK__; border: 1px solid __LINE__; border-radius: 16px; padding: 14px 16px; display: flex; gap: 12px; align-items: center; }
.avion svg { flex: none; }
.avion .m { font-family: 'Manrope', sans-serif; font-weight: 800; color: __TITULO__; font-size: 16px; }
.avion .s { color: __MUTED__; font-size: 12.5px; }
.sem { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; vertical-align: middle; }

/* ---------------- OKR / desempeño ---------------- */
.barra { background: __LINE__; border-radius: 999px; height: 9px; overflow: hidden; margin: 4px 0 2px 0; }
.barra > span { display: block; height: 100%; border-radius: 999px; }
.okr-card { background: __CARD__; color: __INK__; border: 1px solid __LINE__; border-radius: 16px; padding: 14px 16px; margin-bottom: 10px; }
.okr-card .t { font-family: 'Manrope', sans-serif; font-weight: 800; color: __TITULO__; font-size: 15.5px; }
.okr-card .d { color: __MUTED__; font-size: 12.5px; margin: 2px 0 6px 0; }
.okr-kr { display: grid; grid-template-columns: 1fr 120px; gap: 10px; align-items: center; font-size: 13px; color: __INK__; margin-top: 6px; }
.okr-kr .v { text-align: right; color: __MUTED__; font-size: 12px; }
.persona { display: flex; gap: 14px; align-items: center; background: __CARD__; color: __INK__; border: 1px solid __LINE__;
  border-radius: 18px; padding: 14px 18px; margin-bottom: 12px; }
.persona .n { font-family: 'Manrope', sans-serif; font-weight: 800; color: __TITULO__; font-size: 17px; }
.persona .c { color: __MUTED__; font-size: 13px; }

/* ---------------- Login ---------------- */
.login-panel { background: linear-gradient(150deg, #0B1D33 0%, #10243A 55%, #1B4A78 100%); border-radius: 24px; padding: 30px 32px;
  color: #FFFFFF; min-height: 460px; position: relative; overflow: hidden; box-shadow: 0 18px 40px rgba(11,29,51,.22); }
.login-panel .lt { font-family: 'Manrope', sans-serif; font-size: 28px; font-weight: 800; letter-spacing: -.8px; margin-top: 14px; color: #FFFFFF; }
.login-panel .lc { color: #D3DEEA; font-size: 14px; line-height: 1.6; margin-top: 8px; max-width: 440px; }
.login-logo img { width: 230px; max-width: 70%; filter: drop-shadow(0 10px 22px rgba(0,0,0,.30)); }
.login-avion { position: absolute; right: -10px; bottom: -10px; opacity: .9; }
.login-pie { position: absolute; left: 32px; bottom: 22px; color: #AFC0D3; font-size: 12px; }

/* ---------------- Controles ---------------- */
.stTabs [data-baseweb="tab-list"] { gap: 4px; border-bottom: 1px solid __LINE__; flex-wrap: wrap; }
.stTabs [data-baseweb="tab"] { height: 44px; padding: 0 14px; border-radius: 12px 12px 0 0; font-weight: 700; color: __MUTED__; }
.stTabs [aria-selected="true"] { color: __TITULO__; background: __CARD__; }
[data-testid="stButtonGroup"], [data-testid="stButtonGroup"] [role="radiogroup"] { flex-wrap: wrap; row-gap: 6px; }
button[data-variant="segmented_control"] { background: __CARD__; color: __INK__; border-color: __LINE__; }
button[data-variant="segmented_control"] p { color: __INK__; font-weight: 600; }
button[data-variant="segmented_control"][aria-checked="true"] { background: __PRIM__ !important; border-color: __PRIM__ !important; }
button[data-variant="segmented_control"][aria-checked="true"] p, button[data-variant="segmented_control"][aria-checked="true"] span {
  color: #FFFFFF !important; }
button[data-variant="segmented_control"]:hover p { color: __ENLACE__; }
button[data-variant="segmented_control"][aria-checked="true"]:hover p { color: #FFFFFF !important; }
.stButton > button, .stDownloadButton > button, [data-testid="stFormSubmitButton"] > button {
  border-radius: 12px; font-weight: 700; transition: transform .2s ease, box-shadow .2s ease; }
.stButton > button:hover:enabled, .stDownloadButton > button:hover:enabled { transform: translateY(-1px); box-shadow: 0 6px 14px rgba(11,29,51,.14); }
button[kind="primary"], button[data-testid="stBaseButton-primary"], button[data-testid="stBaseButton-primaryFormSubmit"] {
  background: __PRIM__ !important; border-color: __PRIM__ !important; color: #FFFFFF !important; }
button[kind="primary"] p, button[data-testid="stBaseButton-primary"] p, button[data-testid="stBaseButton-primaryFormSubmit"] p { color: #FFFFFF !important; }
button[kind="primary"]:hover, button[data-testid="stBaseButton-primary"]:hover { background: __PRIM2__ !important; }
/* Deshabilitado: se distingue por fondo gris y cursor, no por transparencia (el texto debe seguir legible) */
button:disabled, button:disabled:hover { opacity: 1 !important; background: __SUAVE__ !important; color: __MUTED__ !important;
  border-color: __LINE__ !important; box-shadow: none !important; cursor: not-allowed; }
button:disabled p, button:disabled span { color: __MUTED__ !important; }
.stFileUploader label, .stTextInput label, .stNumberInput label, .stSelectbox label, .stDateInput label, .stTextArea label,
.stMultiSelect label, .stSlider label { color: __TITULO__ !important; font-weight: 700 !important; font-size: 13.5px !important; }
[data-testid="stFileUploaderDropzone"] { background: __CARD__ !important; border: 2px dashed __LINE2__ !important; border-radius: 16px !important; }
[data-testid="stFileUploaderDropzone"]:hover { border-color: #2F6FD8 !important; }
/* Contenedores con borde: Streamlit ≥1.50 ya no usa BorderWrapper; el radio no afecta bloques sin borde */
[data-testid="stVerticalBlockBorderWrapper"],
[data-testid="stLayoutWrapper"] > [data-testid="stVerticalBlock"] { border-radius: 16px; }
[data-testid="stExpander"] details { border-radius: 14px; background: __CARD__; }
[data-testid="stExpander"] summary p { color: __TITULO__; font-weight: 700; }
/* La cláusula de responsabilidad debe leerse completa (sin cortar con …) */
.stCheckbox label, .stCheckbox label p, .stCheckbox [data-testid="stMarkdownContainer"] p,
.stCheckbox [data-testid="stWidgetLabel"] { white-space: normal !important; overflow: visible !important;
  text-overflow: clip !important; line-height: 1.45; }
.stButton > button:not([kind="primary"]), .stDownloadButton > button:not([kind="primary"]) { background: __CARD__; color: __INK__; border-color: __LINE2__; }
.stButton > button:not([kind="primary"]) p, .stDownloadButton > button:not([kind="primary"]) p { color: __INK__; }
[data-testid="stSlider"] [data-rac] [data-testid="stMarkdownContainer"] p { color: __TITULO__ !important; font-weight: 700; }
[data-testid="stSlider"] [data-testid="stSliderThumbValue"], [data-testid="stSlider"] [data-rac] [data-testid="stMarkdownContainer"] { background: transparent !important; }
/* El botón de subir archivos viene en inglés */
[data-testid="stFileUploaderDropzone"] button[data-testid="stBaseButton-secondary"] span > span:last-child:not([data-testid]) { font-size: 0 !important; }
[data-testid="stFileUploaderDropzone"] button[data-testid="stBaseButton-secondary"] span > span:last-child:not([data-testid]):after { content: "Elegir archivos"; font-size: 14px !important; }
[class*="st-key-dlg_"] button { background: transparent !important; border: none !important; min-height: 0; padding: 0 6px; }
[class*="st-key-dlg_"] button p { color: __MUTED__ !important; font-size: 12px; font-weight: 600; }
[class*="st-key-dlg_"] button:hover p { color: __ENLACE__ !important; }

/* ---------------- MIA: botón flotante con forma de luna, en todas las pantallas ---------------- */
.st-key-mia_flotante { position: fixed; right: 26px; bottom: 26px; width: auto !important; z-index: 999; }
.st-key-mia_flotante [data-testid="stPopover"] > button, .st-key-mia_flotante [data-testid="stPopoverButton"] {
  position: relative; width: 70px; height: 70px; min-height: 70px; padding: 0; border-radius: 50% !important; border: none !important; overflow: hidden;
  background: radial-gradient(circle at 66% 40%, #12294A 0 44%, rgba(18,41,74,0) 45.5%), radial-gradient(circle at 22% 60%, #FFF3CF 0%, #F7D274 45%, #E0A62F 100%) !important;
  box-shadow: 0 8px 22px rgba(11,29,51,.36), 0 0 0 4px rgba(244,180,26,.22); }
.st-key-mia_flotante [data-testid="stPopover"] > button:before, .st-key-mia_flotante [data-testid="stPopoverButton"]:before {
  content: ""; position: absolute; inset: 0; border-radius: 50%; background:
  radial-gradient(circle at 14% 52%, rgba(150,100,10,.28) 0 4px, transparent 5px), radial-gradient(circle at 30% 82%, rgba(150,100,10,.24) 0 5px, transparent 6px),
  radial-gradient(circle at 62% 92%, rgba(150,100,10,.20) 0 3px, transparent 4px), radial-gradient(circle at 84% 24%, rgba(255,255,255,.85) 0 1px, transparent 2px),
  radial-gradient(circle at 66% 14%, rgba(255,255,255,.7) 0 1px, transparent 2px); }
.st-key-mia_flotante button p { color: #FFFFFF !important; font-family: 'Manrope', sans-serif; font-weight: 800; font-size: 14px; position: relative; left: 9px; top: -5px; }
.st-key-mia_flotante button > div { justify-content: center; }
.st-key-mia_flotante button [data-testid="stIconMaterial"], .st-key-mia_flotante button svg { display: none; }
.st-key-mia_flotante button:hover { transform: scale(1.05); }
@media (max-width: 700px) { .st-key-mia_flotante { right: 14px; bottom: 14px; } }
@media print { .st-key-mia_flotante { display: none; } }
"""

# Solo en modo oscuro: los controles propios de Streamlit nacen claros; aquí se vuelven oscuros.
_CSS_OSCURO = """
.stApp, [data-testid="stMain"], [data-testid="stBottom"] > div { background: __BG__; }
[data-testid="stMarkdownContainer"], [data-testid="stText"], label, label p, [data-testid="stWidgetLabel"] p, summary, details { color: __INK__ !important; }
[data-testid="stText"] { background: transparent !important; }
[data-baseweb="input"], [data-baseweb="base-input"], [data-baseweb="textarea"], [data-baseweb="select"] > div, [data-testid="stDateInputField"],
[data-testid="stNumberInputContainer"], [data-testid="stTextInputRootElement"], [data-testid="stTextAreaRootElement"], .stDateInput > div > div,
[data-testid="stChatInput"] > div, [data-testid="stChatInput"] textarea { background: __CARD__ !important; border-color: __LINE2__ !important; color: __INK__ !important; }
input, textarea, [data-baseweb="select"] *, [data-testid="stDateInputField"] * { color: __INK__ !important; -webkit-text-fill-color: __INK__; caret-color: __INK__; }
input::placeholder, textarea::placeholder { color: __MUTED__ !important; -webkit-text-fill-color: __MUTED__; }
[data-testid="stNumberInputStepUp"], [data-testid="stNumberInputStepDown"] { background: __SUAVE__ !important; color: __INK__ !important; }
[data-baseweb="popover"] > div, [data-baseweb="popover"] ul, [data-baseweb="menu"], [data-baseweb="calendar"], [data-baseweb="calendar"] *,
[role="listbox"], [role="option"], [data-testid="stSelectboxVirtualDropdown"], [data-testid="stTooltipContent"] { background: __CARD__ !important; color: __INK__ !important; }
[role="option"]:hover, [role="option"][aria-selected="true"] { background: __SELEC__ !important; }
[data-baseweb="tag"] { background: __PRIM__ !important; } [data-baseweb="tag"] * { color: #FFFFFF !important; -webkit-text-fill-color: #FFFFFF; }
[data-testid="stExpander"] details, [data-testid="stForm"], [data-testid="stDialog"] > div > div { background: __CARD__ !important; border-color: __LINE__ !important; }
[data-testid="stExpander"] summary:hover { background: __SUAVE__ !important; }
[data-testid="stLayoutWrapper"] > [data-testid="stVerticalBlock"] { border-color: __LINE__; }
[data-testid="stAlertContainer"] { background: __SUAVE__ !important; border: 1px solid __LINE2__; } [data-testid="stAlertContainer"] * { color: __INK__ !important; }
[data-testid="stToast"] { background: __SUAVE__ !important; color: __INK__ !important; }
[data-testid="stIconMaterial"] { color: __MUTED__; }
[data-testid="stCode"] pre, code { background: __SUAVE__ !important; color: __INK__ !important; }
[data-testid="stFileUploaderDropzone"] * { color: __INK__; } [data-testid="stFileUploaderFile"] * { color: __INK__ !important; }
[data-testid="stElementToolbarButtonContainer"] { background: __SUAVE__ !important; } 
[data-testid="stChatMessage"] { background: __SUAVE__ !important; }
button[data-variant="pills"] { background: __CARD__; border-color: __LINE2__; } button[data-variant="pills"] p { color: __INK__; }
button[data-variant="segmented_control"] { border-color: __LINE2__; }
/* Listas, casillas e interruptores (componentes react-aria de Streamlit) */
.react-aria-ComboBox > [role="group"], .react-aria-DateInput, .react-aria-DatePicker > [role="group"], .react-aria-NumberField > [role="group"] {
  background: __CARD__ !important; border-color: __LINE2__ !important; }
.react-aria-ComboBox button svg, [data-testid="stDateInput"] svg, [data-testid="stSelectbox"] svg, [data-testid="stMultiSelect"] svg { color: __INK__ !important; fill: currentColor; }
[data-testid="stPopoverBody"], [data-testid="stSelectboxDropdown"], [data-testid="stMultiSelectDropdown"], [data-testid="stDateInputCalendar"], [data-testid="stDateInputPopover"],
.react-aria-Popover, .react-aria-Calendar, .react-aria-RangeCalendar, [role="dialog"] { background: __CARD__ !important; color: __INK__ !important; border-color: __LINE2__ !important; }
.react-aria-Popover *, .react-aria-Calendar *, .react-aria-RangeCalendar * { color: __INK__ !important; }
[data-testid="stDateInputCalendar"] * { color: __INK__ !important; } [data-testid="stDateInputCalendar"] button, [data-testid="stDateInputCalendar"] select { background: __CARD__ !important; }
[data-testid="stDateInputCalendar"] [data-disabled] { color: __MUTED__ !important; opacity: .55; }
[data-testid="stDateInputCalendar"] [data-selected] { background: __PRIM__ !important; color: #FFFFFF !important; }
[data-testid="stPopoverBody"] [data-testid="stForm"] { background: transparent !important; }
[data-testid="stBaseButton-secondary"], [data-testid="stBaseButton-secondaryFormSubmit"], [data-testid="stBaseLinkButton-secondary"], [data-testid="stLinkButton"] a, [data-testid="stPopover"] > button {
  background: __CARD__; border-color: __LINE2__; color: __INK__; }
[data-testid="stMarkdownContainer"] a { color: __ENLACE__ !important; }
[data-testid="stCheckbox"] label > div:first-of-type:not([data-testid]) { background-color: __LINE2__; border-color: __MUTED__ !important; }
[data-testid="stCheckbox"] label:has(input:checked) > div:first-of-type:not([data-testid]) { background-color: __PRIM2__ !important; }
[data-testid="stExpander"] summary { background: transparent !important; } [data-testid="stExpander"] details[open] > summary { background: __SUAVE__ !important; }
[data-testid="stExpanderDetails"] { border-color: __LINE__ !important; }
[data-testid="stFileUploader"] button { background: __SUAVE__ !important; border-color: __LINE2__ !important; }
[data-testid="stTabs"] [role="tab"][aria-selected="true"] { background: transparent; } .react-aria-SelectionIndicator { background: __AMBER__ !important; }
[data-testid="stTabs"] [role="tablist"], [data-testid="stTabs"] [role="tablist"]:after { border-color: __LINE__ !important; }
[data-testid="stSidebar"] { border-right-color: __LINE__ !important; } [data-testid="stSidebarResizeHandle"], [data-testid="stSidebar"] + div { border-color: __LINE__ !important; }
[data-testid="stSlider"] [data-rac][style*="left"] { background: __ENLACE__ !important; }
/* Las tablas se dibujan en un lienzo que el tema no alcanza: se invierte la luz y se conservan los tonos (ui_comun.py cambia el icono amarillo) */
[data-testid="stDataFrame"] canvas { filter: invert(.89) hue-rotate(180deg) brightness(1.15); }
[data-testid="stDataFrame"] { border-color: __LINE2__; background: __CARD__; border-radius: 8px; }
[data-testid="stGraphVizChart"], [data-testid="stGraphvizChart"] { filter: none; }
"""

TOKENS = {
    "CLARO": {"TITULO": "#0B1D33", "INK": "#14243A", "MUTED": "#4E5E73", "BG": "#FFFFFF", "CARD": "#FFFFFF", "SUAVE": "#F5F8FC",
              "LINE": "#E1E8F0", "LINE2": "#B9C7D7", "PRIM": "#0B1D33", "PRIM2": "#163C61", "SIDE": "#FFFFFF", "SELEC": "#FFF4D6",
              "ENLACE": "#1F5FBF", "OK": OK, "BAD": BAD, "WARN": WARN, "OK_BG": OK_BG, "WARN_BG": WARN_BG, "BAD_BG": BAD_BG,
              "INFO_BG": "#EFF5FE", "INFO_LN": "#CFE0F7", "WARN_TX": "#6B4A00", "AMARILLO_DUDA": AMARILLO_DUDA,
              "AMARILLO_MANUAL": AMARILLO_MANUAL, "REJILLA": "#E8EEF5"},
    "OSCURO": {"TITULO": "#F2F6FC", "INK": "#DFE7F1", "MUTED": "#A6B5C8", "BG": "#0F1722", "CARD": "#18222F", "SUAVE": "#1F2B3A",
               "LINE": "#2C3A4B", "LINE2": "#43566D", "PRIM": "#2A62C4", "PRIM2": "#3C78DE", "SIDE": "#121B27", "SELEC": "#2A3A50",
               "ENLACE": "#8FB9F5", "OK": "#7FD6A4", "BAD": "#F5A097", "WARN": "#F0C36A", "OK_BG": "#17382A", "WARN_BG": "#3A2F14",
               "BAD_BG": "#46221F", "INFO_BG": "#182A42", "INFO_LN": "#2C4669", "WARN_TX": "#F6D994", "AMARILLO_DUDA": "#4A3C10",
               "AMARILLO_MANUAL": "#3A3115", "REJILLA": "#2A3747"},
}


def tema() -> str:
    """'CLARO' u 'OSCURO': lo elige cada persona en el menú de la izquierda."""
    return "OSCURO" if st.session_state.get("_tema") == "OSCURO" else "CLARO"


def tk(nombre: str) -> str:
    """Color del tema actual. Ejemplo: tk('INK') → color del texto."""
    return TOKENS[tema()][nombre]


def inject_css():
    """Escribe los estilos en la página con los colores del tema elegido."""
    css = _CSS + (_CSS_OSCURO if tema() == "OSCURO" else "")
    fijos = {"GOLD": GOLD, "AMBER": AMBER, "NAVY2": NAVY2, "NAVY": NAVY}
    for k, v in {**TOKENS[tema()], **fijos}.items():
        css = css.replace(f"__{k}__", v)
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def html(s: str):
    """Muestra HTML propio (nunca texto de usuario sin pasar por e())."""
    st.markdown(dedent(s).strip(), unsafe_allow_html=True)


def e(s) -> str:
    """Escapa texto de usuario antes de insertarlo en HTML (previene XSS)."""
    return escape("" if s is None else str(s))


def cop(v, vacio="—") -> str:
    """12345.6 → '$ 12.346'."""
    try:
        if v is None or pd.isna(v):
            return vacio
        return f"$ {float(v):,.0f}".replace(",", ".")
    except (TypeError, ValueError):
        return vacio


def num(v, dec=0, vacio="—") -> str:
    """12345.6 → '12.346' (formato colombiano)."""
    try:
        if v is None or pd.isna(v):
            return vacio
        s = f"{float(v):,.{dec}f}"
        return s.replace(",", "X").replace(".", ",").replace("X", ".")
    except (TypeError, ValueError):
        return vacio


# ============================================================
# Logo e imágenes de marca
# ============================================================
@lru_cache(maxsize=8)
def _b64(nombre: str) -> str | None:
    """Imagen de la carpeta assets lista para HTML."""
    p = next((x for x in (ASSETS / nombre, ASSETS.parent / nombre) if x.is_file()), ASSETS / nombre)   # también sirve si quedó suelta
    return base64.b64encode(p.read_bytes()).decode() if p.is_file() else None


def logo_b64() -> str | None:
    """Logo de la compañía."""
    return _b64("logo_moon.png")


def logo_img(ancho=190, negativo=False) -> str:
    """Logo oficial. negativo=True: versión blanca y dorada para fondos oscuros (el original es azul y negro)."""
    b = _b64("logo_moon_blanco.png" if negativo else "logo_moon.png")
    if not b:
        color = "#FFFFFF" if negativo else NAVY
        return f'<div style="font-family:Manrope;font-weight:800;font-size:28px;color:{color}">Moon</div>'
    return f'<img src="data:image/png;base64,{b}" alt="Moon Aerolínea" style="width:{ancho}px;max-width:100%">'


def marca_hero() -> str:
    """Marca de agua del encabezado."""
    b = _b64("marca_moon_blanca.png" if tema() == "OSCURO" else "icono_moon.png")
    return f'<img class="hero-mark" src="data:image/png;base64,{b}" alt="">' if b else svg_ruta()


def favicon():
    """Icono de la pestaña del navegador."""
    p = next((x for x in (ASSETS / "favicon_moon.png", ASSETS.parent / "favicon_moon.png") if x.is_file()), ASSETS / "x")
    return str(p) if p.is_file() else "🌙"


def svg_avion(tam=46, color=NAVY, rot=0, acento=AMBER) -> str:
    """Silueta vista superior de un bimotor turbohélice regional (diseño propio, genérico)."""
    return f"""<svg width="{tam}" height="{tam}" viewBox="0 0 64 64" aria-hidden="true" style="transform:rotate({rot}deg)">
<path d="M32 2 C35 2 36.2 7 36.2 12 L36.2 50 C36.2 55 34.2 61 32 62 C29.8 61 27.8 55 27.8 50 L27.8 12 C27.8 7 29 2 32 2 Z" fill="{color}"/>
<path d="M27.8 24 L3 32.5 L3 36 L27.8 31.5 Z M36.2 24 L61 32.5 L61 36 L36.2 31.5 Z" fill="{color}"/>
<rect x="14.2" y="22.5" width="4.2" height="11" rx="2" fill="{color}"/><rect x="45.6" y="22.5" width="4.2" height="11" rx="2" fill="{color}"/>
<rect x="10.8" y="21.4" width="11" height="1.7" rx=".85" fill="{acento}"/><rect x="42.2" y="21.4" width="11" height="1.7" rx=".85" fill="{acento}"/>
<path d="M27.8 52 L19 57.5 L19 59.5 L27.8 57 Z M36.2 52 L45 57.5 L45 59.5 L36.2 57 Z" fill="{color}"/>
<circle cx="32" cy="9" r="1.6" fill="{acento}"/></svg>"""


def svg_ruta() -> str:
    """Dibujo de una ruta."""
    return f"""<svg class="hero-route" viewBox="0 0 420 170" preserveAspectRatio="xMaxYMid slice" aria-hidden="true">
<path d="M14 150 C 120 30, 270 8, 400 72" fill="none" stroke="{GOLD}" stroke-width="1.6" stroke-dasharray="3 7" stroke-linecap="round"/>
<circle cx="14" cy="150" r="4.5" fill="none" stroke="{GOLD}" stroke-width="1.6"/><circle cx="400" cy="72" r="5.5" fill="{AMBER}"/></svg>"""


# ============================================================
# Componentes
# ============================================================
def hero(titulo_txt, texto, etiqueta=None):
    """Franja de bienvenida."""
    tag = f'<div class="hero-tag">{e(etiqueta)}</div>' if etiqueta else ""
    html(f'<div class="hero-panel">{marca_hero()}{tag}<div class="hero-title">{e(titulo_txt)}</div>'
         f'<div class="hero-copy">{e(texto)}</div></div>')


def page_title(t, sub=None, icono=None):
    """Título de la pantalla con su icono."""
    ico = f'<div class="ico">{e(icono)}</div>' if icono else ""
    s = f'<div class="page-sub">{e(sub)}</div>' if sub else ""
    html(f'<div class="page-head">{ico}<div><h1 class="page-title">{e(t)}</h1>{s}</div></div>')


def para_que_sirve(clave: str):
    """Cuadro «¿Para qué sirve?» de un módulo, con el texto de textos.py."""
    m = TX.MODULOS[clave]
    html(f'<div class="sirve"><b>¿Para qué sirve?</b> {e(m["para_que"])}<div class="q">Lo usa: {e(m["quien"])} '
         f'Primer paso: {e(m["pasos"][0])}</div></div>')


def guia_pasos(clave: str):
    """Los tres pasos de un módulo."""
    html('<div class="guia">' + "".join(f'<div class="p"><b>{i}</b>{e(t)}</div>' for i, t in enumerate(TX.MODULOS[clave]["pasos"], 1)) + "</div>")


def encabezado(clave: str, sub: str | None = None):
    """Título del módulo + cuadro de ayuda. Todos los módulos empiezan igual."""
    m = TX.MODULOS[clave]
    page_title(m["titulo"], sub, m["icono"])
    para_que_sirve(clave)


def avisos(lista: list[tuple[str, str]]):
    """[(texto, 'rojo'|'amarillo'|'azul')] → franjas de aviso."""
    html("".join(f'<div class="aviso {t}">{e(x)}</div>' for x, t in lista))


def barras_lista(filas: list[tuple[str, float, str]], color: str):
    """Barras horizontales compactas: [(nombre, valor, texto del valor)]."""
    mayor = max([abs(v) for _, v, _ in filas] or [1]) or 1
    html("".join(f'<div class="barra-l"><div class="f"><span>{e(n)}</span><span>{e(t)}</span></div><div class="barra">'
                 f'<span style="width:{max(1 if v else 0, 100 * abs(v) / mayor):.0f}%;background:{color}"></span></div></div>' for n, v, t in filas))


def kpi(label, value, delta=None, nota=None, tono=""):
    """Tarjeta con una cifra. La letra se achica sola cuando el número es largo, para que nunca se parta en dos renglones."""
    dlt = ""
    if delta is not None:
        neg = " neg" if delta < 0 else ""
        dlt = f'<div class="kpi-delta{neg}">{"▲" if delta >= 0 else "▼"} {abs(delta):.1f}% vs. periodo anterior</div>'
    nt = f'<div class="kpi-note">{e(nota)}</div>' if nota else ""
    html(f'<div class="metric-card {tono}"><div class="metric-label">{e(label)}</div>'
         f'<div class="metric-value" style="font-size:min(25px, {170 / max(6, len(str(value))):.1f}cqw)">{e(value)}</div>{dlt}{nt}</div>')


def kpi_fila(items: list[dict]):
    """Fila de tarjetas."""
    cols = st.columns(len(items))
    for c, it in zip(cols, items):
        with c:
            kpi(it.get("label"), it.get("value"), it.get("delta"), it.get("nota"), it.get("tono", ""))


def titulo(t, sub=None):
    """Título de una parte de la pantalla, con una explicación corta."""
    html(f'<div class="section-heading">{e(t)}</div>' + (f'<div class="section-sub">{e(sub)}</div>' if sub else ""))


def vacio(icono, t, texto):
    """Mensaje cuando no hay nada que mostrar."""
    html(f'<div class="vacio"><span class="ico">{icono}</span><b>{e(t)}</b>{e(texto)}</div>')


def stepper(paso: int, pasos=("Subir", "Revisar nitidez", "Leer", "Comparar con el papel", "Guardar")):
    """Pasos del proceso, con el actual resaltado."""
    items = "".join(f'<div class="step {"done" if i + 1 < paso else ("on" if i + 1 == paso else "")}">{i + 1}. {e(t)}</div>'
                    for i, t in enumerate(pasos))
    html(f'<div class="stepper">{items}</div>')


def chip(texto, tono="info") -> str:
    """Etiqueta de color."""
    return f'<span class="chip {tono}">{e(texto)}</span>'


def chips(lista: list[tuple[str, str]]):
    """Varias etiquetas de color."""
    html("".join(chip(t, tn) for t, tn in lista))


def aviso_manual(texto="Falta este dato: escríbalo a mano si aplica. No bloquea el trabajo."):
    """Aviso de dato pendiente."""
    html(f'<div class="manual">✍️ {e(texto)}</div>')


def aviso_dudoso(campos: list[str]):
    """Aviso de lectura dudosa."""
    if campos:
        html(f'<div class="dudoso">🟡 <b>Revise con atención (lectura dudosa):</b> {e(", ".join(campos))}</div>')


def ok_card(titulo_txt, texto):
    """Tarjeta de confirmación."""
    html(f'<div class="ok-card"><div class="ok-icon">✓</div><div><div class="ok-title">{e(titulo_txt)}</div>'
         f'<div class="ok-copy">{e(texto)}</div></div></div>')


def texto_clausula(usuario: dict) -> str:
    """Texto de la casilla de confirmación."""
    return f"{TX.CONFIRMACION} (C.C. {usuario.get('cedula')} · {usuario.get('nombre')})"


def clausula_responsabilidad(usuario: dict, key: str) -> bool:
    """Checkbox obligatorio. Los botones de guardar deben quedar deshabilitados mientras sea False."""
    return st.checkbox(texto_clausula(usuario), key=key)


def campo_motivo(key: str, etiqueta="Motivo del cambio (obligatorio)") -> str:
    """Campo para escribir el motivo de un cambio."""
    return st.text_input(etiqueta, key=key, max_chars=300, placeholder="Ej.: corrección según soporte físico")


# ---------------- OKR / semáforos ----------------
def color_pct(p) -> str:
    """Verde ≥ 90, amarillo ≥ 70, rojo por debajo."""
    if p is None:
        return ESTADO_GRAF["GRIS"]
    return ESTADO_GRAF["VERDE"] if p >= 90 else (ESTADO_GRAF["AMARILLO"] if p >= 70 else ESTADO_GRAF["ROJO"])


def barra(pct, color=None) -> str:
    """Barra de avance de 0 a 100 en HTML."""
    p = 0 if pct is None else max(0.0, min(100.0, float(pct)))
    return f'<div class="barra"><span style="width:{p:.0f}%;background:{color or color_pct(pct)}"></span></div>'


def anillo(pct, etiqueta="Puntaje", tam=118) -> str:
    """Indicador circular 0-100 con el número al centro (usa los colores del tema)."""
    p = None if pct is None else max(0.0, min(100.0, float(pct)))
    r, c = 46, 2 * 3.14159 * 46
    arco = 0 if p is None else c * p / 100
    centro = "—" if p is None else f"{p:.0f}"
    return (f'<svg width="{tam}" height="{tam}" viewBox="0 0 120 120" role="img" aria-label="{e(etiqueta)} {centro}">'
            f'<circle cx="60" cy="60" r="{r}" fill="none" stroke="{tk("LINE")}" stroke-width="11"/>'
            f'<circle cx="60" cy="60" r="{r}" fill="none" stroke="{color_pct(p)}" stroke-width="11" stroke-linecap="round" '
            f'stroke-dasharray="{arco:.1f} {c:.1f}" transform="rotate(-90 60 60)"/>'
            f'<text x="60" y="62" text-anchor="middle" font-family="Manrope" font-weight="800" font-size="28" fill="{tk("TITULO")}">{centro}</text>'
            f'<text x="60" y="82" text-anchor="middle" font-family="DM Sans" font-size="11" fill="{tk("MUTED")}">{e(etiqueta)}</text></svg>')


def tono_semaforo(estado) -> str:
    """Color de la etiqueta según el estado."""
    return {"VERDE": "ok", "AMARILLO": "warn", "ROJO": "bad", "VENCIDO": "bad", "POR VENCER": "warn", "VIGENTE": "ok",
            "OK": "ok", "EXCEDE": "bad", "PENDIENTE": "warn", "COMPLETO": "ok", "INCOMPLETO": "warn", "SIN SOPORTES": "bad",
            "CONCILIADO 3 VÍAS": "ok", "CONCILIADO": "ok"}.get(str(estado).upper(), "info")


ICONO_ESTADO = {"VERDE": "🟢", "AMARILLO": "🟡", "ROJO": "🔴", "VENCIDO": "⛔", "POR VENCER": "⚠️", "VIGENTE": "✅",
                "SIN FECHA": "✍️", "OK": "✅", "EXCEDE": "⛔", "PENDIENTE": "✍️", "SIN LÍMITE": "✍️", "COMPLETO": "✅",
                "INCOMPLETO": "⚠️", "SIN SOPORTES": "⛔", "CANCELADO": "⚪"}


def con_icono(estado) -> str | None:
    """'VERDE' → '🟢 VERDE'."""
    if estado is None or (isinstance(estado, float) and pd.isna(estado)):
        return None
    return f"{ICONO_ESTADO.get(str(estado).upper(), '•')} {estado}"


# ============================================================
# Norte estratégico y gobernanza
# ============================================================
NORTE = {
    "Mega": "Ser el grupo aeronáutico regional más confiable de Colombia: sistematizado, auditable, rentable y diversificado.",
    "Propósito": "Unir con calidez y cumplimiento a las regiones que el país suele olvidar: el cielo nos une.",
    "Visión": "Ser el holding aeronáutico que todos quieren volar y donde todos quieren trabajar, por su cumplimiento y calidez.",
    "Misión": "Operar vuelos y servicios aeronáuticos seguros y puntuales, con equipos felices y datos confiables, creciendo de forma rentable.",
}
VALORES = ["Respeto", "Cumplimiento", "Seguridad", "Calidez humana", "Honestidad"]


def tarjetas_norte():
    """Mega, propósito, visión, misión y valores."""
    tarjetas = "".join(f'<div class="norte-card{" navy" if i == 0 else ""}"><div class="norte-k">{e(k)}</div>'
                       f'<div class="norte-t">{e(v)}</div></div>' for i, (k, v) in enumerate(NORTE.items()))
    valores = "".join(f'<span class="valor">{e(v)}</span>' for v in VALORES)
    html(f'<div class="norte-grid">{tarjetas}<div class="norte-card"><div class="norte-k">Valores</div>'
         f'<div class="valores">{valores}</div></div></div>')


def accesos(items: list[tuple[str, str, str]]):
    """Tarjetas de acceso a los módulos."""
    html('<div class="accesos">' + "".join(f'<div class="acceso"><div class="i">{i}</div><div class="t">{e(t)}</div>'
                                           f'<div class="d">{e(d)}</div></div>' for i, t, d in items) + "</div>")


def tarjetas_flota(df: pd.DataFrame, umbral_amarillo=50.0, umbral_rojo=10.0):
    """Aviones con su semáforo de inspección."""
    if df is None or df.empty:
        return
    items = []
    for _, a in df.iterrows():
        restante = None
        if pd.notna(a.get("proxima_inspeccion_horas")) and pd.notna(a.get("horas_totales")):
            restante = float(a["proxima_inspeccion_horas"]) - float(a["horas_totales"])
        if restante is None:
            color, txt = "#9AA8B8", "Sin datos de inspección"
        elif restante <= umbral_rojo:
            color, txt = ESTADO_GRAF["ROJO"], f"{num(restante, 1)} h para inspección"
        elif restante <= umbral_amarillo:
            color, txt = ESTADO_GRAF["AMARILLO"], f"{num(restante, 1)} h para inspección"
        else:
            color, txt = ESTADO_GRAF["VERDE"], f"{num(restante, 1)} h para inspección"
        modelo = a.get("modelo_codigo") or "Sin modelo"
        items.append(f'<div class="avion">{svg_avion(46, tk("TITULO"), 90)}<div><div class="m">{e(a["matricula"])}</div>'
                     f'<div class="s">{e(modelo)}</div><div class="s"><span class="sem" style="background:{color}"></span>{e(txt)}</div>'
                     f'</div></div>')
    html(f'<div class="flota">{"".join(items)}</div>')


# ============================================================
# Plotly (tema corporativo)
# ============================================================
def estilo(fig, alto=360):
    """Aplica los colores, letras y márgenes de la compañía. La leyenda va arriba y los márgenes crecen solos para que ningún eje se tape."""
    con_nombre = [t for t in fig.data if getattr(t, "showlegend", None) is not False and getattr(t, "name", None)]
    leyenda = len(con_nombre) > 1 or any(getattr(t, "showlegend", None) for t in con_nombre)
    barras = [t for t in fig.data if t.type == "bar"]
    acostadas = any(t.orientation == "h" and t.textposition == "outside" for t in barras)
    n_barras = max((len(t.y if t.orientation == "h" else t.x) for t in barras if t.x is not None and t.y is not None), default=0)
    fig.update_layout(height=alto, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", colorway=PALETA,
                      font=dict(family="DM Sans, sans-serif", color=tk("INK"), size=12.5),
                      title=dict(font=dict(family="Manrope, sans-serif", size=15.5, color=tk("TITULO")), x=0, y=0.98, yanchor="top", yref="container"),
                      margin=dict(l=12, r=(86 if acostadas else 16), t=(84 if leyenda else 54), b=16), showlegend=leyenda if leyenda else fig.layout.showlegend,
                      legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0, xanchor="left", title_text="", font=dict(color=tk("INK"), size=12)),
                      hoverlabel=dict(bgcolor=NAVY, font_color="white", font_family="DM Sans, sans-serif", bordercolor=NAVY),
                      separators=",.", bargap=proporcion_barras(n_barras) if n_barras else 0.28)
    ejes = dict(zeroline=False, title=None, automargin=True, tickfont=dict(color=tk("MUTED")))
    fig.update_xaxes(showgrid=False, linecolor=tk("LINE"), **ejes)
    fig.update_yaxes(gridcolor=tk("REJILLA"), **ejes)
    fechas = [v for t in fig.data if getattr(t, "x", None) is not None and len(t.x) for v in (t.x[0], t.x[-1]) if hasattr(v, "year")]
    if fechas:                                                # fechas en números: el navegador las escribiría en inglés
        fig.update_xaxes(tickformat="%m/%Y" if (max(fechas) - min(fechas)).days > 70 else "%d/%m")
    fig.update_traces(selector=dict(type="bar"), marker_line_color=tk("CARD"), marker_line_width=1.5, textfont_color=tk("INK"))
    fig.update_traces(selector=dict(type="scatter"), textfont_color=tk("INK"))
    return fig


def datos_de_grafico(fig) -> pd.DataFrame:
    """Los números que dibuja un gráfico, en una tabla: una fila por punto con su serie. Sirve para descargarlos en Excel."""
    filas = []
    for t in fig.data:
        d = t.to_plotly_json()
        serie = R_texto(d.get("name"))
        if d.get("type") == "pie":
            filas += [{"CATEGORÍA": c, "VALOR": v} for c, v in zip(_lista(d.get("labels")), _lista(d.get("values")))]
        elif d.get("type") == "heatmap":
            x, y = _lista(d.get("x")), _lista(d.get("y"))
            filas += [{"FILA": y[i], "COLUMNA": x[k], "VALOR": v} for i, f in enumerate(_lista(d.get("z"))) for k, v in enumerate(_lista(f))]
        else:
            x, y = _lista(d.get("x")), _lista(d.get("y"))
            if d.get("orientation") == "h":
                x, y = y, x
            punto = _lista(d.get("hovertext")) if len(_lista(d.get("hovertext"))) == len(x) else None
            for k, (a, b) in enumerate(zip(x, y)):
                filas.append({**({"SERIE": serie} if serie else {}), **({"NOMBRE": punto[k]} if punto else {}), "CATEGORÍA": a, "VALOR": b})
    df = pd.DataFrame(filas)
    if {"SERIE", "CATEGORÍA", "VALOR"} <= set(df.columns) and df["SERIE"].nunique() > 1 and "NOMBRE" not in df and not df.duplicated(["SERIE", "CATEGORÍA"]).any():
        orden = list(dict.fromkeys(df["CATEGORÍA"]))
        df = df.pivot(index="CATEGORÍA", columns="SERIE", values="VALOR")[list(dict.fromkeys(df["SERIE"]))].reindex(orden).reset_index().rename_axis(None, axis=1)
    return df


def R_texto(v) -> str:
    """Texto sin espacios sobrantes ('' si está vacío)."""
    return "" if v is None else str(v).strip()


def _lista(v) -> list:
    """Convierte arreglos de plotly (incluidos los comprimidos en base64) en una lista normal."""
    if v is None:
        return []
    if isinstance(v, dict) and "bdata" in v:
        import numpy as np
        a = np.frombuffer(base64.b64decode(v["bdata"]), dtype=v["dtype"])
        forma = v.get("shape")
        return (a.reshape([int(n) for n in str(forma).split(",")]) if forma else a).tolist()
    return v.tolist() if hasattr(v, "tolist") else list(v)


def mostrar(fig, vacio_msg="Aún no hay datos para este gráfico.", key=None):
    """Dibuja el gráfico en su recuadro, con un botón pequeño para descargar sus datos en Excel."""
    with st.container(border=True):
        if fig is None or _todo_en_cero(fig):
            st.caption(vacio_msg)
            return
        st.plotly_chart(fig, width="stretch", config=PLOT_CFG, key=key, theme=None)
        if key:
            nombre = R_texto(getattr(fig.layout.title, "text", None)) or "Gráfico"

            def generar():
                import ui_comun as C
                import exports as X
                return X.libro({"Datos del gráfico": datos_de_grafico(fig)}, C.portada(nombre, titulo=nombre))
            with st.container(key=f"dlg_{key}"):
                st.download_button("⬇️ Datos en Excel", generar, f"Moon_{_archivo(nombre)}.xlsx",
                                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"{key}_datos", type="tertiary")


def _todo_en_cero(fig) -> bool:
    """Un gráfico con solo ceros no dice nada: se muestra el mensaje de «sin datos»."""
    df = datos_de_grafico(fig).select_dtypes("number")
    return df.empty or not (df.fillna(0) != 0).any().any()


def _archivo(nombre: str) -> str:
    """Nombre de archivo sin tildes ni signos."""
    import re
    import unicodedata
    n = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", n).strip("_")[:50] or "Grafico"


def barras_h(d: pd.DataFrame, cat, val, titulo_txt, fmt=",.1f", top=12, color=None, destacar_max=True):
    """Barras horizontales de una sola serie (un solo tono; el mayor se resalta en dorado)."""
    if d is None or d.empty or cat not in d or val not in d:
        return None
    g = d.groupby(cat, as_index=False)[val].sum()
    g = g[g[val] > 0].nlargest(top, val).sort_values(val)
    if g.empty:
        return None
    colores = [color or SERIE] * len(g)
    if destacar_max and len(g) > 2:
        colores[-1] = AMBER
    fig = go.Figure(go.Bar(x=g[val], y=g[cat].astype(str), orientation="h", marker_color=colores, text=g[val],
                           texttemplate="%{text:" + fmt + "}", textposition="outside", cliponaxis=False,
                           hovertemplate="%{y}: %{x:" + fmt + "}<extra></extra>"))
    fig.update_layout(title=titulo_txt)
    fig.update_xaxes(visible=False)
    fig = estilo(fig, max(260, 70 + 36 * len(g)))
    fig.update_layout(margin=dict(l=12, r=80, t=54, b=12), showlegend=False, bargap=proporcion_barras(len(g)))
    return fig


def proporcion_barras(n: int) -> float:
    """Pocas barras = barras delgadas (no un bloque que llena todo el gráfico)."""
    return max(0.25, min(0.75, 0.82 - 0.09 * max(1, n)))


def dona(d: pd.DataFrame, cat, val, titulo_txt, centro="", colores: dict | None = None):
    """Dona con el total al centro."""
    if d is None or d.empty:
        return None
    g = d.groupby(cat, as_index=False)[val].sum()
    g = g[g[val] > 0]
    if g.empty:
        return None
    fig = px.pie(g, names=cat, values=val, hole=0.62, title=titulo_txt, color=cat,
                 color_discrete_map=colores or {}, color_discrete_sequence=PALETA)
    fig.update_traces(textinfo="percent+label", textposition="outside", marker=dict(line=dict(color=tk("CARD"), width=2)),
                      textfont=dict(color=tk("INK")))
    if centro:
        fig.add_annotation(text=centro, showarrow=False, font=dict(family="Manrope, sans-serif", size=15, color=tk("TITULO")))
    fig = estilo(fig)
    fig.update_layout(showlegend=False)
    return fig


# ============================================================
# Resaltado de celdas (Styler)
# ============================================================
def resaltar(df: pd.DataFrame, dudosas: set[tuple[int, str]] | None = None, pendientes_col: str | None = None,
             vacias_cols: list[str] | None = None):
    """Devuelve un Styler: amarillo intenso = lectura dudosa; amarillo suave = dato manual pendiente (vacío)."""
    dudosas = dudosas or set()
    vacias_cols = vacias_cols or []

    def _f(data):
        estilos = pd.DataFrame("", index=data.index, columns=data.columns)
        for i, idx in enumerate(data.index):
            for c in data.columns:
                v = data.at[idx, c]
                if (i, c) in dudosas:
                    estilos.at[idx, c] = f"background-color: {AMARILLO_DUDA}; color: {INK}; font-weight: 700"
                elif c in vacias_cols and (v is None or (isinstance(v, float) and pd.isna(v)) or (isinstance(v, str) and not v.strip())):
                    estilos.at[idx, c] = f"background-color: {AMARILLO_MANUAL}; color: {INK}"
        return estilos
    return df.style.apply(_f, axis=None)
