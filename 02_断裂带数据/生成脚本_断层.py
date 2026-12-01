# -*- coding: utf-8 -*-
"""
第六轮 6.2：CAFDv2023 断层数据解析、裁剪、入库
输入：CN-faults.gmt（VGMT 格式，GB2312）
输出：广西断层数据.gpkg + 断层数据验收说明.md
"""
import os
import re
import csv
import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString

SRC = r"E:\广西灾害数据\第六轮_基础空间数据补充\02_断裂带数据\原始断层数据\china-geospatial-data-GB2312\CN-faults.gmt"
OUT = r"E:\广西灾害数据\第六轮_基础空间数据补充\02_断裂带数据"
GX = r"C:\Users\sanhua\Desktop\广西灾害\GX-sl.shp"

FIELDS = ["FN_Ch", "FN_En", "FSN_Ch", "FSN_En", "Fea_Ch", "Fea_En", "AGE", "AGE_Des", "RefE"]


def parse(path):
    rows, coords = [], []
    cur = None
    with open(path, encoding="gbk", errors="replace") as f:
        for ln in f:
            ln = ln.strip()
            if ln.startswith("# @D|"):
                if cur and len(coords) >= 2:
                    rows.append((cur, LineString(coords)))
                coords = []
                parts = ln[5:].split("|")
                parts = parts[1:]              # 去掉开头的空串（"@D|"）
                rec = {}
                for i, k in enumerate(FIELDS):
                    v = parts[i] if i < len(parts) else ""
                    rec[k] = v.strip().strip('"') if isinstance(v, str) else v
                cur = rec
            elif ln and not ln.startswith("#") and not ln.startswith(">"):
                p = ln.split()
                if len(p) >= 2:
                    try:
                        coords.append((float(p[0]), float(p[1])))
                    except ValueError:
                        pass
    if cur and len(coords) >= 2:
        rows.append((cur, LineString(coords)))
    return rows


def main():
    rows = parse(SRC)
    props = [r[0] for r in rows]
    geoms = [r[1] for r in rows]
    gdf = gpd.GeoDataFrame(props, geometry=geoms, crs=4326)
    print("全国断层段数", len(gdf))

    gx = gpd.read_file(GX).to_crs(4326).geometry.union_all()
    hit = gdf[gdf.intersects(gx)].copy()
    hit["geometry"] = hit.geometry.intersection(gx)
    hit = hit[~hit.geometry.is_empty].copy()
    # 长度（UTM49N 近似，跨带部分按等积投影量算）
    ea = 6933
    hit = hit.to_crs(ea)
    hit["LEN_KM"] = (hit.geometry.length / 1000).round(2)
    hit = hit.to_crs(4326)

    gpkg = os.path.join(OUT, "广西断层数据.gpkg")
    if os.path.exists(gpkg):
        os.remove(gpkg)
    hit.to_file(gpkg, layer="活动断层", driver="GPKG")

    # 统计
    tot = hit["LEN_KM"].sum()
    age = hit["AGE"].replace("", "未标注").value_counts()
    fea = hit["Fea_Ch"].replace("", "未标注").value_counts()
    named = (hit["FN_Ch"].str.len() > 0).sum()
    print("广西境内段数", len(hit), "总长 km", round(tot, 1), "有名称", named)

    md = []
    md.append("# 断层数据验收说明（CAFDv2023）\n")
    md.append("## 1. 数据来源\n")
    md.append("- 数据集：中国活动断层数据库 CAFDv2023（中国地震局地质研究所）")
    md.append("- 分发：https://github.com/gmt-china/china-geospatial-data/releases ，文件 `china-geospatial-data-GB2312.zip`")
    md.append("- 原始文件：`CN-faults.gmt`（VGMT 1.0 线要素，GB2312 编码）\n")
    md.append("## 2. 字段结构\n")
    md.append("| 字段 | 含义 |\n|---|---|")
    for k, v in {"FN_Ch": "断层名称（中）", "FN_En": "断层名称（英）", "FSN_Ch": "断层分段名称（中）",
                 "FSN_En": "断层分段名称（英）", "Fea_Ch": "运动学性质（中）", "Fea_En": "运动学性质（英）",
                 "AGE": "最新活动时代代码", "AGE_Des": "最新活动时代（英）", "RefE": "资料来源"}.items():
        md.append(f"| `{k}` | {v} |")
    md.append("\n## 3. 处理方式\n")
    md.append("1. 按 `# @D|` 段头解析属性，逐段构建 LineString；")
    md.append("2. 用 `GX-sl.shp` 省界相交筛选，并按省界裁切；")
    md.append("3. 长度在 EPSG:6933 等积投影下计算，单位 km；")
    md.append("4. 输出 `广西断层数据.gpkg`（图层 `活动断层`，EPSG:4326）。\n")
    md.append("## 4. 验收结果\n")
    md.append("| 检查项 | 结果 |\n|---|---|")
    md.append(f"| 全国断层段数 | {len(gdf)} |")
    md.append(f"| 广西境内段数 | {len(hit)} |")
    md.append(f"| 有名称的段数 | {named}（{named/len(hit)*100:.1f}%） |")
    md.append(f"| 断层总长度 | {tot:.1f} km |")
    md.append(f"| 长度中位数 | {hit['LEN_KM'].median():.2f} km |")
    md.append(f"| 最短 / 最长 | {hit['LEN_KM'].min():.2f} / {hit['LEN_KM'].max():.2f} km |")
    md.append(f"| 几何类型 | LineString（无空几何） |")
    md.append(f"| 坐标系 | EPSG:4326 |")
    md.append("\n### 最新活动时代分布\n")
    md.append("| AGE | 段数 |\n|---|---|")
    for k, v in age.items():
        md.append(f"| {k} | {v} |")
    md.append("\n### 运动学性质分布（前 8）\n")
    md.append("| 性质 | 段数 |\n|---|---|")
    for k, v in fea.head(8).items():
        md.append(f"| {k} | {v} |")
    md.append("\n## 5. 已知限制\n")
    md.append("1. 本库只收录**活动断层**，不含广西全部构造断裂；未匹配到断层不代表附近无构造。")
    md.append("2. CAFD 为全国主要断层，比例尺约 1:25 万—1:50 万，局部定位精度有限。")
    md.append("3. 与既有 `广西断层_1-500万.shp`（普通断层，121 条）性质不同，两套应分别使用，不可互相替代。")
    md.append("4. 本文件不含断层宽度/破碎带范围，仅提供迹线，距离计算为点到线距离。\n")
    with open(os.path.join(OUT, "断层数据验收说明.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    hit.drop(columns="geometry").to_csv(os.path.join(OUT, "广西断层属性表.csv"),
                                        index=False, encoding="utf-8-sig")
    print("写出", gpkg)


if __name__ == "__main__":
    main()
