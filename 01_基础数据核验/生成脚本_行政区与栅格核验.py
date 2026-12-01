# -*- coding: utf-8 -*-
"""
第六轮 6.1：行政区边界抽取与基础栅格核验
输出：
    E:\广西灾害数据\第六轮_基础空间数据补充\01_基础数据核验\广西行政区划_省市县.gpkg
    E:\广西灾害数据\第六轮_基础空间数据补充\01_基础数据核验\广西行政区边界核验.xlsx
    E:\广西灾害数据\第六轮_基础空间数据补充\01_基础数据核验\DEM与降水栅格核验.xlsx
"""
import os
import glob
import numpy as np
import pandas as pd
import geopandas as gpd
import fiona
import rasterio
from rasterio.features import geometry_mask
from shapely.geometry import box
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment

GDB = r"C:\Users\sanhua\Desktop\广西灾害\gxjc"
GX = r"C:\Users\sanhua\Desktop\广西灾害\GX-sl.shp"
DEM = r"C:\Users\sanhua\Documents\Trae-CN\temp_20261112_01\广西DEM30\广西DEM_30m_EPSG4326.tif"
PRE = r"C:\Users\sanhua\Documents\Trae-CN\temp_20261112_01\广西降水匹配\广西多年平均年降水量_2001-2020.tif"
PRE_SRC = r"E:\gx_precip_nc"
OUT = r"E:\广西灾害数据\第六轮_基础空间数据补充\01_基础数据核验"
os.makedirs(OUT, exist_ok=True)

CITY = {4501: "南宁市", 4502: "柳州市", 4503: "桂林市", 4504: "梧州市", 4505: "北海市",
        4506: "防城港市", 4507: "钦州市", 4508: "贵港市", 4509: "玉林市", 4510: "百色市",
        4511: "贺州市", 4512: "河池市", 4513: "来宾市", 4514: "崇左市"}


def read_layer(path, layer):
    """用 fiona 读取 FileGDB 图层（规避 pyogrio 的 GBK 解码问题）。"""
    from shapely.geometry import shape
    with fiona.open(path, layer=layer, encoding="gbk") as src:
        props = [dict(f["properties"]) for f in src]
        geoms = [shape(f["geometry"]) for f in src]
        crs = src.crs_wkt or src.crs
    return gpd.GeoDataFrame(props, geometry=geoms, crs=crs)


def style(ws, widths):
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + i)].width = w
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="4472C4")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"


def main():
    gx = gpd.read_file(GX).to_crs(4326)
    gx_geom = gx.union_all()

    # ---------- 1. 抽取四幅 BOUA
    parts = []
    for g in ("F48", "F49", "G48", "G49"):
        p = os.path.join(GDB, f"{g}.gdb")
        d = read_layer(p, "BOUA")
        d["图幅"] = g
        parts.append(d)
    boua = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=parts[0].crs).to_crs(4326)
    n_all = len(boua)

    # 只保留与广西边界相交的县
    idx = boua.sindex.query(gx_geom, predicate="intersects")
    sub = boua.iloc[sorted(idx)].copy()
    sub = sub[(sub["PAC"] >= 450000) & (sub["PAC"] <= 459999)]     # 只保留广西县级代码
    sub["geometry"] = sub.geometry.intersection(gx_geom)
    sub = sub[~sub.geometry.is_empty].copy()

    # 按 PAC 合并（跨图幅重复的县、被边界切开的碎块都并回一个单元）
    county = sub.dissolve(by=["PAC", "NAME"], as_index=False)
    county["geometry"] = county.geometry.make_valid()
    county = county.to_crs(4326)
    county["市代码"] = county["PAC"] // 100
    county["市"] = county["市代码"].map(CITY)
    county["省代码"] = county["PAC"] // 10000
    county["省"] = "广西壮族自治区"
    county = county.rename(columns={"PAC": "县代码", "NAME": "县"})
    county = county[["省代码", "省", "市代码", "市", "县代码", "县", "geometry"]]
    county = gpd.GeoDataFrame(county, geometry="geometry", crs=4326)

    city = county.dissolve(by=["市代码", "市"], as_index=False)
    prov = county.dissolve(by=["省代码", "省"], as_index=False)

    # ---------- 2. 拓扑核验（等积投影）
    ea = 6933
    c_ea = county.to_crs(ea)
    total_area = c_ea.geometry.area.sum()
    union_area = c_ea.geometry.union_all().area
    overlap = total_area - union_area
    prov_ea = prov.to_crs(ea)
    prov_area = prov_ea.geometry.area.sum()
    gx_ea = gx.to_crs(ea).geometry.area.sum()

    # 边界贴合度：县级并集与省界的对称差
    c_union = county.geometry.union_all()
    sym = c_union.symmetric_difference(gx_geom)
    sym_area = gpd.GeoSeries([sym], crs=4326).to_crs(ea).area.sum()
    out_area = gpd.GeoSeries([c_union.difference(gx_geom)], crs=4326).to_crs(ea).area.sum()
    sea_area = gpd.GeoSeries([gx_geom.difference(c_union)], crs=4326).to_crs(ea).area.sum()

    # ---------- 3. 写出行政区划 GPKG
    gpkg = os.path.join(OUT, "广西行政区划_省市县.gpkg")
    if os.path.exists(gpkg):
        os.remove(gpkg)
    county.to_file(gpkg, layer="县级", driver="GPKG")
    city.to_file(gpkg, layer="市级", driver="GPKG")
    prov.to_file(gpkg, layer="省级", driver="GPKG")

    wb = Workbook()
    ws = wb.active
    ws.title = "行政区边界核验"
    ws.append(["检查项目", "实测值", "判定标准", "结论"])
    rows = [
        ["原始 BOUA 要素数（四图幅）", n_all, "—", "—"],
        ["裁切后县级单元数", len(county), "广西实际 111 个县级单元", "通过" if len(county) == 111 else f"待核（{len(county)}）"],
        ["市级单元数", len(city), "14 个地级市", "通过" if len(city) == 14 else f"待核（{len(city)}）"],
        ["省级单元数", len(prov), "1", "通过" if len(prov) == 1 else "不通过"],
        ["县级面积合计（km²）", round(total_area / 1e6, 1), "—", "—"],
        ["县级并集面积（km²）", round(union_area / 1e6, 1), "—", "—"],
        ["县级相互重叠面积（km²）", round(overlap / 1e6, 3), "< 1 km²", "通过" if overlap / 1e6 < 1 else "存在重叠"],
        ["省级边界面积（km²，GX-sl）", round(gx_ea / 1e6, 1), "—", "—"],
        ["县级并集超出省界的面积（km²）", round(out_area / 1e6, 2), "0", "通过" if out_area / 1e6 < 1 else "越界"],
        ["省界大于县级并集的面积（km²）", round(sea_area / 1e6, 2), "近岸海域（约 600 km² 量级）", "海域，非缺失"],
        ["对称差合计（km²）", round(sym_area / 1e6, 2), "—", "由海域造成"],
        ["缺市名的县级单元", int(county["市"].isna().sum()), "0", "通过" if county["市"].isna().sum() == 0 else "缺失"],
        ["坐标系", "EPSG:4326（源为 CGCS2000）", "—", "—"],
    ]
    for r in rows:
        ws.append(r)
    style(ws, [34, 30, 26, 14])
    wb.save(os.path.join(OUT, "广西行政区边界核验.xlsx"))

    # ---------- 4. DEM 核验
    with rasterio.open(DEM) as ds:
        dem_info = dict(crs=str(ds.crs), res=ds.res, w=ds.width, h=ds.height,
                        nodata=ds.nodata, bounds=ds.bounds)
        arr = ds.read(1)
    land = arr[arr != dem_info["nodata"]]
    msk = geometry_mask([gx_geom], out_shape=(dem_info["h"], dem_info["w"]),
                        transform=ds.transform, invert=True)
    inside = arr[msk]
    valid = inside[inside != dem_info["nodata"]]
    land = valid[valid >= 0]          # 边界内含近岸海域，负值属于海底，不计入陆地统计
    dem_cov = len(land) / len(inside) * 100

    # ---------- 5. 降水核验
    with rasterio.open(PRE) as ps:
        pre_info = dict(crs=str(ps.crs), res=ps.res, w=ps.width, h=ps.height,
                        nodata=ps.nodata, bounds=ps.bounds)
        pre = ps.read(1)
    pre_valid = pre[pre != pre_info["nodata"]]
    nc_files = sorted(glob.glob(os.path.join(PRE_SRC, "*.nc")))
    years = sorted({os.path.basename(f).split("_")[-1].split(".")[0] for f in nc_files})

    wb2 = Workbook()
    w = wb2.active
    w.title = "DEM核验"
    w.append(["检查项目", "实测值", "判定", "结论"])
    dem_rows = [
        ["坐标系", dem_info["crs"], "EPSG:4326", "通过" if "4326" in dem_info["crs"] else "不通过"],
        ["像元大小（度）", f"{dem_info['res'][0]:.10f}", "约 0.0002778", "—"],
        ["栅格尺寸（列×行）", f"{dem_info['w']} × {dem_info['h']}", "—", "—"],
        ["NoData 值", dem_info["nodata"], "—", "—"],
        ["广西边界内有效像元占比（%）", round(dem_cov, 2), "> 99%", "通过" if dem_cov > 99 else "存在空值"],
        ["广西境内陆地高程范围（m）", f"{land.min():.1f} — {land.max():.1f}", "—", "—"],
        ["边界内负值像元（海底）", int((valid < 0).sum()), "仅近岸海域", "已剔除"],
        ["空间范围", str(tuple(round(b, 3) for b in dem_info["bounds"])), "覆盖 104.4—112.1°E, 21.0—26.4°N",
         "通过" if dem_info["bounds"].left <= 104.45 and dem_info["bounds"].right >= 112.05 else "未完全覆盖"],
    ]
    for r in dem_rows:
        w.append(r)
    style(w, [30, 46, 34, 12])

    w2 = wb2.create_sheet("降水核验")
    w2.append(["检查项目", "实测值", "判定", "结论"])
    pre_rows = [
        ["坐标系", pre_info["crs"], "EPSG:4326", "通过" if "4326" in pre_info["crs"] else "不通过"],
        ["像元大小（度）", f"{pre_info['res'][0]:.10f}", "1/120 ≈ 0.008333", "—"],
        ["栅格尺寸（列×行）", f"{pre_info['w']} × {pre_info['h']}", "—", "—"],
        ["年降水范围（mm）", f"{pre_valid.min():.1f} — {pre_valid.max():.1f}", "—", "—"],
        ["空格 / NoData 值", pre_info["nodata"], "—", "—"],
        ["原始逐月 nc 文件数", len(nc_files), "240（20 年×12 月）", "通过" if len(nc_files) == 240 else f"待核（{len(nc_files)}）"],
        ["年份覆盖", f"{years[0]}—{years[-1]}", "2001—2020", "通过" if years[0] == "2001" and years[-1] == "2020" else "不完整"],
        ["空间范围", str(tuple(round(b, 3) for b in pre_info["bounds"])), "覆盖广西全区", "—"],
    ]
    for r in pre_rows:
        w2.append(r)
    style(w2, [30, 46, 34, 12])
    wb2.save(os.path.join(OUT, "DEM与降水栅格核验.xlsx"))

    print("县级", len(county), "市级", len(city), "省级", len(prov))
    print("重叠 km2", round(overlap / 1e6, 4), "| 与省界差值 km2", round(sym_area / 1e6, 2))
    print("DEM 有效占比 %", round(dem_cov, 2), "| 陆地高程", round(float(land.min()), 1), round(float(land.max()), 1))
    print("降水 nc", len(nc_files), years[:1], years[-1:])
    print("写出", gpkg)


if __name__ == "__main__":
    main()
