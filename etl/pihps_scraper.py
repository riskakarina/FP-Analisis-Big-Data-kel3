#!/usr/bin/env python3
"""
Scraper PIHPS Nasional (Bank Indonesia) - Pasar Tradisional, berdasarkan Komoditas.
Halaman: https://www.bi.go.id/hargapangan/TabelHarga/PasarTradisionalKomoditas

Server hanya memberi SATU komoditas per request, jadi script ini meminta
komoditas satu per satu (com_1 ... com_21) dan memberi label nama komoditasnya.

Pemakaian:
    pip install requests pandas
    python pihps_scraper.py                              # 2023-01-01 s/d hari ini, semua provinsi
    python pihps_scraper.py --province-id 0              # hanya agregat nasional
    python pihps_scraper.py --start 2023-01-01 --end 2023-03-31
    python pihps_scraper.py --comcat-id com_1,com_2      # komoditas tertentu saja
    python pihps_scraper.py --chunk month                # pecah per bulan (kalau per tahun gagal)
"""

import argparse
import json
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import requests

BASE = "https://www.bi.go.id/hargapangan"
GRID_URL = f"{BASE}/WebSite/TabelHarga/GetGridDataKomoditas"
TREE_URL = f"{BASE}/WebSite/Home/GetCommoditiesTree"
PAGE_URL = f"{BASE}/TabelHarga/PasarTradisionalKomoditas"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": PAGE_URL,
}

DATE_FORMATS = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d %b %Y", "%d %B %Y")
COM_RE = re.compile(r"com_\d+")
ANY_ID_RE = re.compile(r"(com|cat)_\d+")


def make_session():
    s = requests.Session()
    s.headers.update(HEADERS)
    s.get(PAGE_URL, timeout=30)
    return s


def get_json(session, url, params, retries=4):
    for attempt in range(1, retries + 1):
        try:
            p = {**params, "_": int(time.time() * 1000)}
            r = session.get(url, params=p, timeout=120, allow_redirects=False)
        except requests.RequestException as e:
            wait = 3 * attempt
            print(f"  ! percobaan {attempt}/{retries} gagal: {e} (tunggu {wait}s)")
            time.sleep(wait)
            continue
        if 300 <= r.status_code < 400:
            print(f"  ! redirect ke: {r.headers.get('Location')}  | URL: {r.request.url}")
            return None
        if r.status_code >= 500:
            wait = 3 * attempt
            print(f"  ! HTTP {r.status_code} (tunggu {wait}s)")
            time.sleep(wait)
            continue
        try:
            return r.json()
        except ValueError:
            print(f"  ! respons bukan JSON (HTTP {r.status_code}). URL: {r.request.url}")
            print(f"  ! isi: {r.text[:200]!r}")
            return None
    return None


def parse_price(v):
    if v is None:
        return None
    s = str(v).strip().replace(".", "").replace(",", "")
    return int(s) if s.isdigit() else None


def parse_date(k):
    k = str(k).strip()
    for cand in (k, k[:10]):
        for fmt in DATE_FORMATS:
            try:
                return datetime.strptime(cand, fmt).date()
            except ValueError:
                pass
    return None


def walk_tree(o, found):
    """Cari pasangan id 'com_N' -> nama di struktur JSON apa pun."""
    if isinstance(o, dict):
        ids = [v for v in o.values() if isinstance(v, str) and COM_RE.fullmatch(v)]
        if ids:
            name = None
            for k in ("text", "name", "title", "label", "nama", "Text", "Name"):
                v = o.get(k)
                if isinstance(v, str) and not ANY_ID_RE.fullmatch(v):
                    name = v
                    break
            found[ids[0]] = name or ids[0]
        for v in o.values():
            walk_tree(v, found)
    elif isinstance(o, list):
        for x in o:
            walk_tree(x, found)


def load_commodities(session, outdir, wanted, with_cats=False):
    """Return {com_id: (nama, kategori)}. Format tree: TreeID '9_17' -> com_17, induknya '9' = kategori."""
    found = {}
    cat_found = {}
    tree = get_json(session, TREE_URL, {})
    if tree is not None:
        (outdir / "commodities_tree.json").write_text(
            json.dumps(tree, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        items = tree.get("data", []) if isinstance(tree, dict) else tree
        cats = {
            str(it.get("TreeID")): str(it.get("TreeName", "")).strip()
            for it in items
            if isinstance(it, dict) and not it.get("ParentID")
        }
        for cid, cname in cats.items():
            cat_found["cat_" + cid] = (cname, "Kategori (agregat)")
        for it in items:
            if not isinstance(it, dict):
                continue
            tid = str(it.get("TreeID", ""))
            if it.get("ParentID") and "_" in tid:
                com_id = "com_" + tid.split("_", 1)[1]
                found[com_id] = (
                    str(it.get("TreeName", "")).strip(),
                    cats.get(str(it["ParentID"]), ""),
                )
        if not found:  # format lain: cari pola com_N
            tmp = {}
            walk_tree(tree, tmp)
            found = {k: (v, "") for k, v in tmp.items()}
    if not found:
        print("! Nama komoditas tidak terbaca dari server; pakai kode com_1..com_21 saja.")
        found = {f"com_{i}": (f"com_{i}", "") for i in range(1, 22)}
    if with_cats or any(w.startswith("cat_") for w in wanted):
        found.update(cat_found)
    if wanted:
        found = {k: v for k, v in found.items() if k in wanted}
    return dict(
        sorted(found.items(), key=lambda kv: (kv[0].startswith("cat"), int(kv[0].split("_")[1])))
    )


def chunks(start, end, mode):
    if mode == "year":
        for y in range(start.year, end.year + 1):
            yield max(date(y, 1, 1), start), min(date(y, 12, 31), end)
    else:
        y, m = start.year, start.month
        while date(y, m, 1) <= end:
            nxt = date(y + (m == 12), (m % 12) + 1, 1)
            yield max(date(y, m, 1), start), min(date.fromordinal(nxt.toordinal() - 1), end)
            y, m = nxt.year, nxt.month


def rows_to_long(payload, com_id, com_name, kategori=""):
    rows = payload.get("data", payload) if isinstance(payload, dict) else payload
    out = []
    for row in rows or []:
        for k, v in row.items():
            d = parse_date(k)
            if d:
                out.append(
                    {
                        "tanggal": d.isoformat(),
                        "komoditas_id": com_id,
                        "kategori": kategori,
                        "komoditas": com_name,
                        "wilayah": row.get("name"),
                        "level": row.get("level"),
                        "harga": parse_price(v),
                    }
                )
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default=min(date.today(), date(2026, 12, 31)).isoformat())
    ap.add_argument("--price-type", default="1", help="1=Pasar Tradisional")
    ap.add_argument("--province-id", default="", help="kosong=semua provinsi, 0=agregat nasional, atau ID provinsi")
    ap.add_argument("--comcat-id", default="", help="mis. com_1,com_2 (kosong=semua)")
    ap.add_argument("--kategori", action="store_true", help="sertakan 10 kategori induk (cat_N), mis. Beras=cat_1")
    ap.add_argument("--tipe-laporan", default="1", help="1=harian, 3=bulanan")
    ap.add_argument("--chunk", choices=["year", "month"], default="year")
    ap.add_argument("--out", default="pihps_pasar_tradisional_2023_2026.csv")
    ap.add_argument("--outdir", default="pihps_raw")
    ap.add_argument("--sleep", type=float, default=3.0)
    args = ap.parse_args()

    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    outdir = Path(args.outdir)
    outdir.mkdir(exist_ok=True)
    label = args.province_id if args.province_id != "" else "SEMUA"
    wanted = {c.strip() for c in args.comcat_id.split(",") if c.strip()}

    session = make_session()
    commodities = load_commodities(session, outdir, wanted, args.kategori)
    print(f"{len(commodities)} komoditas:")
    for k, (nm, kat) in commodities.items():
        print(f"  {k} = {nm}  [{kat}]")

    all_rows = []
    periods = list(chunks(start, end, args.chunk))
    total = len(commodities) * len(periods)
    n = 0
    for com_id, (com_name, kategori) in commodities.items():
        for first, last in periods:
            n += 1
            cache = outdir / f"{label}_{com_id}_{first:%Y%m%d}.csv"
            if cache.exists():
                print(f"[{n}/{total}] skip {com_name} {first}")
                old = pd.read_csv(cache)
                old["komoditas"] = com_name
                old["kategori"] = kategori
                all_rows.append(old)
                continue

            params = {
                "price_type_id": args.price_type,
                "comcat_id": com_id,
                "province_id": args.province_id,
                "showKota": "false",
                "showPasar": "false",
                "tipe_laporan": args.tipe_laporan,
                "start_date": first.isoformat(),
                "end_date": last.isoformat(),
            }
            print(f"[{n}/{total}] {com_name}: {first} -> {last}")
            payload = get_json(session, GRID_URL, params)
            time.sleep(args.sleep)
            if payload is None:
                print("  ! dilewati")
                continue
            long_rows = rows_to_long(payload, com_id, com_name, kategori)
            if not long_rows:
                print("  ! kosong / tanggal tak terbaca:", str(payload)[:200])
                continue
            df = pd.DataFrame(long_rows)
            df.to_csv(cache, index=False)
            all_rows.append(df)
            print(f"  ok {len(df)} baris")

    if not all_rows:
        sys.exit("Tidak ada data terkumpul. Kirim log di atas supaya bisa dicek.")

    result = pd.concat(all_rows, ignore_index=True).drop_duplicates()
    result = result[["tanggal", "kategori", "komoditas_id", "komoditas", "wilayah", "level", "harga"]]
    result["harga"] = result["harga"].astype("Int64")
    result = result.sort_values(["komoditas_id", "wilayah", "tanggal"])
    result.to_csv(args.out, index=False, encoding="utf-8-sig")
    print(f"\nSelesai: {len(result)} baris -> {args.out}")


if __name__ == "__main__":
    main()