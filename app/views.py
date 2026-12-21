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


MODE_PETA = ["Tingkat harga", "Status peringatan", "Klaster K-Means", "Klaster AHC"]


def _peta_mode(key, default):
    return st.segmented_control("Tampilan peta", MODE_PETA, default=default,
                                key=key, label_visibility="collapsed") or default


def _peta(kom, p, pilih=None, mode="Tingkat harga", h=470, zoom=3.4):
    d = core.peta_df(kom)
    d["perubahan"] = d[f"perubahan_{p}_pct"]
    cp, _ = core.klaster()
    for kol, src in (("kl_kmeans", "klaster_kmeans"), ("kl_ahc", "klaster_hierarki")):
        d[kol] = d.provinsi.map(cp.set_index("provinsi")[src].map(lambda q: f"Klaster {q}"))
    ui.chart(ui.fig_peta(d, core.geojson(), mode, pilih=pilih, h=h, zoom=zoom))
    n_stale = int((d.status_data == "Tidak update").sum())
    if mode.startswith("Klaster"):
        st.caption("Warna = klaster provinsi (dibentuk dari harga dan volatilitas lima komoditas). Gelap: provinsi tanpa data.")
    else:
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

    slot_komoditas = st.container()  # diisi di bawah, setelah filter periode dibaca; tampil tepat di bawah banner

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

    c1, c2 = st.columns([1.3, 1])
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
    seg = "".join(f'<div style="flex:{kt[f"n_{k.lower()}"]};background:{ui.STATUS_WARNA[k]}"></div>' for k in IKON)
    leg = " ".join(f'<span class="muted">■ {k} <b>{int(kt[f"n_{k.lower()}"])}</b></span>' for k in IKON)
    c2.markdown(f"""<div class="card"><h3>Peringatan aktif</h3><div class="big up">{int(kt.n_waspada + kt.n_siaga)}</div>
    <span class="muted">dari {int(kt.n_provinsi)} provinsi berstatus Waspada atau Siaga
    (status nasional: <b>{kt.status_nasional}</b>).</span><div class="bar">{seg}</div>{leg}</div>""", unsafe_allow_html=True)

    tinggi = 740  # kotak peta dan kotak kenaikan tertinggi sama tinggi
    c1, c2 = st.columns([2.3, 1])
    with c1.container(border=True, height=tinggi):
        ui.section("Sebaran kondisi", f"{kom} · per provinsi")
        mode = _peta_mode("b_map", "Tingkat harga")
        _peta(kom, p, mode=mode, h=500, zoom=3.15)
    naik = w[w[f"arah_{p}"] == "naik"].nlargest(8, f"perubahan_{p}_pct")
    items = "".join(f'<div class="row"><div><b>{x.provinsi}</b><br><span class="muted">{kom} · {rp(x.harga)}</span></div>'
                    f'<div style="text-align:right">{ui.badge(x.status)}<br><b>{pct(x[f"perubahan_{p}_pct"])}</b></div></div>'
                    for _, x in naik.iterrows())
    with c2.container(border=True, height=tinggi, key="dark_naik"):
        html(f'<h3 class="sec">Kenaikan tertinggi · {per.lower()}</h3>{items or "<p>Tidak ada provinsi yang naik.</p>"}')

    with st.container(border=True):
        fc, mdl = core.prakiraan(kom, "Nasional", horizon=5)
        ui.section("Tren nasional", f"Pergerakan dan Prediksi Harga {kom}")
        ui.chart(ui.fig_tren(s, fc.yhat, band=(fc.yhat_bawah, fc.yhat_atas)))
        st.caption(f"Garis putus-putus: prakiraan 5 hari kerja sampai {tgl(fc.index[-1])} dengan rentang 80% "
                   f"(model {core.katalog_model().nama_tampil[mdl]}).")

    with slot_komoditas, st.container(border=True):
        ui.section("5 komoditas utama", "Perubahan Harga Rata-rata Nasional")
        for col, k in zip(st.columns(5), core.KOMODITAS):
            r = core.kartu().loc[k]
            with col.container(border=True):
                html(f"<b>{k}</b>")
                ui.chart(ui.fig_spark(core.seri(k, "Nasional", 30)), key=f"sp_{k}")
                html(f'<span class="muted">{rp(r.harga_nasional_rp)}/kg</span><br>'
                     f'<b class="{arah(r[f"perubahan_{p}_pct"])}">{pct(r[f"perubahan_{p}_pct"])}</b> '
                     f'<span class="muted">{per.lower()}</span>')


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
            n = core.seri(c)
            return (n.iloc[-1] / n[n.index <= n.index[-1] - pd.Timedelta(days=365)].iloc[-1] - 1) * 100
        cmp = pd.Series({c: y1(c) for c in core.KOMODITAS})[::-1]
        fig = go.Figure(go.Bar(x=cmp.values, y=cmp.index, orientation="h", text=[pct(v) for v in cmp],
                               textposition="outside", textfont=dict(color="#FFFFFF"),
                               marker_color=[ui.ORANYE if v >= 0 else "#A9C29E" for v in cmp]))
        fig.update_xaxes(visible=False, range=[min(0, cmp.min() * 1.4), cmp.max() * 1.35])
        fig = ui.style(fig, 300, dark=True)
        fig.update_yaxes(tickfont=dict(color="#FFFFFF", size=13))
        ui.chart(fig)
    with c2:
        urut = kt.sort_values("rank_naik_bulanan")
        baris = "".join(
            f'<div class="row"><div><b>{i}. {n}</b><br><span class="muted">{rp(r.harga_nasional_rp)}/kg</span></div>'
            f'<div style="text-align:right">{ui.badge(r.status_nasional)}<br>'
            f'<b class="{arah(r.perubahan_bulanan_pct)}">{pct(r.perubahan_bulanan_pct)}</b></div></div>'
            for i, (n, r) in enumerate(urut.iterrows(), 1))
        html(f'<div class="card sand"><div class="eyebrow">Perubahan harga bulanan</div><h3>Peringkat Komoditas</h3>{baris}'
             f'<p class="muted">Urut dari kenaikan terbesar ke terkecil. Badge: status peringatan nasional.</p></div>')

    w = core.wilayah(kom)
    with st.container(border=True):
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
    bt = core.uji_mundur(kom, wil, model, hz)
    c1, c2 = st.columns([2.2, 1])
    with c1.container(border=True):
        ui.section(f"{kat.nama_tampil[model]} · {hz} hari kerja", f"Historis & prakiraan {kom}")
        ui.chart(ui.fig_tren(s, fc.yhat, h=430, band=(fc.yhat_bawah, fc.yhat_atas), bt=bt, legend=True))
        st.caption(f"Garis ungu putus-putus: prakiraan model yang dibuat {hz} hari kerja sebelumnya (uji mundur), "
                   "dibandingkan dengan harga aktual (garis hijau). Area oranye: rentang prakiraan 80%. " + kat.deskripsi[model])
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


# ------------------------------------------------------------------ Peta & Wilayah
def wilayah():
    ui.page_head("Geospasial & perbandingan wilayah", "Peta & Analisis Wilayah",
                 "Peta harga, klaster wilayah (K-Means dan AHC), dan perbandingan 34 provinsi dalam satu halaman.")
    with st.container(border=True):
        a, b, c = st.columns(3)
        kom = a.selectbox("Komoditas", core.KOMODITAS, key="w_kom")
        w = core.wilayah(kom)
        daftar = sorted(w.provinsi)
        pv = b.selectbox("Provinsi", daftar, index=daftar.index("Jawa Barat") if "Jawa Barat" in daftar else 0, key="w_prov")
        per = c.selectbox("Perubahan harga", list(core.PERIODE), index=2, key="w_per")
    p = core.PERIODE[per]
    x = w[w.provinsi == pv].iloc[0]
    kt = core.kartu().loc[kom]
    cp, cr = core.klaster()
    kp = cp.set_index("provinsi")
    k_n = int(cp.k.iloc[0])

    with st.container(border=True):
        h1, h2 = st.columns([1.2, 1.6])
        with h1:
            ui.section("Sebaran kondisi", f"{kom} · per provinsi")
        with h2:
            mode = st.segmented_control("Tampilan peta", MODE_PETA, default="Tingkat harga", key="w_map",
                                        label_visibility="collapsed") or "Tingkat harga"
        _peta(kom, p, pilih=x.geo_id, mode=mode, h=560, zoom=3.8)

    c1, c2, c3, c4 = st.columns([1, 1, 1.2, 1.3])
    km, ah = kp.klaster_kmeans.get(pv), kp.klaster_hierarki.get(pv)
    c1.markdown(f'<div class="card"><div class="eyebrow">Provinsi terpilih</div><h3>{pv}</h3>{ui.badge(x.status)}'
                f'<p class="muted">K-Means: klaster {km} · AHC: klaster {ah}<br>{x.klaster_label}</p></div>', unsafe_allow_html=True)
    c2.markdown(f'<div class="card"><span class="muted">Harga terkini · {kom}</span><div class="big">{rp(x.harga)}</div>'
                f'<span class="muted">per kg, {tgl(x.tanggal)} · {x.status_data}</span></div>', unsafe_allow_html=True)
    c3.markdown(f"""<div class="card">
    <div class="row"><span>Perubahan {per.lower()}</span><b class="{arah(x[f'perubahan_{p}_pct'])}">{pct(x[f'perubahan_{p}_pct'])}</b></div>
    <div class="row"><span>vs nasional {rp(x.harga_nasional)}</span><b class="{arah(x.selisih_vs_nasional_pct)}">{pct(x.selisih_vs_nasional_pct)}</b></div>
    <div class="row"><span>Peringkat harga</span><b>#{x.rank_termahal} dari {x.jumlah_wilayah}</b></div></div>""", unsafe_allow_html=True)
    with c4.container(border=True):
        html("<b>Tren 90 hari</b>")
        ui.chart(ui.fig_spark(core.seri(kom, pv, 90), h=110), key="w_spark")
    naik = w.nlargest(1, f"perubahan_{p}_pct").iloc[0]
    ui.kpis([("Harga tertinggi", kt.provinsi_termahal, rp(kt.harga_tertinggi), ""),
             ("Harga terendah", kt.provinsi_termurah, rp(kt.harga_terendah), ""),
             (f"Kenaikan terbesar · {per.lower()}", naik.provinsi, pct(naik[f"perubahan_{p}_pct"]), "")], "sand")

    # ---------------- clustering: K-Means dan AHC
    ev = core.klaster_eval().loc[k_n]
    selaras = int(cp.hierarki_selaras_kmeans.sum())
    ui.section("Clustering wilayah", f"K-Means dan Agglomerative Hierarchical Clustering (k = {k_n})")
    ui.kpis([("Jumlah klaster (k)", str(k_n), "dipilih otomatis dari evaluasi", ""),
             ("Silhouette K-Means", f"{ev.silhouette_kmeans:.2f}", f"Davies-Bouldin {ev.davies_bouldin_kmeans:.2f}", ""),
             ("Silhouette AHC", f"{ev.silhouette_hierarki:.2f}", "linkage hierarkis", ""),
             ("Kesesuaian AHC vs K-Means", f"{selaras} dari {len(cp)}", f"provinsi sama · ARI {ev.ari_hierarki_vs_kmeans:.2f}", "")])
    sl = kom.lower().replace(" ", "_")
    c1, c2 = st.columns(2)
    for col, nama, kolom in [(c1, "K-Means", "klaster_kmeans"), (c2, "AHC", "klaster_hierarki")]:
        with col.container(border=True):
            ui.section("Metode", nama)
            d = cp.assign(kl=cp[kolom].map(lambda v: f"Klaster {v}"))
            fig = px.scatter(d, x=f"level_{sl}", y=f"vol_{sl}", color="kl", hover_name="provinsi",
                             category_orders={"kl": sorted(d.kl.unique())},
                             color_discrete_map={f"Klaster {i}": ui.CLUSTER_WARNA[i - 1] for i in range(1, 7)})
            fig.update_traces(marker_size=11)
            fig = ui.style(fig, 340)
            fig.update_layout(showlegend=True, legend=dict(orientation="h", y=-0.3, title=None))
            fig.update_xaxes(title=f"Harga {kom} relatif nasional")
            fig.update_yaxes(title="Volatilitas")
            ui.chart(fig, key=f"sc_{nama}")
            n = cp[kolom].value_counts().sort_index()
            st.caption("Anggota: " + ", ".join(f"klaster {i} = {v}" for i, v in n.items()) + " provinsi.")
    with st.container(border=True):
        ui.section("Dendrogram", "Hasil Agglomerative Hierarchical Clustering (AHC)")
        Z, nama = core.dendrogram_data()
        ui.chart(ui.fig_dendrogram(Z, nama, kp.klaster_hierarki.to_dict(), k_n))
        st.caption("Garis putus-putus menunjukkan titik pemotongan dendrogram menjadi "
                   f"{k_n} klaster; warna cabang sama dengan warna klaster pada peta dan grafik. Cabang abu-abu "
                   "menggabungkan provinsi dari klaster berbeda.")
    st.caption(f"Klaster dibentuk dari harga dan volatilitas kelima komoditas, bukan {kom} saja. Penomoran klaster AHC "
               f"diselaraskan dengan K-Means. Silhouette rata-rata {cp.silhouette.mean():.2f}"
               f"{' (struktur klaster lemah; tafsirkan hati-hati)' if cp.silhouette.mean() < .25 else ''}.")
    with st.expander("Profil dan anggota tiap klaster (K-Means dan AHC)"):
        t_km, t_ahc = st.tabs(["K-Means", "AHC"])
        kolom = ["klaster", "label", "n_provinsi", "provinsi", "komoditas_pembeda"]
        with t_km:
            st.table(cr[kolom].set_index("klaster"))
        with t_ahc:
            st.table(core.profil_klaster("klaster_hierarki")[kolom].set_index("klaster"))
            st.caption("Profil AHC dihitung dengan aturan label yang sama seperti K-Means; nomor klaster diselaraskan.")

    # ---------------- peringkat & tabel provinsi
    urutan = {"Harga tertinggi": ("harga", False), "Harga terendah": ("harga", True),
              "Kenaikan terbesar (bulanan)": ("perubahan_bulanan_pct", False), "Volatilitas tertinggi": ("volatilitas_20h_pct", False)}
    with st.container(border=True):
        a, b = st.columns(2)
        urut = a.selectbox("Urutkan", list(urutan), key="w_urut")
        cari = b.text_input("Cari provinsi", placeholder="Ketik nama provinsi…", key="w_cari")
    col, asc = urutan[urut]
    t = w.sort_values(col, ascending=asc)
    if cari:
        t = t[t.provinsi.str.contains(cari, case=False)]
    with st.container(border=True):
        ui.section("Peringkat provinsi", f"{kom} · {urut.lower()}")
        top = t.head(10)[::-1]
        teks = top[col].map(rp) if col == "harga" else top[col].map(lambda v: pct(v, 2))
        fig = go.Figure(go.Bar(x=top[col], y=top.provinsi, orientation="h", text=teks, textposition="outside", marker_color=ui.EMAS))
        fig.update_xaxes(visible=False, range=[top[col].min() * .9 if col == "harga" else min(0, top[col].min() * 1.3), top[col].max() * 1.18])
        ui.chart(ui.style(fig, 380))
    tren = core.pivot(kom).tail(60)
    st.dataframe(pd.DataFrame({
        "Provinsi": t.provinsi, "Harga terbaru": t.harga.map(rp), "vs nasional": t.selisih_vs_nasional_pct.map(pct),
        "Perubahan bulanan": t.perubahan_bulanan_pct.map(pct), "Volatilitas 20h": t.volatilitas_20h_pct.round(2),
        "K-Means": t.provinsi.map(kp.klaster_kmeans), "AHC": t.provinsi.map(kp.klaster_hierarki),
        "Status": t.status.map(IKON), "Data": t.status_data,
        "Tren 60 hari": t.provinsi.map(lambda q: tren[q].tolist())}),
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
        desc = {"Normal": "Tidak ada lonjakan harga dan tidak ada kenaikan yang diprakirakan.",
                "Waspada": "Ada lonjakan: kenaikan harga 5 hari kerja terakhir melewati batas τ (Q3 + 1,5 × IQR).",
                "Siaga": "Prakiraan model melewati batas τ selama ≥ 3 hari kerja berturut-turut dalam 10 hari ke depan. "
                         "Jika lonjakan dan kenaikan prakiraan terjadi bersamaan, statusnya Siaga."}
        vc = a.status.value_counts()
        for col, (k, d) in zip(st.columns(3), desc.items()):
            col.markdown(f'<div class="card" style="border-top:4px solid {ui.STATUS_WARNA[k]}"><h3>{k}</h3>'
                         f'<div class="big">{vc.get(k, 0)}</div><span class="muted">{d}</span></div>', unsafe_allow_html=True)
        tau = core.tbl("lonjakan_ambang").set_index("komoditas").batas_atas_tau_pct
        st.caption("Batas τ (kenaikan 5 hari kerja, dari data latih 2023–2025): " + " · ".join(
            f"{k} {v:.2f}%".replace(".", ",") for k, v in tau.items()))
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
        k2 = core.kartu().loc[kom2]
        ui.kpis([("Episode lonjakan historis", f"{int(k2.n_episode)}", f"batas lonjakan {k2.batas_atas_tau_pct:.1f}% / 5 hari", ""),
                 ("Provinsi paling sering", k2.provinsi_paling_sering, "", ""), ("Bulan tersering", k2.bulan_tersering, "", ""),
                 ("Menjelang hari besar", f"{k2.porsi_episode_menjelang_hari_besar_pct:.0f}%", "dari seluruh episode", "")], "sand")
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
        ui.section("Riwayat episode", f"Daftar episode lonjakan terbaru · {kom2}")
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
