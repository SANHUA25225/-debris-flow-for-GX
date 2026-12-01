# -*- coding: utf-8 -*-
"""
第六轮 6.4：土地覆盖（ESA WorldCover 2020 v100，原生 10 m；输出 30 m 与 1 km 两版）
数据源：Microsoft Planetary Computer（集合 esa-worldcover，资产 map）
背景：CLCD（Zenodo / ncdc）与 AWS S3 直连在当前网络均不可达，改用 PC 托管的 ESA WorldCover。
做法：按目标网格分块读取 + 重投影，避免一次性读入整幅 10 m 数据。
输出：
    04_土地覆盖/广西土地覆盖_2020_30m.tif
    04_土地覆盖/广西土地覆盖_2020_1km.tif
    04_土地覆盖/土地覆盖分类面积.csv
    04_土地覆盖/土地覆盖数据说明.md
"""
import os
import json
import time
import urllib.parse
import urllib.request
import numpy as np
import pandas as pd
import geopandas as gpd
import rasterio
from rasterio.warp import reproject, transform_bounds, Resampling
from rasterio.transform import from_origin
from rasterio.windows import from_bounds, Window
from rasterio.features import geometry_mask

OUT = r"E:\广西灾害数据\第六轮_基础空间数据补充\04_土地覆盖"
GX = r"C:\Users\sanhua\Desktop\广西灾害\GX-sl.shp"
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
SIGN = "https://planetarycomputer.microsoft.com/api/sas/v1/sign?href="
BOUNDS = (104.40, 20.85, 112.12, 26.42)
R30 = 0.0002777777778          # 30 m（1/120 的 1/30）
R1K = 1.0 / 120.0              # 1 km
BLK = 2048
ENV = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MULTIPLEX="YES",
           GDAL_HTTP_MAX_RETRY="8", GDAL_HTTP_RETRY_DELAY="3")

CLASS = {10: "林地", 20: "灌丛", 30: "草地", 40: "耕地", 50: "建设用地", 60: "裸地/稀疏植被",
         70: "冰雪", 80: "永久水体", 90: "草本湿地", 95: "红树林", 100: "苔藓/地衣"}

os.makedirs(OUT, exist_ok=True)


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


def search():
    q = {"collections": ["esa-worldcover"], "bbox": list(BOUNDS),
         "datetime": "2020-01-01/2020-12-31", "limit": 100}
    req = urllib.request.Request(STAC + "/search", data=json.dumps(q).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)["features"]


def layer30(gx_geom):
    W = int(round((BOUNDS[2] - BOUNDS[0]) / R30))
    H = int(round((BOUNDS[3] - BOUNDS[1]) / R30))
    T = from_origin(BOUNDS[0], BOUNDS[3], R30, R30)
    path = os.path.join(OUT, "广西土地覆盖_2020_30m.tif")
    prof = dict(driver="GTiff", height=H, width=W, count=1, dtype="uint8", crs="EPSG:4326",
                transform=T, nodata=0, compress="deflate", tiled=True,
                blockxsize=512, blockysize=512, BIGTIFF="IF_SAFER")

    items = search()
    print("检索到", len(items), "景", flush=True)
    opened, mm = {}, (BOUNDS[0], BOUNDS[1], BOUNDS[2], BOUNDS[3])
    for f in items:
        url = sign(f["assets"]["map"]["href"])
        ds = rasterio.open(url, "r", **ENV)
        b = ds.bounds
        if b.right <= mm[0] or b.left >= mm[2] or b.top <= mm[1] or b.bottom >= mm[3]:
            ds.close()
            continue
        opened[f["id"]] = ds
        print("  ", f["id"], ds.bounds, flush=True)
    print("实际使用", len(opened), "景", flush=True)

    tile_info = []
    for tid, ds in opened.items():
        b = ds.bounds
        tile_info.append((tid, b.left, b.bottom, b.right, b.top, ds))

    t0 = time.time()
    nblk = 0
    with rasterio.open(path, "w", **prof) as out:
        for r0 in range(0, H, BLK):
            for c0 in range(0, W, BLK):
                h = min(BLK, H - r0)
                w = min(BLK, W - c0)
                win = Window(c0, r0, w, h)
                Tblk = rasterio.windows.transform(win, T)
                tb = rasterio.windows.bounds(win, T)          # (left, bottom, right, top)
                blk = np.zeros((h, w), dtype="uint8")
                for tid, l, bo, ri, to, ds in tile_info:
                    if ri <= tb[0] or l >= tb[2] or to <= tb[1] or bo >= tb[3]:
                        continue
                    # 只读「块」与「瓦片」的交集，不能读整幅瓦片
                    il, ib, ir, it = max(l, tb[0]), max(bo, tb[1]), min(ri, tb[2]), min(to, tb[3])
                    if ir <= il or it <= ib:
                        continue
                    sw = from_bounds(il, ib, ir, it, transform=ds.transform)
                    c0s = max(int(np.floor(sw.col_off)), 0)
                    r0s = max(int(np.floor(sw.row_off)), 0)
                    c1s = min(int(np.ceil(sw.col_off + sw.width)), ds.width)
                    r1s = min(int(np.ceil(sw.row_off + sw.height)), ds.height)
                    if c1s <= c0s or r1s <= r0s:
                        continue
                    sw = Window(c0s, r0s, c1s - c0s, r1s - r0s)
                    a = ds.read(1, window=sw)
                    st = ds.window_transform(sw)
                    tmp = np.zeros((h, w), dtype="uint8")
                    reproject(a, tmp, src_transform=st, src_crs=ds.crs, dst_transform=Tblk,
                              dst_crs="EPSG:4326", resampling=Resampling.nearest,
                              src_nodata=0, dst_nodata=0)
                    m = (tmp > 0) & (blk == 0)
                    blk[m] = tmp[m]
                    del a, tmp
                msk = geometry_mask([gx_geom], out_shape=(h, w),
                                    transform=Tblk, invert=True)
                blk[~msk] = 0
                out.write(blk, 1, window=win)
                nblk += 1
                if nblk % 20 == 0:
                    print(f"  块 {nblk} / {-(-H // BLK) * -(-W // BLK)}  行 {r0}/{H}  用时 {time.time() - t0:.0f}s", flush=True)
    for ds in opened.values():
        ds.close()
    print("30 m 完成，用时", round(time.time() - t0), "s", flush=True)
    return path, T, W, H


def layer1k(src30, T, gx_geom):
    W1 = int(round((BOUNDS[2] - BOUNDS[0]) / R1K))
    H1 = int(round((BOUNDS[3] - BOUNDS[1]) / R1K))
    T1 = from_origin(BOUNDS[0], BOUNDS[3], R1K, R1K)
    dst1 = np.zeros((H1, W1), dtype="uint8")
    with rasterio.open(src30) as ds:
        a = ds.read(1)
        reproject(a, dst1, src_transform=T, src_crs="EPSG:4326", dst_transform=T1,
                  dst_crs="EPSG:4326", resampling=Resampling.mode, src_nodata=0, dst_nodata=0)
    msk = geometry_mask([gx_geom], out_shape=(H1, W1), transform=T1, invert=True)
    dst1[~msk] = 0
    path = os.path.join(OUT, "广西土地覆盖_2020_1km.tif")
    prof = dict(driver="GTiff", height=H1, width=W1, count=1, dtype="uint8", crs="EPSG:4326",
                transform=T1, nodata=0, compress="deflate")
    with rasterio.open(path, "w", **prof) as d:
        d.write(dst1, 1)
    return path, dst1, H1, W1


def main():
    gx = gpd.read_file(GX).to_crs(4326)
    geom = gx.geometry.union_all()

    tif30, T, W, H = layer30(geom)
    tif1, dst1, H1, W1 = layer1k(tif30, T, geom)

    valid = dst1[dst1 > 0]
    cnt = pd.Series(valid).value_counts().sort_index()
    gx_area = gpd.GeoSeries([geom], crs=4326).to_crs(6933).area.sum() / 1e6
    df = pd.DataFrame({"代码": cnt.index.astype(int),
                       "地类": [CLASS.get(int(c), "未定义") for c in cnt.index],
                       "1km像元数": cnt.values})
    df["占比%"] = (df["1km像元数"] / df["1km像元数"].sum() * 100).round(2)
    df["面积km2"] = (df["1km像元数"] * (gx_area / df["1km像元数"].sum())).round(1)
    df.to_csv(os.path.join(OUT, "土地覆盖分类面积.csv"), index=False, encoding="utf-8-sig")
    print(df.to_string(index=False))

    eff = (dst1 > 0).sum() / (H1 * W1) * 100
    cls = "\n".join(f"| {k} | {v} |" for k, v in CLASS.items())
    rows = "\n".join(f"| {int(r['代码'])} | {r['地类']} | {r['占比%']} | {r['面积km2']} |" for _, r in df.iterrows())
    md = f"""# 土地覆盖数据说明（2020 年）

## 1. 数据来源与取舍

| 方案 | 结果 |
|---|---|
| CLCD 30 m（Zenodo） | 域名无法解析，失败 |
| CLCD 30 m（ncdc.ac.cn） | 连接被重置，失败 |
| ESA WorldCover（AWS S3 直连） | 域名解析间歇失败，瓦片全部 0 字节 |
| **ESA WorldCover（Microsoft Planetary Computer）** | 成功 |

原计划使用武汉大学 CLCD，因网络与登录限制无法获取；改用同为 2020 年、原生 10 m 的 ESA WorldCover v100。
**两者分类体系不同，不可把 CLCD 文献比例直接套用。**

## 2. 产品规格

| 项 | 内容 |
|---|---|
| 产品 | ESA WorldCover 2020 v100（10 m） |
| 原始分辨率 | 0.0000833°（约 10 m） |
| 成果分辨率 | 30 m（最近邻）与 1 km（众数聚合）两版 |
| 坐标系 | EPSG:4326 |
| 范围 | 广西全境，按 GX-sl 边界裁切 |
| 30 m 栅格 | {W} 列 × {H} 行 |
| 1 km 栅格 | {W1} 列 × {H1} 行 |
| 1 km 有效像元占比 | {eff:.1f}% |
| 统计面积（等积投影） | {gx_area:,.1f} km² |
| NoData | 0 |

## 3. 分类体系

| 代码 | 地类 |
|---|---|
{cls}

## 4. 广西分类面积（1 km 版统计）

| 代码 | 地类 | 占比% | 面积 km² |
|---|---|---|---|
{rows}

## 5. 已知限制

1. 11 类体系与 CLCD 的 9 类不同，**不可直接引用 CLCD 文献比例**。
2. 1 km 版由 30 m 众数聚合，混合像元按主导地类取值，会放大林地/耕地面积。
3. 2020 年单期，不能反映 2001—2020 年变化。
4. 30 m 版适合点位缓冲统计；1 km 版适合全区制图与区域对比。
5. 广西近岸海域无 WorldCover 值，边界裁切后为 NoData（0）。
"""
    with open(os.path.join(OUT, "土地覆盖数据说明.md"), "w", encoding="utf-8") as f:
        f.write(md)
    print("写出", tif30, "|", tif1)


if __name__ == "__main__":
    main()
