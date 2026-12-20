"""Gaya visual PanganNusa: CSS, format angka Indonesia, dan grafik Plotly."""
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

HIJAU, GELAP, ORANYE, EMAS, SAGE, ABU = "#2F4A3A", "#22372B", "#D4704A", "#E2B95A", "#7E9C82", "#6B7268"
STATUS_WARNA = {"Normal": "#7E9C82", "Waspada": "#E2B95A", "Siaga": "#B23A2E",
                "Tidak update": "#8A9488", "Tanpa data": "#3A4B40"}
CLUSTER_WARNA = ["#4F8FB0", "#D4704A", "#E2B95A", "#A67FB0", "#7E9C82", "#C0504D"]
TINGKAT_WARNA = ["#7E9C82", "#B9CDAE", "#E8CB78", "#DB9A5B", "#B9553A"]
CFG = {"displayModeBar": False}
# latar peta polos (tanpa tile/CDN, jadi tetap tampil offline)
LATAR_PETA = {"version": 8, "sources": {}, "layers": [{"id": "bg", "type": "background", "paint": {"background-color": "#22372B"}}]}

CSS = """
@import url('https://fonts.googleapis.com/css2?family=DM+Serif+Display&family=Inter:wght@400;500;600;700&display=swap');
.stApp{background:#F7F3EA}
.stApp, .stMarkdown, button, input{font-family:'Inter',system-ui,sans-serif}
.block-container{max-width:1320px;padding-top:1.2rem}
h1,h2,h3,.serif{font-family:'DM Serif Display',Georgia,serif!important;color:#2F4A3A;font-weight:400!important}
.eyebrow{color:#D4704A;font-size:.8rem;font-weight:700;letter-spacing:.08em}
h3.sec{font-size:1.6rem;margin:.1rem 0 .6rem;padding:0}
.page-head{display:flex;justify-content:space-between;align-items:flex-end;gap:2rem;flex-wrap:wrap;
  border-bottom:1px solid #E3DCCB;padding-bottom:1rem;margin-bottom:1.2rem}
.page-head h1{font-size:clamp(2.2rem,5vw,3.4rem);line-height:1.05;margin:.2rem 0 0;padding:0}
.page-head p{color:#6B7268;max-width:520px;margin:0}
.hero{background:linear-gradient(115deg,#22372B 0%,#33503B 55%,#6E7A43 100%);border-radius:18px;
  padding:2.6rem 3rem;color:#fff;margin-bottom:1rem}
.hero .brand{font-family:'DM Serif Display',serif;font-size:1.3rem;margin-bottom:1.2rem}
.hero .brand span{color:#E2B95A}
.hero h1{color:#fff!important;font-size:clamp(2.2rem,5vw,3.6rem);line-height:1.05;padding:0;max-width:800px}
.hero h1 em{color:#E2B95A}
.hero p{color:#E3E8DF;font-size:1.1rem;max-width:560px}
.hero .meta{display:flex;gap:2rem;flex-wrap:wrap;color:#D5DDD2;margin-top:1.4rem}
.hero .meta b{color:#fff}
.card{background:#FFFDF8;border:1px solid #E8E1D2;border-radius:14px;padding:1.2rem 1.4rem;margin-bottom:1rem}
.card.sand{background:#F0E6CC;border-left:5px solid #D4704A}
.card.dark{background:#2F4A3A;color:#EEF1EA;border:none}
.card.dark h3{color:#fff}
.big{font-size:2.6rem;font-weight:700;color:#2F4A3A;line-height:1.1;margin:.3rem 0}
.muted{color:#6B7268;font-size:.88rem}
.up{color:#D4704A!important}.down{color:#5E8A66!important}
.pill{display:inline-block;padding:.15rem .6rem;border-radius:8px;font-weight:700;font-size:.9rem;background:#F7DDD2;color:#C25A35}
.badge{display:inline-block;padding:.2rem .7rem;border-radius:999px;font-size:.75rem;font-weight:700;
  letter-spacing:.04em;background:color-mix(in srgb,var(--c) 22%,transparent);color:#24342A}
.row{display:flex;justify-content:space-between;align-items:center;padding:.55rem 0;border-bottom:1px solid rgba(127,127,127,.18)}
.row:last-child{border-bottom:none}
.dark .row .muted{color:#B9C4B6}
.card.dark .badge{color:#fff}
.kpi-row{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));border-top:2px solid #2F4A3A;
  background:#FFFDF8;margin-bottom:1rem}
.kpi{padding:.9rem 1.1rem;border-right:1px solid #E8E1D2}
.kpi .l{font-size:.8rem;color:#6B7268}.kpi .v{font-size:1.35rem;font-weight:700;color:#2F4A3A}
.kpi .s{font-size:.75rem;color:#8A8F84}
.kpi-row.sand{background:#F0E6CC;border-top:none}
.bar{display:flex;height:12px;border-radius:3px;overflow:hidden;gap:2px;margin:1rem 0 .6rem}
.flow{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:.6rem;margin:.4rem 0 1rem}
.flow div{background:#FFFDF8;border:1px solid #E8E1D2;border-radius:10px;padding:.8rem;text-align:center;font-size:.85rem}
.flow div b{display:block;color:#2F4A3A}
.flow div.on{background:#2F4A3A;color:#DDE5D8}.flow div.on b{color:#fff}
[class*="st-key-dark"]{background:#2F4A3A!important;border-radius:14px}
[class*="st-key-dark"]{color:#EEF1EA}
[class*="st-key-dark"] h3,[class*="st-key-dark"] p,[class*="st-key-dark"] label{color:#fff!important}
[class*="st-key-dark"] .muted{color:#B9C4B6}
[class*="st-key-dark"] .badge{color:#fff}
"""


def inject_css():
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)


def html(s):
    st.markdown(s, unsafe_allow_html=True)


def rp(x):
    return "–" if pd.isna(x) else "Rp " + f"{x:,.0f}".replace(",", ".")


def pct(x, d=1):
    return "–" if pd.isna(x) else f"{x:+.{d}f}%".replace(".", ",")


def arah(x):
    return "up" if x > 0 else "down" if x < 0 else ""


def tgl(t):
    bln = "Jan Feb Mar Apr Mei Jun Jul Agu Sep Okt Nov Des".split()
    return f"{t.day} {bln[t.month - 1]} {t.year}"


def page_head(eyebrow, title, desc):
    html(f'<div class="page-head"><div><div class="eyebrow">{eyebrow}</div><h1>{title}</h1></div><p>{desc}</p></div>')


def section(eyebrow, title):
    html(f'<div class="eyebrow">{eyebrow}</div><h3 class="sec">{title}</h3>')


def badge(s):
    return f'<span class="badge" style="--c:{STATUS_WARNA.get(s, SAGE)}">● {s.upper()}</span>'


def kpis(items, cls=""):
    cells = "".join(f'<div class="kpi"><div class="l">{l}</div><div class="v {c}">{v}</div><div class="s">{s}</div></div>'
                    for l, v, s, c in items)
    html(f'<div class="kpi-row {cls}">{cells}</div>')


def chart(fig, key=None):
    st.plotly_chart(fig, config=CFG, key=key)


def style(fig, h=340, dark=False):
    grid = "rgba(255,255,255,.1)" if dark else "#ECE6D8"
    fig.update_layout(height=h, margin=dict(l=4, r=4, t=10, b=4), paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", showlegend=False, separators=",.",
                      font=dict(family="Inter, sans-serif", color="#E9EFE6" if dark else "#24342A", size=12))
    fig.update_xaxes(showgrid=False, linecolor=grid)
    fig.update_yaxes(gridcolor=grid, zeroline=False)
    return fig


def fig_tren(s, fc=None, h=360, ekstrem=True, band=None, bt=None, legend=False):
    fig = go.Figure(go.Scatter(x=s.index, y=s.values, mode="lines", line=dict(color=HIJAU, width=2.5),
                               fill="tozeroy", fillcolor="rgba(47,74,58,.08)", name="Aktual",
                               hovertemplate="%{x|%d %b %Y}<br>Rp %{y:,.0f}<extra></extra>"))
    semua = [s]
    if fc is not None and len(fc):
        fig.add_scatter(x=[s.index[-1], *fc.index], y=[s.iloc[-1], *fc.values], mode="lines",
                        line=dict(color=ORANYE, width=2.5, dash="dash"), name="Prakiraan ke depan",
                        hovertemplate="Prakiraan %{x|%d %b}<br>Rp %{y:,.0f}<extra></extra>")
        fig.add_vrect(x0=s.index[-1], x1=fc.index[-1], fillcolor=ORANYE, opacity=.08, line_width=0)
        semua.append(fc)
        if band is not None:
            fig.add_scatter(x=fc.index, y=band[1].values, mode="lines", line_width=0, hoverinfo="skip", showlegend=False)
            fig.add_scatter(x=fc.index, y=band[0].values, mode="lines", line_width=0, fill="tonexty", name="Rentang 80%",
                            fillcolor="rgba(212,112,74,.18)", hoverinfo="skip")
            semua += list(band)
    if bt is not None and len(bt):
        fig.add_scatter(x=bt.index, y=bt.values, mode="lines", name="Prakiraan (uji mundur)",
                        line=dict(color="#7A5FA8", width=2, dash="dot"),
                        hovertemplate="Prakiraan untuk %{x|%d %b}<br>Rp %{y:,.0f}<extra></extra>")
        semua.append(bt)
    if ekstrem:
        for i, nama, warna, pos in [(s.idxmax(), "Tertinggi", ORANYE, "top center"),
                                    (s.idxmin(), "Terendah", SAGE, "bottom center")]:
            fig.add_scatter(x=[i], y=[s[i]], mode="markers+text", marker=dict(color=warna, size=9),
                            text=[f"<b>{nama} {rp(s[i])}</b>"], textposition=pos, hoverinfo="skip", showlegend=False)
    v = pd.concat(semua)
    pad = (v.max() - v.min()) * .18 or v.max() * .01
    fig.update_xaxes(tickformat="%d %b" if (v.index.max() - v.index.min()).days < 120 else "%b %Y")
    fig.update_yaxes(range=[v.min() - pad, v.max() + pad], tickprefix="Rp ", tickformat=",.0f")
    fig = style(fig, h)
    if legend:
        fig.update_layout(showlegend=True, legend=dict(orientation="h", y=1.1, x=0, title=None))
    return fig


def fig_perubahan(s, h=260):
    """Batang % perubahan antartitik data (naik oranye, turun hijau)."""
    ch = s.pct_change().dropna() * 100
    fig = go.Figure(go.Bar(x=ch.index, y=ch.values, marker_color=[ORANYE if v >= 0 else SAGE for v in ch],
                           hovertemplate="%{x|%d %b %Y}<br>%{y:+.2f}%<extra></extra>"))
    fig.update_yaxes(ticksuffix="%")
    fig.update_xaxes(tickformat="%d %b")
    return style(fig, h)


def fig_spark(s, h=70):
    warna = ORANYE if s.iloc[-1] >= s.iloc[0] else HIJAU
    fig = go.Figure(go.Scatter(x=s.index, y=s.values, mode="lines", line=dict(color=warna, width=2),
                               hovertemplate="%{x|%d %b}<br>Rp %{y:,.0f}<extra></extra>"))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig = style(fig, h)
    fig.update_layout(margin=dict(l=0, r=0, t=0, b=0))
    return fig


def fig_peta(d, geo, mode, pilih=None, h=470, zoom=3.4):
    """d: satu baris per provinsi di peta (kolom geo_id, provinsi, harga, perubahan, kelas_harga, status, status_data)."""
    d = d.copy()
    if mode.startswith("Klaster"):
        d["kelas"] = d["kl_kmeans" if "K-Means" in mode else "kl_ahc"].fillna("Tanpa data")
        nm = sorted(x for x in d.kelas.unique() if x != "Tanpa data")
        cmap = {x: CLUSTER_WARNA[int(x.split()[-1]) - 1] for x in nm} | {"Tanpa data": STATUS_WARNA["Tanpa data"]}
        order = nm + ["Tanpa data"]
    elif mode == "Status peringatan":
        d["kelas"] = d.status.fillna("Tanpa data")
        cmap, order = STATUS_WARNA, ["Normal", "Waspada", "Siaga", "Tanpa data"]
    else:
        ok = d[d.status_data == "Update"]
        rng = ok.groupby("kelas_harga").harga.agg(["min", "max"])
        lab = {k: f"{rp(v['min'])}–{rp(v['max'])}" for k, v in rng.iterrows()}
        d["kelas"] = [("Tanpa data" if pd.isna(k) else "Tidak update" if sd == "Tidak update" else lab.get(k, "Tanpa data"))
                      for k, sd in zip(d.kelas_harga, d.status_data)]
        cmap = {lab[k]: TINGKAT_WARNA[int(k) - 1] for k in lab} | {x: STATUS_WARNA[x] for x in ("Tidak update", "Tanpa data")}
        order = [lab[k] for k in sorted(lab)] + ["Tidak update", "Tanpa data"]
    fig = px.choropleth_map(d, geojson=geo, locations="geo_id", featureidkey="properties.geo_id", color="kelas",
                            color_discrete_map=cmap, category_orders={"kelas": order}, hover_name="provinsi",
                            custom_data=["harga", "perubahan", "status_data"], opacity=.95,
                            map_style=LATAR_PETA, center={"lat": -2.4, "lon": 120}, zoom=zoom)
    fig.update_traces(marker_line_color=GELAP, marker_line_width=.6,
                      hovertemplate="<b>%{hovertext}</b><br>Rp %{customdata[0]:,.0f} (%{customdata[2]})<br>%{customdata[1]:+.1f}%<extra></extra>")
    if pilih:
        fig.add_trace(go.Choroplethmap(geojson=geo, locations=[pilih], z=[1], featureidkey="properties.geo_id",
                                       colorscale=[[0, "rgba(0,0,0,0)"], [1, "rgba(0,0,0,0)"]], showscale=False,
                                       marker=dict(line=dict(color="#FFFFFF", width=3)), hoverinfo="skip"))
    fig.update_layout(height=h, margin=dict(l=0, r=0, t=0, b=0), paper_bgcolor=GELAP, separators=",.",
                      font=dict(family="Inter, sans-serif", color="#E9EFE6"),
                      legend=dict(orientation="h", y=0.01, x=0.01, title=None, bgcolor="rgba(34,55,43,.85)", font=dict(color="#E9EFE6", size=12)))
    return fig


def fig_dendrogram(Z, nama, klaster, k, h=640):
    """Dendrogram AHC horizontal. klaster: {provinsi: nomor klaster}; cabang diwarnai bila seluruh daunnya satu klaster."""
    from scipy.cluster.hierarchy import dendrogram
    n = len(nama)
    potong = (Z[-k, 2] + Z[-(k - 1), 2]) / 2
    dd = dendrogram(Z, labels=nama, no_plot=True)
    ivl = dd["ivl"]
    fig = go.Figure()
    for ic, dc in zip(dd["icoord"], dd["dcoord"]):
        isi = {klaster.get(ivl[i]) for i in range(n) if min(ic) <= 5 + 10 * i <= max(ic)}
        warna = CLUSTER_WARNA[int(isi.pop()) - 1] if len(isi) == 1 and None not in isi else "#8A9488"
        fig.add_scatter(x=dc, y=ic, mode="lines", line=dict(color=warna, width=2), hoverinfo="skip", showlegend=False)
    fig.add_vline(x=potong, line_dash="dash", line_color=ABU, annotation_text=f"potong di k = {k}", annotation_position="top")
    fig.update_yaxes(tickmode="array", tickvals=[5 + 10 * i for i in range(n)], ticktext=ivl, autorange="reversed", showgrid=False)
    fig.update_xaxes(title="Jarak penggabungan")
    fig = style(fig, h)
    fig.update_layout(margin=dict(l=4, r=4, t=40, b=4))
    return fig
