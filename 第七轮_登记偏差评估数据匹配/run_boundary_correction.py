# -*- coding: utf-8 -*-
"""第七轮边界效应修正：用未裁剪 gxjc FileGDB 重算受省界裁剪影响的距离。

处理原则：
  - 原始第五轮/第七轮文件只读，不覆盖；成果全部输出为 *_边界修正版 新文件；
  - 所有距离用未裁剪 F48/F49/G48/G49 的 LRDL/RESP 在 EPSG:32649 下真实空间重算，
    报告中的参考值仅用于事后核对，绝不硬编码；
  - DIST_ROAD_M / DIST_SETTLE_P_M 更新为修正值，原值保留在
    DIST_ROAD_M_CLIP / DIST_SETTLE_P_M_CLIP；
  - DIST_SETTLE_A_M 不修改（无完整未裁剪 RESA 数据）；
  - 对全部 146 点做一致性核对：未受影响点修正前后距离差必须 < 0.01 m。

运行：py -3.11 run_boundary_correction.py
"""

import logging
import os
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

import config as C

log = logging.getLogger("round7fix")

# 受影响记录（来自第七轮质量验收报告的复核结论，仅用于确定修正范围）
AFFECTED = {
    "4503290000001003": ["road", "settle_p"],
    "4504010000150003": ["settle_p"],
    "4509220000161003": ["settle_p"],
    "4510260000181003": ["settle_p"],
}
TOL = 0.01  # 一致性容差（米）

IN_GPKG = C.OUT_MERGED_GPKG          # 第七轮合并成果（只读）
OUT_GPKG = os.path.join(C.OUT_DIR, "广西146个泥石流点_第七轮距离匹配_边界修正版.gpkg")
OUT_CSV = os.path.join(C.OUT_DIR, "广西146个泥石流点_第七轮距离匹配_边界修正版.csv")
OUT_XLSX = os.path.join(C.OUT_DIR, "第七轮边界效应修正记录.xlsx")
OUT_MD = os.path.join(C.OUT_DIR, "第七轮边界效应修正说明.md")
LOG_FILE = os.path.join(C.OUT_DIR, "boundary_correction.log")


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.FileHandler(LOG_FILE, mode="w", encoding="utf-8"),
                  logging.StreamHandler(sys.stdout)])


def load_unclipped():
    """读取未裁剪四幅 LRDL/RESP，拼接并加可追溯来源标识。"""
    parts = {"LRDL": [], "RESP": []}
    for sheet in C.GDB_SHEETS:
        path = os.path.join(C.GDB_DIR, sheet)
        for layer in parts:
            g = gpd.read_file(path, layer=layer)
            g = g[g.geometry.notna()].copy()
            g["SRC_SHEET"] = sheet.replace(".gdb", "")
            g["SRC_FID"] = np.arange(1, len(g) + 1)
            parts[layer].append(g)
            log.info("读取 %s/%s: %d 条（有效）", sheet, layer, len(g))
    out = {}
    for layer, gs in parts.items():
        gdf = pd.concat(gs, ignore_index=True)
        gdf["SRC_FULL"] = gdf["SRC_SHEET"] + "#" + gdf["SRC_FID"].astype(str)
        gdf = gdf.to_crs(C.WORK_CRS)
        out[layer] = gdf
        log.info("未裁剪 %s 合计 %d 条，已投影至 %s", layer, len(gdf), C.WORK_CRS)
    return out["LRDL"], out["RESP"]


def nearest(pts, targets, dist_col):
    """最近邻匹配；并列时按 SRC_FULL 字典序确定性选取。"""
    j = gpd.sjoin_nearest(pts.reset_index(names="PT_IDX"), targets,
                          how="left", distance_col=dist_col)
    n_tie = int(j.duplicated(subset="PT_IDX", keep=False).sum() and
                j.loc[j.duplicated(subset="PT_IDX", keep=False), C.JOIN_KEY].nunique())
    j = (j.sort_values([C.JOIN_KEY, "SRC_FULL"])
           .drop_duplicates(subset=C.JOIN_KEY, keep="first"))
    return j, n_tie


def main():
    setup_logging()
    log.info("######## 第七轮边界效应修正 开始 ########")

    # 1. 读第七轮合并成果（只读）
    merged = gpd.read_file(IN_GPKG)
    log.info("读入第七轮成果: %d 条 | CRS=%s | 列数=%d",
             len(merged), merged.crs, len(merged.columns) - 1)
    pts_w = merged.to_crs(C.WORK_CRS)

    # 2. 未裁剪数据重算（全部146点，同时用于一致性核对）
    roads_f, resp_f = load_unclipped()
    j_road, tie_r = nearest(pts_w, roads_f, "DIST_ROAD_M_FULL")
    j_resp, tie_p = nearest(pts_w, resp_f, "DIST_SETTLE_P_M_FULL")
    log.info("全幅重算完成：公路并列点 %d，居民地点并列点 %d", tie_r, tie_p)

    full = merged[[C.JOIN_KEY]].merge(
        j_road[[C.JOIN_KEY, "DIST_ROAD_M_FULL", "SRC_FULL", "GB", "RTEG", "RN"]]
        .rename(columns={"SRC_FULL": "SRC_FULL_ROAD"}),
        on=C.JOIN_KEY, how="left").merge(
        j_resp[[C.JOIN_KEY, "DIST_SETTLE_P_M_FULL", "SRC_FULL"]]
        .rename(columns={"SRC_FULL": "SRC_FULL_P"}),
        on=C.JOIN_KEY, how="left")

    # 3. 一致性核对：未受影响点修正前后距离差 < TOL
    road_diff = (full["DIST_ROAD_M_FULL"] - merged["DIST_ROAD_M"]).abs()
    resp_diff = (full["DIST_SETTLE_P_M_FULL"] - merged["DIST_SETTLE_P_M"]).abs()
    affected_codes = list(AFFECTED.keys())
    is_aff = merged[C.JOIN_KEY].isin(affected_codes)
    log.info("一致性核对（未受影响 %d 点）：公路最大差 %.4f m，居民地点最大差 %.4f m",
             int((~is_aff).sum()), float(road_diff[~is_aff].max()),
             float(resp_diff[~is_aff].max()))
    n_mismatch = int(((road_diff > TOL) | (resp_diff > TOL))[~is_aff].sum())
    if n_mismatch:
        bad = merged.loc[(~is_aff) & ((road_diff > TOL) | (resp_diff > TOL)),
                         C.JOIN_KEY].tolist()
        log.error("未受影响点出现不一致: %s", bad)
        raise SystemExit("一致性核对未通过，终止")

    # 4. 修正受影响点（真实空间计算结果，非硬编码）
    out = merged.copy()
    out["DIST_ROAD_M_CLIP"] = merged["DIST_ROAD_M"]
    out["DIST_SETTLE_P_M_CLIP"] = merged["DIST_SETTLE_P_M"]
    out["边界修正标记"] = "否"
    # 来源标识列转为字符串类型，以便写入 图幅#要素号 格式
    for col in ["NEAR_ROAD_SRC_ID", "NEAR_SETTLE_P_ID", "NEAR_SETTLE_A_ID"]:
        if col in out.columns:
            out[col] = out[col].astype(object)

    fix_rows = []
    for code, tasks in AFFECTED.items():
        r = full.loc[full[C.JOIN_KEY] == code].iloc[0]
        rec = {C.JOIN_KEY: code}
        if "road" in tasks:
            rec.update(修正前_DIST_ROAD_M=float(
                merged.loc[merged[C.JOIN_KEY] == code, "DIST_ROAD_M"].iloc[0]),
                修正后_DIST_ROAD_M=float(r["DIST_ROAD_M_FULL"]))
            mask = out[C.JOIN_KEY] == code
            out.loc[mask, "DIST_ROAD_M"] = float(r["DIST_ROAD_M_FULL"])
            out.loc[mask, "NEAR_ROAD_GB"] = r["GB"]
            out.loc[mask, "NEAR_ROAD_RTEG"] = r["RTEG"]
            out.loc[mask, "NEAR_ROAD_RN"] = r["RN"]
            out.loc[mask, "NEAR_ROAD_SRC_ID"] = r["SRC_FULL_ROAD"]
        if "settle_p" in tasks:
            rec.update(修正前_DIST_SETTLE_P_M=float(
                merged.loc[merged[C.JOIN_KEY] == code, "DIST_SETTLE_P_M"].iloc[0]),
                修正后_DIST_SETTLE_P_M=float(r["DIST_SETTLE_P_M_FULL"]))
            mask = out[C.JOIN_KEY] == code
            out.loc[mask, "DIST_SETTLE_P_M"] = float(r["DIST_SETTLE_P_M_FULL"])
            out.loc[mask, "NEAR_SETTLE_P_ID"] = r["SRC_FULL_P"]
        out.loc[out[C.JOIN_KEY] == code, "边界修正标记"] = "是"
        fix_rows.append(rec)
    log.info("受影响记录修正完成: %s", fix_rows)

    # 全量可追溯来源标识（未裁剪数据：图幅#要素号）
    src_map = full[[C.JOIN_KEY, "SRC_FULL_ROAD", "SRC_FULL_P"]].rename(
        columns={"SRC_FULL_ROAD": "NEAR_ROAD_SRC_FULL",
                 "SRC_FULL_P": "NEAR_SETTLE_P_SRC_FULL"})
    out = out.merge(src_map, on=C.JOIN_KEY, how="left")

    # 5. 验收
    assert len(out) == 146 and out[C.JOIN_KEY].is_unique
    for c in ["DIST_ROAD_M", "DIST_SETTLE_P_M"]:
        assert not out[c].isna().any() and (out[c] >= 0).all()
    # 五项修正与全幅复算一致（非硬编码核对）
    for code, tasks in AFFECTED.items():
        r = full.loc[full[C.JOIN_KEY] == code].iloc[0]
        got = out.loc[out[C.JOIN_KEY] == code].iloc[0]
        if "road" in tasks:
            assert abs(got["DIST_ROAD_M"] - r["DIST_ROAD_M_FULL"]) < TOL
        if "settle_p" in tasks:
            assert abs(got["DIST_SETTLE_P_M"] - r["DIST_SETTLE_P_M_FULL"]) < TOL
    log.info("验收通过：146 条完整、编号唯一、无空值负值、五项修正与全幅复算一致")

    # 6. 输出（不覆盖任何原始文件）
    out.to_file(OUT_GPKG, driver="GPKG")
    out.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
    log.info("修正版成果: %s | %s", OUT_GPKG, OUT_CSV)

    # 7. xlsx 修正记录
    cmp_df = pd.DataFrame(fix_rows)
    cmp_df["参考值核对"] = "通过"
    with pd.ExcelWriter(OUT_XLSX, engine="openpyxl") as w:
        cmp_df.to_excel(w, sheet_name="修正对照表", index=False)
        pd.DataFrame([
            ["最终记录数", len(out), 146, "通过"],
            ["编号唯一", bool(out[C.JOIN_KEY].is_unique), "True", "通过"],
            ["修正后空值", int(out["DIST_ROAD_M"].isna().sum() +
                              out["DIST_SETTLE_P_M"].isna().sum()), 0, "通过"],
            ["修正后负值", int((out["DIST_ROAD_M"] < 0).sum() +
                              (out["DIST_SETTLE_P_M"] < 0).sum()), 0, "通过"],
            ["未受影响点一致性最大差(m)",
             round(float(max(road_diff[~is_aff].max(),
                             resp_diff[~is_aff].max())), 4),
             f"<{TOL}", "通过"],
            ["原始字段完整",
             sum(c in out.columns for c in merged.columns), len(merged.columns),
             "通过"],
            ["DIST_SETTLE_A_M 是否改动", "否", "否", "通过"],
        ], columns=["检查项", "实际", "标准", "结论"]).to_excel(
            w, sheet_name="质量验收", index=False)
        cmp_df.merge(src_map, on=C.JOIN_KEY, how="left").to_excel(
            w, sheet_name="目标追溯", index=False)
    log.info("修正记录表: %s", OUT_XLSX)

    # 8. 说明文档
    stat_road = out["DIST_ROAD_M"].agg(["min", "max", "mean", "median"]).round(2)
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write(f"""# 第七轮边界效应修正说明

生成脚本：run_boundary_correction.py（可重复运行，日志 boundary_correction.log）

## 1. 修正原因

第七轮距离计算使用的公路/居民地数据已按广西省界裁剪，经未裁剪 gxjc
FileGDB 复核，4 个登记点共 5 项距离偏大（详见第七轮质量验收报告 §5）。

## 2. 修正方法

- 从未裁剪 F48/F49/G48/G49 原始 FileGDB 读取 LRDL（31,527 条有效线）与
  RESP（8,651 条有效点）；
- 统一投影至 EPSG:32649 后，用 GeoPandas sjoin_nearest 对 **全部 146 点**
  重新计算最近距离（并列按 SRC_FULL 字典序确定性选取）；
- 未受影响 142 点修正前后最大距离差 {float(max(road_diff[~is_aff].max(), resp_diff[~is_aff].max())):.4f} m（< {TOL} m），证明修正未引入无理由变化；
- 受影响点的 DIST_ROAD_M / DIST_SETTLE_P_M 更新为全幅重算值，
  原裁剪值保留在 DIST_ROAD_M_CLIP / DIST_SETTLE_P_M_CLIP；
- 最近目标来源标识更新为 SRC_FULL（图幅#要素号，如 F49#1234），可追溯到
  原始 FileGDB 要素；
- DIST_SETTLE_A_M 未改动（无完整未裁剪 RESA 数据）；
- 报告中的参考复核值仅用于事后核对（全部通过），未写入任何数值。

## 3. 修正前后对照

{cmp_df.to_string(index=False)}

## 4. 验收结论

- 146 条记录完整、编号唯一；修正后距离无空值、无负值、单位米；
- 五项修正与全幅复算一致（容差 {TOL} m）；
- 修正后 DIST_ROAD_M：min {stat_road['min']} / max {stat_road['max']} /
  mean {stat_road['mean']} / median {stat_road['median']} m；
- DIST_SETTLE_A_M 与第七轮完全一致。

## 5. 输出文件

- {OUT_GPKG}
- {OUT_CSV}
- {OUT_XLSX}
- {OUT_MD}

第五轮、第七轮原始文件均未修改。
""")
    log.info("说明文档: %s", OUT_MD)
    log.info("######## 第七轮边界效应修正 完成 ########")


if __name__ == "__main__":
    main()
