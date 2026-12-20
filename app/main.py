"""PanganNusa · dashboard harga pangan.  Jalankan dari root repo:  streamlit run app/main.py"""
import streamlit as st

st.set_page_config(page_title="PanganNusa · Food Intelligence", page_icon="🌾", layout="wide")

import ui  # noqa: E402
import views  # noqa: E402

ui.inject_css()
pages = [
    st.Page(views.beranda, title="Beranda", icon=":material/home:", url_path="beranda", default=True),
    st.Page(views.peta, title="Peta Pangan", icon=":material/map:", url_path="peta"),
    st.Page(views.komoditas, title="Jelajah Komoditas", icon=":material/eco:", url_path="komoditas"),
    st.Page(views.prediksi, title="Prediksi Harga", icon=":material/insights:", url_path="prediksi"),
    st.Page(views.wilayah, title="Jelajah Wilayah", icon=":material/groups:", url_path="wilayah"),
    st.Page(views.lonjakan, title="Pantau Lonjakan", icon=":material/warning:", url_path="lonjakan"),
    st.Page(views.dapur, title="Dapur Data", icon=":material/account_tree:", url_path="dapur"),
]
st.navigation(pages, position="top").run()
