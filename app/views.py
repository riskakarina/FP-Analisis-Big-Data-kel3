"""Halaman-halaman dashboard PanganNusa (membaca paket serving lewat core.py)."""
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import core
import ui
from ui import arah, html, pct, rp, tgl

IKON = {"Normal": "🟢 Normal", "Waspada": "🟡 Waspada", "Siaga": "🔴 Siaga"}
LABEL_P = {"harian": "hari sebelumnya", "mingguan": "pekan lalu", "bulanan": "bulan lalu"}


def _peta_mode(key, default):
    return st.segmented_control("Tampilan peta", ["Tingkat harga", "Status peringatan"], default=default,
                                key=key, label_visibility="collapsed") or default


def _peta(kom, p, pilih=None, mode="Tingkat harga", h=470, zoom=3.4):
    d = core.peta_df(kom)
    d["perubahan"] = d[f"perubahan_{p}_pct"]
    ui.chart(ui.fig_peta(d, core.geojson(), mode, pilih=pilih, h=h, zoom=zoom))
    n_stale = int((d.status_data == "Tidak update").sum())
    st.caption(f"Abu-abu: harga tidak update ({n_stale} provinsi; harga diimputasi atau beku). "
               "Gelap: provinsi tanpa data harga di PIHPS.")


def _cek_pipeline():
    q = core.kualitas()
    gagal = q[(q.tingkat == "kritis") & (q.status != "OK")]
    return len(gagal) == 0, int((q.status == "PERINGATAN").sum())


# ------------------------------------------------------------------ Beranda
def beranda():
    inf, mf = core.info(), core.manifest()
    lolos, n_warn = _cek_pipeline()
    n = f"{mf.get('tabel', {}).get('harga_harian', {}).get('baris', 0):,}".replace(",", ".")
    html(f"""<div class="hero"><div class="brand">🌾 Pangan<span>Nusa</span></div>
    <h1>Harga pangan Indonesia, <em>dalam satu pandangan.</em></h1>
    <p>Pantau harga, bandingkan 34 provinsi, dan baca prakiraan lima komoditas utama dari satu pipeline batch.</p>
    <div class="meta"><span>Batch pipeline <b>{'Completed' if lolos else 'Perlu dicek'}</b></span>
    <span><b>{n}</b> observasi harga</span><span>{tgl(inf.riwayat_mulai)} – {tgl(inf.tanggal_data_terakhir)}</span>
    <span>Dimuat <b>{inf.dimuat_pada.strftime("%d-%m-%Y %H:%M")}</b></span></div></div>""")

    with st.container(border=True):
        a, b, c = st.columns([2.2, 1, 1], vertical_alignment="bottom")
        a.markdown("### Dashboard kondisi nasional\nPantau harga dan risiko pangan di 34 provinsi")
        kom = b.selectbox("Komoditas", core.KOMODITAS, key="b_kom")
        per = c.selectbox("Perubahan harga", list(core.PERIODE), index=2, key="b_per")
    p = core.PERIODE[per]
    kt = core.kartu().loc[kom]
    w = core.wilayah(kom)
    s = core.seri(kom, "Nasional", 30)
    chg = kt[f"perubahan_{p}_pct"]

    c1, c2 = st.columns([1, 1.6])
    posisi = (kt.harga_nasional_rp - s.min()) / ((s.max() - s.min()) or 1) * 100
    kata = {"naik": "Naik", "turun": "Turun", "tetap": "Tetap"}[kt[f"arah_{p}"]]
    c1.markdown(f"""<div class="card sand"><h3>Harga pangan nasional</h3><span class="muted">{kom} · per kg</span>
    <div class="big">{rp(kt.harga_nasional_rp)} <span class="pill">{pct(chg)}</span></div>
    <p>{kata} {rp(abs(kt[f'perubahan_{p}_rp']))} dibanding {LABEL_P[p]}. Rata-rata harga pasar tradisional,
    data per {tgl(kt.tanggal)}.</p>
    <div class="row"><b>Terendah {rp(s.min())}</b><b>Tertinggi {rp(s.max())}</b></div>
    <div class="bar" style="background:linear-gradient(90deg,#9DB08F,#E2B95A,#D4704A);position:relative">
    <div style="position:absolute;left:{posisi:.0f}%;width:4px;height:100%;background:#2F4A3A"></div></div>
    <span class="muted">Rentang 30 hari terakhir · rata-rata {rp(s.mean())}</span></div>""", unsafe_allow_html=True)
    with c2.container(border=True):
        ui.section("Perubahan harga", f"{tgl(s.index[0])} → {tgl(s.index[-1])} · setiap 3 hari kerja")
        ui.chart(ui.fig_perubahan(core.agregasi(s)))

    c1, c2 = st.columns([1, 1.6])
    aktif = int(kt.n_waspada + kt.n_siaga)
    seg = "".join(f'<div style="flex:{kt[f"n_{k.lower()}"]};background:{ui.STATUS_WARNA[k]}"></div>' for k in IKON)
    leg = " ".join(f'<span class="muted">■ {k} <b>{int(kt[f"n_{k.lower()}"])}</b></span>' for k in IKON)
    c1.markdown(f"""<div class="card"><h3>Peringatan aktif</h3><div class="big up">{aktif}</div>
    <span class="muted">dari {int(kt.n_provinsi)} provinsi berstatus Waspada atau Siaga
    (status nasional: <b>{kt.status_nasional}</b>).</span><div class="bar">{seg}</div>{leg}</div>""", unsafe_allow_html=True)
    ada = w.groupby("pulau").size()
    rows = "".join(f'<div class="row"><span>{pl}</span><span style="color:#2F4A3A">{"■" * v}</span><b>{v}</b></div>'
                   for pl, v in ada.items())
    c2.markdown(f"""<div class="card"><h3>Cakupan wilayah</h3><div style="display:flex;gap:2rem;flex-wrap:wrap">
    <div><div class="big">{len(w)}</div><span class="muted">provinsi dengan data harga<br>
    ({len(core.tbl('dim_provinsi'))} provinsi di peta)</span></div>
    <div style="flex:1;min-width:260px">{rows}</div></div></div>""", unsafe_allow_html=True)

    c1, c2 = st.columns([2.3, 1])
    with c1.container(border=True):
        h1, h2 = st.columns([1.6, 1])
        with h1:
            ui.section("Peta kondisi harga", f"{kom} di {len(w)} provinsi")
        with h2:
            mode = _peta_mode("b_map", "Status peringatan")
        _peta(kom, p, mode=mode)
    naik = w[w[f"arah_{p}"] == "naik"].nlargest(5, f"perubahan_{p}_pct")
    items = "".join(f'<div class="row"><div><b>{x.provinsi}</b><br><span class="muted">{kom} · {rp(x.harga)}</span></div>'
                    f'<div style="text-align:right">{ui.badge(x.status)}<br><b>{pct(x[f"perubahan_{p}_pct"])}</b></div></div>'
                    for _, x in naik.iterrows())
    c2.markdown(f'<div class="card dark"><div class="eyebrow">Pantau lonjakan</div><h3>Kenaikan tertinggi · {per.lower()}</h3>'
                f'{items or "<p>Tidak ada provinsi yang naik.</p>"}</div>', unsafe_allow_html=True)

    c1, c2 = st.columns([1.6, 1])
    with c1.container(border=True):
        fc, mdl = core.prakiraan(kom, "Nasional", horizon=5)
        ui.section("Tren nasional", f"Pergerakan harga {kom}")
        ui.chart(ui.fig_tren(s, fc.yhat, band=(fc.yhat_bawah, fc.yhat_atas)))
        st.caption(f"Garis putus-putus: prakiraan 5 hari kerja sampai {tgl(fc.index[-1])} dengan rentang 80% "
                   f"(model {core.katalog_model().nama_tampil[mdl]}).")
    with c2.container(border=True):
        ui.section("Ranking wilayah", "Harga tertinggi")
        top = w.sort_values("harga", ascending=False).head(6)
        html("".join(f'<div class="row"><div style="flex:1"><b>{i}. {x.provinsi}</b>'
                     f'<div class="bar" style="margin:.3rem 0;height:5px"><div style="flex:{x.harga / top.harga.max():.3f};background:#C9B46A"></div>'
                     f'<div style="flex:{1 - x.harga / top.harga.max() + .02:.3f}"></div></div></div>'
                     f'<div style="text-align:right;margin-left:1rem"><b>{rp(x.harga)}</b><br>'
                     f'<span class="{arah(x[f"perubahan_{p}_pct"])}">{pct(x[f"perubahan_{p}_pct"])}</span></div></div>'
                     for i, (_, x) in enumerate(top.iterrows(), 1)))

    with st.container(border=True):
        ui.section("5 komoditas utama", f"Ringkasan komoditas · perubahan {per.lower()}")
        for col, k in zip(st.columns(5), core.KOMODITAS):
            r = core.kartu().loc[k]
            with col.container(border=True):
                html(f'<b>{k}</b><br><span class="muted">{rp(r.harga_nasional_rp)}/kg</span><br>'
                     f'<b class="{arah(r[f"perubahan_{p}_pct"])}">{pct(r[f"perubahan_{p}_pct"])}</b>')
                ui.chart(ui.fig_spark(core.seri(k, "Nasional", 30)), key=f"sp_{k}")


# ------------------------------------------------------------------ Peta Pangan
def peta():
    ui.page_head("Geospasial", "Peta Harga Pangan Indonesia",
                 "Eksplorasi harga di 34 provinsi berdasarkan komoditas dan periode perubahan pilihan.")
    with st.container(border=True):
        a, b, c = st.columns(3)
        kom = a.selectbox("Komoditas", core.KOMODITAS, key="p_kom")
        w = core.wilayah(kom)
        daftar = sorted(w.provinsi)
        pv = b.selectbox("Provinsi", daftar, index=daftar.index("Jawa Barat") if "Jawa Barat" in daftar else 0, key="p_prov")
        per = c.selectbox("Perubahan harga", list(core.PERIODE), index=2, key="p_per")
    p = core.PERIODE[per]
    x = w[w.provinsi == pv].iloc[0]
    kt = core.kartu().loc[kom]
    with st.container(border=True):
        h1, h2 = st.columns([1.6, 1])
        with h1:
            ui.section("Sebaran kondisi harga", f"{kom} · per provinsi")
        with h2:
            mode = _peta_mode("p_map", "Tingkat harga")
        _peta(kom, p, pilih=x.geo_id, mode=mode, h=560, zoom=3.8)

    c1, c2, c3, c4 = st.columns([1, 1, 1.2, 1.3])
    c1.markdown(f'<div class="card"><div class="eyebrow">Provinsi terpilih</div><h3>{pv}</h3>{ui.badge(x.status)}'
                f'<p class="muted">{x.klaster_label}</p></div>', unsafe_allow_html=True)
    c2.markdown(f'<div class="card"><span class="muted">Harga terkini · {kom}</span><div class="big">{rp(x.harga)}</div>'
                f'<span class="muted">per kg, {tgl(x.tanggal)} · {x.status_data}</span></div>', unsafe_allow_html=True)
    c3.markdown(f"""<div class="card">
    <div class="row"><span>Perubahan {per.lower()}</span><b class="{arah(x[f'perubahan_{p}_pct'])}">{pct(x[f'perubahan_{p}_pct'])}</b></div>
    <div class="row"><span>vs nasional {rp(x.harga_nasional)}</span><b class="{arah(x.selisih_vs_nasional_pct)}">{pct(x.selisih_vs_nasional_pct)}</b></div>
    <div class="row"><span>Peringkat harga</span><b>#{x.rank_termahal} dari {x.jumlah_wilayah}</b></div></div>""", unsafe_allow_html=True)
    with c4.container(border=True):
        html("<b>Tren 90 hari</b>")
        ui.chart(ui.fig_spark(core.seri(kom, pv, 90), h=110), key="p_spark")
    naik = w.nlargest(1, f"perubahan_{p}_pct").iloc[0]
    ui.kpis([("Harga tertinggi", kt.provinsi_termahal, rp(kt.harga_tertinggi), ""),
             ("Harga terendah", kt.provinsi_termurah, rp(kt.harga_terendah), ""),
             (f"Kenaikan terbesar · {per.lower()}", naik.provinsi, pct(naik[f"perubahan_{p}_pct"]), "")], "sand")
    if x.catatan_kualitas == x.catatan_kualitas and x.catatan_kualitas:
        st.caption(f"Catatan kualitas {pv}: {x.catatan_kualitas}.")


# ------------------------------------------------------------------ Jelajah Komoditas
def komoditas():
    ui.page_head("Jelajah komoditas", "Dari pasar, menjadi insight",
                 "Pelajari tren historis, perbandingan antarkomoditas, dan variasi harga lima komoditas utama.")
    kt = core.kartu()
    kom = st.segmented_control("Komoditas", core.KOMODITAS, default="Beras", key="k_kom",
                               format_func=lambda k: f"{k} · {rp(kt.harga_nasional_rp[k])}/kg",
                               label_visibility="collapsed") or "Beras"
    k = kt.loc[kom]
    with st.container(border=True):
        a, b = st.columns([2, 1])
        with a:
            ui.section("Tren harga nasional", kom)
        gran = b.segmented_control("Granularitas", ["Harian", "Mingguan", "Bulanan"], default="Bulanan",
                                   key="k_gran", label_visibility="collapsed") or "Bulanan"
        full = core.seri(kom)
        s = {"Harian": full.tail(30), "Mingguan": full.resample("W-FRI").last().tail(26),
             "Bulanan": full.resample("ME").last().tail(12)}[gran]
        s.index = s.index.where(s.index <= full.index[-1], full.index[-1])
        fc, mdl = core.prakiraan(kom, "Nasional", horizon=5)
        ui.chart(ui.fig_tren(s, fc.yhat, h=420, band=(fc.yhat_bawah, fc.yhat_atas)))
    chg = (s.iloc[-1] / s.iloc[0] - 1) * 100
    tren = "Cenderung naik" if chg > 1 else "Cenderung turun" if chg < -1 else "Stabil"
    ui.kpis([("Harga terkini", rp(s.iloc[-1]), tgl(s.index[-1]), ""),
             ("Perubahan periode", pct(chg), f"sejak {tgl(s.index[0])}", arah(chg)),
             ("Harga tertinggi", rp(s.max()), tgl(s.idxmax()), ""), ("Harga terendah", rp(s.min()), tgl(s.idxmin()), ""),
             ("Rata-rata periode", rp(s.mean()), f"{len(s)} titik data", ""), ("Indikasi tren", tren, "ambang ±1%", "")])

    c1, c2 = st.columns(2)
    with c1.container(border=True, key="dark_cmp"):
        ui.section("Perbandingan komoditas", "Perubahan harga · 12 bulan terakhir")
        def y1(c):
            n = core.seri(c); return (n.iloc[-1] / n[n.index <= n.index[-1] - pd.Timedelta(days=365)].iloc[-1] - 1) * 100
        cmp = pd.Series({c: y1(c) for c in core.KOMODITAS})[::-1]
        fig = go.Figure(go.Bar(x=cmp.values, y=cmp.index, orientation="h", text=[pct(v) for v in cmp],
                               textposition="outside", marker_color=[ui.ORANYE if v >= 0 else "#A9C29E" for v in cmp]))
        fig.update_xaxes(visible=False, range=[min(0, cmp.min() * 1.4), cmp.max() * 1.35])
        ui.chart(ui.style(fig, 290, dark=True))
    with c2.container(border=True):
        ui.section("Riwayat perubahan", f"Perubahan antartitik data · {kom}")
        ui.chart(ui.fig_perubahan(s, 290))

    w = core.wilayah(kom)
    c1, c2 = st.columns(2)
    with c1.container(border=True):
        ui.section("Variasi regional", f"Sebaran harga {len(w)} provinsi")
        fig = px.strip(w, x="harga", hover_name="provinsi", color_discrete_sequence=[ui.SAGE])
        fig.update_traces(marker_size=11, hovertemplate="%{hovertext}<br>Rp %{x:,.0f}<extra></extra>")
        fig.add_vline(x=k.harga_nasional_rp, line_dash="dot", annotation_text=f"Nasional {rp(k.harga_nasional_rp)}")
        fig.update_xaxes(tickprefix="Rp ", tickformat=",.0f")
        fig.update_yaxes(visible=False)
        ui.chart(ui.style(fig, 220))
        ui.kpis([("Selisih tertinggi–terendah", rp(k.harga_tertinggi - k.harga_terendah), f"disparitas {k.disparitas_pct:.0f}%", ""),
                 ("Median provinsi", rp(w.harga.median()), "", ""),
                 ("Di atas nasional", f"{int(k.n_wilayah_di_atas_nasional)} dari {len(w)}", "provinsi", "")])
    with c2:
        def daftar(d):
            return "".join(f'<div class="row"><span>{x.provinsi}</span><span><b>{rp(x.harga)}</b> '
                           f'<span class="{arah(x.selisih_vs_nasional_pct)}">{pct(x.selisih_vs_nasional_pct)}</span></span></div>'
                           for _, x in d.iterrows())
        html(f"""<div class="card sand"><div class="eyebrow">Wilayah ekstrem</div><h3>Tertinggi dan terendah</h3>
        <b>Harga tertinggi</b>{daftar(w.nsmallest(5, 'rank_termahal'))}<br><b>Harga terendah</b>{daftar(w.nsmallest(5, 'rank_termurah'))}
        <p class="muted">Selisih terhadap rata-rata nasional {rp(k.harga_nasional_rp)}.</p></div>""")
    ui.kpis([("Episode lonjakan historis", f"{int(k.n_episode)}", f"batas lonjakan {k.batas_atas_tau_pct:.1f}% / 5 hari", ""),
             ("Provinsi paling sering", k.provinsi_paling_sering, "", ""), ("Bulan tersering", k.bulan_tersering, "", ""),
             ("Menjelang hari besar", f"{k.porsi_episode_menjelang_hari_besar_pct:.0f}%", "dari seluruh episode", "")], "sand")


# ------------------------------------------------------------------ Prediksi
def prediksi():
    ui.page_head("Forecasting", "Prediksi Harga Pangan",
                 "Bandingkan pola historis dengan arah prakiraan model untuk mendukung antisipasi harga.")
    kat = core.katalog_model()
    nama = {v: k for k, v in kat.nama_tampil.items()}
    with st.container(border=True):
        a, b, c, d = st.columns([1, 1, 1.2, 1.2], vertical_alignment="bottom")
        kom = a.selectbox("Komoditas", core.KOMODITAS, key="f_kom")
        wil = b.selectbox("Wilayah", ["Nasional"] + sorted(core.wilayah(kom).provinsi), key="f_wil")
        pil = c.selectbox("Model", ["Model rekomendasi"] + list(nama), key="f_model")
        hz = core.HORIZON[d.selectbox("Horizon", list(core.HORIZON), key="f_h")]
    model = None if pil == "Model rekomendasi" else nama[pil]
    fc, model = core.prakiraan(kom, wil, model, hz)
    s = core.seri(kom, wil, 45)
    ak = core.akurasi(kom, wil, hz)
    c1, c2 = st.columns([2.2, 1])
    with c1.container(border=True):
        ui.section(f"{kat.nama_tampil[model]} · {hz} hari kerja", f"Historis & prakiraan {kom}")
        ui.chart(ui.fig_tren(s, fc.yhat, h=430, band=(fc.yhat_bawah, fc.yhat_atas)))
        st.caption("Area oranye: rentang prakiraan 80%. " + kat.deskripsi[model])
    ch = fc.perubahan_pct.iloc[-1]
    arah_txt = "naik" if ch > .5 else "turun" if ch < -.5 else "stabil"
    a_m = ak.loc[model] if model in ak.index else None
    if a_m is not None:
        tambah = (f'<div class="row"><span>Galat uji (MAPE)</span><b>{a_m.mape_pct:.2f}%</b></div>'
                  f'<div class="row"><span>Skill vs Naive</span><b>{a_m.skill_mae_pct:+.1f}%</b></div>')
        warn = "" if a_m.skill_mae_pct > 0 else '<p style="color:#E2B95A">⚠ Model ini tidak mengalahkan Naive pada seri ini; baca arahnya dengan hati-hati.</p>'
    else:
        tambah = warn = ""
    c2.markdown(f"""<div class="card dark"><div class="eyebrow">Ringkasan prakiraan</div>
    <h3>Harga diprakirakan {arah_txt}</h3><p>{kat.nama_tampil[model]} untuk {kom} di {wil}, sampai {tgl(fc.index[-1])}.</p>
    <div class="row"><span>Harga terkini</span><b>{rp(fc.harga_terakhir.iloc[0])}</b></div>
    <div class="row"><span>Harga prakiraan</span><b>{rp(fc.yhat.iloc[-1])}</b></div>
    <div class="row"><span>Rentang 80%</span><b>{rp(fc.yhat_bawah.iloc[-1])} – {rp(fc.yhat_atas.iloc[-1])}</b></div>
    <div class="row"><span>Estimasi perubahan</span><b>{pct(ch)}</b></div>{tambah}{warn}</div>""", unsafe_allow_html=True)
    with st.expander("Bandingkan semua model pada horizon ini"):
        t = ak.sort_values("mape_pct")
        st.dataframe(pd.DataFrame({"Model": t.nama_tampil, "MAPE (%)": t.mape_pct.round(2), "MAE (Rp)": t.mae.round(0),
                                   "Skill vs Naive (%)": t.skill_mae_pct.round(1)}), hide_index=True)
    with st.expander("Tabel nilai prakiraan"):
        st.dataframe(pd.DataFrame({"Tanggal": fc.index.date, "Harga prakiraan": fc.yhat.map(rp),
                                   "Bawah (80%)": fc.yhat_bawah.map(rp), "Atas (80%)": fc.yhat_atas.map(rp)}), hide_index=True)


# ------------------------------------------------------------------ Jelajah Wilayah
def wilayah():
    ui.page_head("Perbandingan wilayah", "Analisis 34 Provinsi",
                 "Bandingkan karakter harga, volatilitas, dan kelompok wilayah secara transparan.")
    urutan = {"Harga tertinggi": ("harga", False), "Harga terendah": ("harga", True),
              "Kenaikan terbesar (bulanan)": ("perubahan_bulanan_pct", False), "Volatilitas tertinggi": ("volatilitas_20h_pct", False)}
    with st.container(border=True):
        a, b, c = st.columns(3)
        kom = a.selectbox("Komoditas", core.KOMODITAS, key="w_kom")
        urut = b.selectbox("Urutkan", list(urutan), key="w_urut")
        cari = c.text_input("Cari provinsi", placeholder="Ketik nama provinsi…", key="w_cari")
    col, asc = urutan[urut]
    w = core.wilayah(kom).sort_values(col, ascending=asc)
    if cari:
        w = w[w.provinsi.str.contains(cari, case=False)]
    cp, cr = core.klaster()

    c1, c2 = st.columns([1.5, 1])
    with c1.container(border=True):
        ui.section("Peringkat provinsi", f"{kom} · {urut.lower()}")
        t = w.head(10)[::-1]
        teks = t[col].map(rp) if col == "harga" else t[col].map(lambda v: pct(v, 2))
        fig = go.Figure(go.Bar(x=t[col], y=t.provinsi, orientation="h", text=teks, textposition="outside", marker_color=ui.EMAS))
        fig.update_xaxes(visible=False, range=[t[col].min() * .9 if col == "harga" else min(0, t[col].min() * 1.3), t[col].max() * 1.18])
        ui.chart(ui.style(fig, 380))
    with c2.container(border=True):
        ui.section("Regional clustering", "Kelompok karakteristik harga")
        sl = kom.lower().replace(" ", "_")
        fig = px.scatter(cp, x=f"level_{sl}", y=f"vol_{sl}", color="klaster_label", hover_name="provinsi",
                         color_discrete_sequence=[ui.HIJAU, ui.ORANYE, ui.EMAS, "#8A6A8F", ui.SAGE])
        fig.update_traces(marker_size=10)
        fig = ui.style(fig, 330)
        fig.update_layout(showlegend=True, legend=dict(orientation="h", y=-0.3, title=None))
        fig.update_xaxes(title=f"Harga {kom} relatif nasional")
        fig.update_yaxes(title="Volatilitas")
        ui.chart(fig)
        st.caption(f"K-Means, k = {int(cp.k.iloc[0])}. Klaster dibentuk dari harga dan volatilitas kelima komoditas, "
                   f"bukan {kom} saja. Silhouette rata-rata {cp.silhouette.mean():.2f}"
                   f"{' (struktur klaster lemah; tafsirkan hati-hati)' if cp.silhouette.mean() < .25 else ''}.")
    with st.expander("Anggota tiap klaster"):
        st.dataframe(cr[["klaster", "label", "n_provinsi", "provinsi", "komoditas_pembeda"]], hide_index=True)

    tren = core.pivot(kom).tail(60)
    kl = cp.set_index("provinsi").klaster_label
    st.dataframe(pd.DataFrame({
        "Provinsi": w.provinsi, "Harga terbaru": w.harga.map(rp), "vs nasional": w.selisih_vs_nasional_pct.map(pct),
        "Perubahan bulanan": w.perubahan_bulanan_pct.map(pct), "Volatilitas 20h": w.volatilitas_20h_pct.round(2),
        "Klaster": w.provinsi.map(kl), "Status": w.status.map(IKON), "Data": w.status_data,
        "Tren 60 hari": w.provinsi.map(lambda p: tren[p].tolist())}),
        hide_index=True, height=520, column_config={"Tren 60 hari": st.column_config.LineChartColumn(width="medium")})


# ------------------------------------------------------------------ Pantau Lonjakan
def lonjakan():
    ui.page_head("Monitoring risiko", "Peringatan Perubahan Harga",
                 "Status peringatan dini dari lonjakan historis (IQR) dan prakiraan model, per komoditas dan provinsi.")
    t1, t2 = st.tabs(["Status saat ini", "Episode & hari besar"])
    with t1:
        a = core.peringatan()
        with st.container(border=True):
            c1, c2 = st.columns(2)
            kom = c1.multiselect("Komoditas", core.KOMODITAS, default=core.KOMODITAS, key="l_kom")
            pil = c2.multiselect("Status", list(IKON), default=["Waspada", "Siaga"], key="l_status")
        a = a[a.komoditas.isin(kom)]
        desc = {"Normal": "Tidak ada lonjakan dan tidak ada kenaikan yang diprakirakan.",
                "Waspada": "Ada indikasi kenaikan atau lonjakan.", "Siaga": "Kenaikan memerlukan perhatian lebih."}
        vc = a.status.value_counts()
        for col, (k, d) in zip(st.columns(3), desc.items()):
            col.markdown(f'<div class="card" style="border-top:4px solid {ui.STATUS_WARNA[k]}"><h3>{k}</h3>'
                         f'<div class="big">{vc.get(k, 0)}</div><span class="muted">{d}</span></div>', unsafe_allow_html=True)
        t = a[a.status.isin(pil)].sort_values(["tingkat", "kenaikan_prakiraan_maks_pct"], ascending=False)
        tren = {k: core.pivot(k).tail(30) for k in kom}
        st.dataframe(pd.DataFrame({
            "Komoditas": t.komoditas, "Provinsi": t.provinsi, "Status": t.status.map(IKON), "Alasan": t.alasan,
            "Harga": t.harga_terakhir.map(rp), "Prakiraan maks. naik": t.kenaikan_prakiraan_maks_pct.map(pct),
            "Catatan kualitas": t.catatan_kualitas.fillna(""),
            "Tren 30 hari": [tren[k][p].tolist() for k, p in zip(t.komoditas, t.provinsi)]}),
            hide_index=True, height=560, column_config={"Tren 30 hari": st.column_config.LineChartColumn(width="medium")})
        st.caption(f"{len(t)} pasangan komoditas × provinsi. Prakiraan dari model terpilih tiap seri; bila model tidak "
                   "mengalahkan Naive, catatan kualitas menandainya.")
    with t2:
        ep = core.tbl("lonjakan_episode")
        kom2 = st.selectbox("Komoditas", core.KOMODITAS, key="l_kom2")
        e = ep[ep.komoditas == kom2]
        c1, c2 = st.columns(2)
        with c1.container(border=True):
            ui.section("Episode lonjakan", f"Jumlah episode per bulan · {kom2}")
            b = e.groupby("bulan").size().reindex(range(1, 13), fill_value=0)
            fig = go.Figure(go.Bar(x=["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"],
                                   y=b.values, marker_color=ui.ORANYE))
            ui.chart(ui.style(fig, 300))
        with c2.container(border=True):
            ui.section("Efek hari besar", f"Peluang lonjakan menjelang hari besar · {kom2}")
            h = core.tbl("efek_hari_besar")
            h = h[h.komoditas == kom2]
            st.dataframe(pd.DataFrame({"Hari besar": h.hari_besar, "Peluang dalam jendela": h.peluang_dalam_pct.round(1).map(lambda v: f"{v}%"),
                                       "Di luar": h.peluang_luar_pct.round(1).map(lambda v: f"{v}%"), "Lift": h.lift.round(2),
                                       "Kesimpulan": h.kesimpulan}), hide_index=True)
        st.dataframe(e.sort_values("tanggal_puncak", ascending=False).head(100)[
            ["provinsi", "tanggal_awal", "tanggal_akhir", "n_hari_lonjakan", "puncak_ret_5_pct", "hari_besar_menjelang", "fase"]],
            hide_index=True, height=320)


# ------------------------------------------------------------------ Dapur Data
TAHAP = [("Extract", "Python ingestion", "Selesai", "Mengambil harga PIHPS, kalender hari besar, dan peta GeoJSON (extract_harga/kalender/geo.py)."),
         ("Raw Storage", "PostgreSQL · raw", "Selesai", "Data mentah dimuat apa adanya beserta _source_file dan _ingested_at (load_raw.py)."),
         ("Transform", "6 proses", "Selesai", "Cleaning, deduplikasi, standardisasi, missing value, normalisasi, join; lalu quality gate (transform.py)."),
         ("Feature Engineering", "Fitur analitis", "Selesai", "Membangun schema features untuk pemodelan (feature_engineering.py)."),
         ("Modelling", "6 model + analitik", "Selesai", "Prakiraan 6 model, ranking, clustering, deteksi lonjakan IQR, dan status peringatan (modelling_01–05)."),
         ("Load", "Serving layer", "Selesai", "Tabel siap pakai di schema serving + paket CSV data/serving/, dimuat atomik (load_serving.py)."),
         ("Quality Check", "Validasi akhir", "Selesai", "Audit kelengkapan, validitas, kesegaran, konsistensi, rekonsiliasi, kewajaran, dan kontrak aplikasi (quality_check.py)."),
         ("Application", "Streamlit", "Berjalan", "Dashboard ini, membaca paket serving.")]
LANGKAH = [("Cleaning", "Rapikan teks, ubah tipe data, harga ≤ 0 dijadikan kosong."),
           ("Deduplikasi", "Kunci tanggal + komoditas + provinsi."),
           ("Standardisasi", "Nama provinsi disamakan dengan GeoJSON."),
           ("Missing value", "Forward-fill maksimal 7 hari, ditandai di jenis_data."),
           ("Normalisasi", "harga_minmax dan harga_zscore per komoditas × provinsi."),
           ("Join", "Fakta + komoditas + kalender + provinsi (geo_id).")]
DIMENSI = {"KLP": "Kelengkapan", "VAL": "Validitas", "SGR": "Kesegaran", "KON": "Konsistensi",
           "REK": "Rekonsiliasi hulu", "KWJ": "Kewajaran", "APP": "Kontrak aplikasi"}


def dapur():
    ui.page_head("Arsitektur big data", "Dari data mentah menjadi keputusan",
                 "Scheduled batch processing yang transparan, terukur, dan dapat ditelusuri di setiap tahap.")
    inf, mf, q = core.info(), core.manifest(), core.kualitas()
    lolos, n_warn = _cek_pipeline()
    n = f"{mf.get('tabel', {}).get('harga_harian', {}).get('baris', 0):,}".replace(",", ".")
    ui.kpis([("Total observasi harga", n, f"{tgl(inf.riwayat_mulai)} – {tgl(inf.tanggal_data_terakhir)}", ""),
             ("Status pipeline", "Completed" if lolos else "Perlu dicek", "extract → quality check", ""),
             ("Eksekusi terakhir", inf.dimuat_pada.strftime("%d-%m-%Y %H:%M"), "waktu muat serving", ""),
             ("Data quality", "Lolos" if lolos else "Gagal", f"{len(q)} pemeriksaan · {n_warn} peringatan", "")])
    with st.container(border=True):
        pilih = st.segmented_control("Tahap", [t[0] for t in TAHAP], default="Extract", key="d_tahap",
                                     label_visibility="collapsed") or "Extract"
        html('<div class="flow">' + "".join(f'<div class="{"on" if n_ == pilih else ""}"><small>{i}</small><b>{n_}</b>{sub}</div>'
                                            for i, (n_, sub, _, _) in enumerate(TAHAP, 1)) + "</div>")
        i, (n_, sub, stt, d) = next((i, t) for i, t in enumerate(TAHAP, 1) if t[0] == pilih)
        html(f'<div class="card sand"><div class="eyebrow">Tahap terpilih · {i:02d}</div><h3>{n_}</h3><p>{d}</p>'
             f'<span class="muted">Mode: scheduled batch (hari kerja 15:00 WIB, Airflow) · Status: <b>{stt}</b></span></div>')
    html('<div class="flow">' + "".join(f'<div><small>{i:02d}</small><b>{n_}</b>{d}</div>' for i, (n_, d) in enumerate(LANGKAH, 1)) + "</div>")

    c1, c2 = st.columns(2)
    with c1.container(border=True):
        ui.section("Pemeriksaan kualitas", "Hasil per dimensi")
        r = q.assign(dim=q.dimensi.map(DIMENSI)).groupby(["dim", "status"]).size().unstack(fill_value=0)
        fig = px.bar(r.reset_index().melt("dim", var_name="status", value_name="n"), x="n", y="dim", color="status", orientation="h",
                     color_discrete_map={"OK": ui.SAGE, "PERINGATAN": ui.EMAS, "INFO": "#B9CDAE", "GAGAL": "#B23A2E"})
        fig = ui.style(fig, 300)
        fig.update_layout(showlegend=True, legend=dict(orientation="h", y=-0.2, title=None))
        ui.chart(fig)
    with c2.container(border=True):
        ui.section("Tabel serving", f"{len(mf.get('tabel', {}))} tabel · {mf.get('ukuran_paket_mb', '–')} MB")
        st.dataframe(pd.DataFrame([{"Tabel": k, "Baris": v["baris"], "Kolom": v["kolom"], "Kunci": ", ".join(v["kunci"])}
                                   for k, v in mf.get("tabel", {}).items()]), hide_index=True, height=300)
    perlu = q[q.status.isin(["PERINGATAN", "GAGAL"])]
    if len(perlu):
        st.markdown("##### Perlu diperhatikan")
        st.dataframe(perlu[["kode", "pemeriksaan", "status", "detail"]], hide_index=True)
    with st.expander("Semua pemeriksaan kualitas"):
        st.dataframe(q[["kode", "dimensi", "pemeriksaan", "tingkat", "status", "detail"]], hide_index=True, height=420)
