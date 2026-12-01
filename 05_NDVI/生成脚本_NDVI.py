# -*- coding: utf-8 -*-
"""
第六轮 6.5：MOD13Q1 NDVI（2001—2020 年 4—9 月生长季）多年平均
数据源：Microsoft Planetary Computer（MODIS 061 MOD13Q1，250 m，16 天）
输出：E:\广西灾害数据\第六轮_基础空间数据补充\05_NDVI\广西多年平均生长季NDVI_2001-2020.tif
"""
import os
import sys
import json
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import rasterio
from rasterio.warp import reproject, Resampling, transform_bounds
from rasterio.windows import from_bounds

BASE = r"E:\广西灾害数据\第六轮_基础空间数据补充\05_NDVI"
WORK = r"E:\广西灾害数据\第六轮_基础空间数据补充\_work\ndvi_yearly"
GX = r"C:\Users\sanhua\Desktop\广西灾害\GX-sl.shp"
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
SIGN = "https://planetarycomputer.microsoft.com/api/sas/v1/sign?href="
TILES = ("h27v06", "h28v06")
RES = 0.0025          # 约 250 m
BOUNDS = (104.40, 20.85, 112.10, 26.40)

os.makedirs(BASE, exist_ok=True)
os.makedirs(WORK, exist_ok=True)

# 目标网格（EPSG:4326）
W = int(round((BOUNDS[2] - BOUNDS[0]) / RES))
H = int(round((BOUNDS[3] - BOUNDS[1]) / RES))
DST_T = rasterio.transform.from_origin(BOUNDS[0], BOUNDS[3], RES, RES)


def search(year, month_from=4, month_to=9):
    q = {
        "collections": ["modis-13Q1-061"],
        "bbox": list(BOUNDS),
        "datetime": f"{year}-{month_from:02d}-01/{year}-{month_to:02d}-30",
        "limit": 300,
    }
    req = urllib.request.Request(
        STAC + "/search", data=json.dumps(q).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        d = json.load(r)
    out = []
    for f in d.get("features", []):
        if not f["id"].startswith("MOD13Q1"):
            continue
        if any(t in f["id"] for t in TILES):
            out.append((f["id"], f["assets"]["250m_16_days_NDVI"]["href"]))
    return sorted(out)


def sign(href, tries=6):
    last = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(SIGN + urllib.parse.quote(href, safe=""), timeout=60) as r:
                return json.load(r)["href"]
        except Exception as e:
            last = e
            time.sleep(2 + 3 * i)
    raise last


def read_one(item):
    _, url = item
    env = rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                       GDAL_HTTP_MULTIPLEX="YES", GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES")
    with env, rasterio.open(url) as ds:
        b = transform_bounds("EPSG:4326", ds.crs, *BOUNDS, densify_pts=21)
        win = from_bounds(*b, transform=ds.transform).round_offsets().round_lengths()
        win = win.intersection(rasterio.windows.Window(0, 0, ds.width, ds.height))
        a = ds.read(1, window=win).astype("float32")
        src_t = ds.window_transform(win)
        src_crs = ds.crs
        nod = ds.nodata
    a[(a < -2000) | (a > 10000)] = np.nan
    if nod is not None:
        a[a == nod] = np.nan
    a *= 1e-4
    dst = np.full((H, W), np.nan, dtype="float32")
    reproject(a, dst, src_transform=src_t, src_crs=src_crs,
              dst_transform=DST_T, dst_crs="EPSG:4326",
              resampling=Resampling.nearest, src_nodata=np.nan, dst_nodata=np.nan)
    return dst


def year_mean(year):
    items = search(year)
    if not items:
        return None, 0
    signed = []
    for it in items:
        try:
            signed.append((it[0], sign(it[1])))
        except Exception as e:
            print("  签名失败", it[0][:30], e)
        time.sleep(0.35)
    acc = np.zeros((H, W), dtype="float64")
    cnt = np.zeros((H, W), dtype="float32")
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(read_one, it): it for it in signed}
        for fu in as_completed(futs):
            try:
                d = fu.result()
            except Exception as e:
                print("  跳过", futs[fu][0][:30], e)
                continue
            ok = np.isfinite(d)
            acc[ok] += d[ok]
            cnt[ok] += 1
    m = np.where(cnt > 0, acc / np.maximum(cnt, 1), np.nan).astype("float32")
    prof = dict(driver="GTiff", height=H, width=W, count=1, dtype="float32",
                crs="EPSG:4326", transform=DST_T, nodata=-9999, compress="deflate")
    out = os.path.join(WORK, f"ndvi_{year}.tif")
    with rasterio.open(out, "w", **prof) as ds:
        ds.write(np.where(np.isfinite(m), m, -9999).astype("float32"), 1)
    return out, len(items)


def main():
    y0, y1 = int(sys.argv[1]), int(sys.argv[2])
    for y in range(y0, y1 + 1):
        if os.path.exists(os.path.join(WORK, f"ndvi_{y}.tif")):
            print(y, "已存在，跳过")
            continue
        out, n = year_mean(y)
        print(y, "合成数", n, "->", out)


if __name__ == "__main__":
    main()
