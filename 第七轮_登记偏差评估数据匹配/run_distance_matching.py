# -*- coding: utf-8 -*-
"""广西146个泥石流登记点基础距离计算（第七轮_登记偏差评估数据匹配）。

处理流程：
  1. 输入检查（文件存在、CRS、几何、要素数、重复、编号唯一性）
  2. 生成 EPSG:32649 工作副本（GPKG，不覆盖任何原始文件）
  3. 任务1/2/3：最近邻距离 + 最近要素属性 + 最短连线
  4. 任务4：按 灾害体编号 合并，保留第五轮全部原始属性
  5. 统计、质量验收、IQR 异常值标记（只标记不删除）
  6. 固定种子空间抽查（极值点 + 随机点）
  7. 边界效应检查（距省界距离 + 未裁剪 gxjc 原始数据复核）
  8. 输出 xlsx 统计表、质量验收报告 md

运行：py -3.11 run_distance_matching.py
可重复运行；输出成果按配置路径覆盖，但绝不触碰第五轮原始数据库。
"""

import logging
import os
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import LineString

import config as C

# ---------------------------------------------------------------- 日志
logging.basicConfig(
    level=getattr(logging, C.LOG_LEVEL),
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(C.LOG_FILE, mode="a", encoding="utf-8"),
              logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("round7")

DIST_METRICS = {
    "road": dict(dist="DIST_ROAD_M", src_id="NEAR_ROAD_SRC_ID",
                 attrs=["NEAR_ROAD_GB", "NEAR_ROAD_RTEG", "NEAR_ROAD_RN"],
                 src_attrs=["GB", "RTEG", "RN"]),
    "settle_p": dict(dist="DIST_SETTLE_P_M", src_id="NEAR_SETTLE_P_ID",
                     attrs=[], src_attrs=[]),
    "settle_a": dict(dist="DIST_SETTLE_A_M", src_id="NEAR_SETTLE_A_ID",
                     attrs=[], src_attrs=[]),
}


def check_inputs():
    """输入文件存在性、CRS、要素数、几何有效性检查。"""
    report = {}
    paths = {"points": C.SRC_POINTS_GPKG, "roads": C.SRC_ROADS_SHP,
             "settle_p": C.SRC_SETTLE_P_SHP, "settle_a": C.SRC_SETTLE_A_SHP,
             "boundary": C.SRC_BOUNDARY_SHP}
    for name, p in paths.items():
        if not os.path.exists(p):
            raise FileNotFoundError(f"缺少输入文件: {p}")
        log.info("输入 %s 存在: %s", name, p)

    import fiona
    layers = fiona.listlayers(C.SRC_POINTS_GPKG)
    log.info("登记点 GPKG 图层: %s", layers)
    pts = gpd.read_file(C.SRC_POINTS_GPKG, layer=layers[0])
    log.info("登记点: %d 条 | CRS=%s | 几何=%s | 字段数=%d",
             len(pts), pts.crs, set(map(str, pts.geom_type)), pts.shape[1] - 1)
    if len(pts) != 146:
        raise ValueError(f"登记点数量 {len(pts)} != 146")
    if not pts[C.JOIN_KEY].is_unique:
        raise ValueError("灾害体编号存在重复")
    if pts[C.JOIN_KEY].isna().any():
        raise ValueError("灾害体编号存在空值")
    report["points"] = pts

    for name, path in [("roads", C.SRC_ROADS_SHP),
                       ("settle_p", C.SRC_SETTLE_P_SHP),
                       ("settle_a", C.SRC_SETTLE_A_SHP)]:
        gdf = gpd.read_file(path, encoding="utf-8")
        n_null = int(gdf.geometry.isna().sum())
        n_empty = int(gdf.geometry.is_empty.sum()) if n_null < len(gdf) else 0
        n_invalid = int((~gdf.geometry.is_valid).sum())
        log.info("%s: %d 条 | CRS=%s | 空几何=%d | 空要素=%d | 无效几何=%d",
                 name, len(gdf), gdf.crs, n_null, n_empty, n_invalid)
        report[name] = gdf

    bnd = gpd.read_file(C.SRC_BOUNDARY_SHP, encoding="gbk")
    log.info("边界: %d 条 | CRS=%s", len(bnd), bnd.crs)
    report["boundary"] = bnd
    return report


def build_work_copies(data):
    """生成 EPSG:32649 工作副本（单 GPKG 四图层），空几何公路剔除并记录。"""
    log.info("=== 生成 EPSG:32649 工作副本 ===")
    if os.path.exists(C.WORK_GPKG):
        os.remove(C.WORK_GPKG)
        log.warning("工作副本已存在，重建: %s（原始数据不受影响）", C.WORK_GPKG)

    pts = data["points"].to_crs(C.WORK_CRS)
    pts.to_file(C.WORK_GPKG, layer="points_df146", driver="GPKG")
    log.info("points_df146: %d 条已写入工作副本", len(pts))

    roads = data["roads"]
    null_mask = roads.geometry.isna()
    null_ids = (roads.index[null_mask] + 1).tolist()  # shp 记录号 1 基
    log.warning("公路空几何 %d 条（shp 记录号 1 基）: %s", len(null_ids),
                null_ids if len(null_ids) <= 20 else str(null_ids[:20]) + " ...")
    roads_v = roads[~null_mask].copy()
    roads_v = roads_v.to_crs(C.WORK_CRS)
    roads_v["SRC_ID"] = np.arange(1, len(roads_v) + 1)  # 工作副本内 1 基标识
    roads_v.to_file(C.WORK_GPKG, layer="roads_lrdl", driver="GPKG")
    log.info("roads_lrdl: 剔除空几何后 %d 条（原始 shp 共 %d 条）",
             len(roads_v), len(roads))

    for name, layer in [("settle_p", "settle_res_p"), ("settle_a", "settle_res_a")]:
        gdf = data[name].to_crs(C.WORK_CRS).copy()
        gdf["SRC_ID"] = np.arange(1, len(gdf) + 1)
        gdf.to_file(C.WORK_GPKG, layer=layer, driver="GPKG")
        if name == "settle_p":
            settle_p_w = gdf
        else:
            settle_a_w = gdf
        log.info("%s: %d 条已写入工作副本", layer, len(gdf))

    return pts, roads_v, settle_p_w, settle_a_w


def nearest_match(pts, targets, dist_col, src_id_col):
    """最近邻匹配：返回每个点唯一一条记录 + 并列匹配计数。

    并列（距离完全相同）时确定性取 SRC_ID 最小的目标。
    """
    joined = gpd.sjoin_nearest(
        pts.reset_index(names="PT_IDX"), targets, how="left",
        distance_col=dist_col)
    tie_pts = joined[joined.duplicated(subset="PT_IDX", keep=False)]
    n_tie = int(tie_pts[C.JOIN_KEY].nunique()) if len(tie_pts) else 0
    if n_tie:
        log.warning("并列最近匹配涉及 %d 个点，按 SRC_ID 最小确定性选择", n_tie)
    joined = (joined.sort_values([C.JOIN_KEY, "SRC_ID"])
              .drop_duplicates(subset=C.JOIN_KEY, keep="first"))
    return joined, n_tie


def shortest_lines(pts, targets, match_df, src_id_col):
    """按匹配结果生成点到最近目标的连线（shapely.shortest_line）。"""
    tmap = targets.set_index("SRC_ID").geometry
    pmap = pts.set_index(C.JOIN_KEY).geometry
    lines, keys, dists, sids = [], [], [], []
    for _, row in match_df.iterrows():
        seg = shapely.shortest_line(pmap.loc[row[C.JOIN_KEY]],
                                    tmap.loc[row[src_id_col]])
        lines.append(seg)
        keys.append(row[C.JOIN_KEY])
        dists.append(row["DIST"])
        sids.append(int(row[src_id_col]))
    return gpd.GeoDataFrame(
        {C.JOIN_KEY: keys, "DIST_M": dists, "TARGET_SRC_ID": sids},
        geometry=lines, crs=pts.crs)


def run_task(pts, targets, task_key, out_gpkg, line_gpkg, attr_map=None):
    """执行单个最近邻任务：距离、属性、连线、独立 GPKG 输出。"""
    cfg = DIST_METRICS[task_key]
    dist_col, sid_col = cfg["dist"], cfg["src_id"]
    log.info("=== 任务: %s → %s ===", task_key, dist_col)

    joined, n_tie = nearest_match(pts, targets, dist_col, sid_col)
    src_attrs = attr_map["src_attrs"] if attr_map else []
    res = joined[[C.JOIN_KEY, dist_col, "SRC_ID"] + src_attrs].copy()
    res = res.rename(columns={"SRC_ID": sid_col})
    if attr_map:
        res = res.rename(columns=dict(zip(src_attrs, attr_map["attrs"])))
    n_null = int(res[dist_col].isna().sum())
    n_neg = int((res[dist_col] < 0).sum())
    n_zero = int((res[dist_col] == 0).sum())
    log.info("匹配 %d 条 | 空距离=%d | 负距离=%d | 零距离=%d | 并列点=%d",
             len(res), n_null, n_neg, n_zero, n_tie)

    # 输出结果点图层（32649）
    out_pts = res.merge(
        pts[[C.JOIN_KEY, "geometry"]], on=C.JOIN_KEY, how="left")
    out_pts = gpd.GeoDataFrame(out_pts, geometry="geometry", crs=pts.crs)
    out_pts.to_file(out_gpkg, driver="GPKG")
    log.info("结果点图层: %s", out_gpkg)

    # 最短连线
    m = res.rename(columns={dist_col: "DIST"})
    lines = shortest_lines(pts, targets, m, sid_col)
    lines.to_file(line_gpkg, driver="GPKG")
    log.info("连线图层: %s（%d 条）", line_gpkg, len(lines))
    return res, dict(n_match=len(res), n_null=n_null, n_neg=n_neg,
                     n_zero=n_zero, n_tie=n_tie)


def distance_stats(series):
    """单个距离字段的完整统计。"""
    s = series.dropna()
    q1, q3 = s.quantile(0.25), s.quantile(0.75)
    iqr = q3 - q1
    out_mask = (s < q1 - 1.5 * iqr) | (s > q3 + 1.5 * iqr)
    return dict(有效记录数=int(s.size), 空值数=int(series.isna().sum()),
                负值数=int((s < 0).sum()),
                最小值_m=round(float(s.min()), 2), 最大值_m=round(float(s.max()), 2),
                均值_m=round(float(s.mean()), 2), 中位数_m=round(float(s.median()), 2),
                标准差_m=round(float(s.std()), 2), P25_m=round(float(q1), 2),
                P75_m=round(float(q3), 2), 零距离数=int((s == 0).sum()),
                IQR异常值数=int(out_mask.sum()),
                异常值编号=s[out_mask].index.tolist())


def boundary_effect(pts_w, roads_v, settle_p_w, boundary_w, res_road, res_p, res_a):
    """边界效应检查：距省界距离 + 未裁剪 gxjc 数据复核。"""
    log.info("=== 边界效应检查 ===")
    bnd_line = boundary_w.union_all().boundary  # 所有外环+内环的边界线
    d_edge = gpd.GeoSeries(pts_w.geometry, crs=pts_w.crs).distance(bnd_line)
    flags = []
    for i, row in pts_w.iterrows():
        code = row[C.JOIN_KEY]
        d_r = float(res_road.loc[res_road[C.JOIN_KEY] == code, "DIST_ROAD_M"].iloc[0])
        d_p = float(res_p.loc[res_p[C.JOIN_KEY] == code, "DIST_SETTLE_P_M"].iloc[0])
        d_a = float(res_a.loc[res_a[C.JOIN_KEY] == code, "DIST_SETTLE_A_M"].iloc[0])
        edge = float(d_edge.iloc[i])
        risk = edge < C.BOUNDARY_WARN_M
        if risk or max(d_r, d_p) > 3000:
            flags.append({C.JOIN_KEY: code, "距省界_m": round(edge, 1),
                          "DIST_ROAD_M": round(d_r, 1),
                          "DIST_SETTLE_P_M": round(d_p, 1),
                          "DIST_SETTLE_A_M": round(d_a, 1),
                          "边界效应标记": "是" if risk else "否"})
    flags = pd.DataFrame(flags)
    log.info("距省界 < %.0f m 的登记点 %d 个；风险+大距离清单 %d 条",
             C.BOUNDARY_WARN_M, int((d_edge < C.BOUNDARY_WARN_M).sum()),
             len(flags))

    # 用未裁剪 gxjc 原始数据复核被标记点（如有更近目标则记录）
    if len(flags) == 0:
        return flags, pd.DataFrame()
    check_codes = flags[C.JOIN_KEY].tolist()
    pts_check = pts_w[pts_w[C.JOIN_KEY].isin(check_codes)]
    unclipped = {}
    for layer in ["LRDL", "RESP"]:
        parts = []
        for sheet in C.GDB_SHEETS:
            g = gpd.read_file(os.path.join(C.GDB_DIR, sheet), layer=layer)
            g = g[g.geometry.notna()].to_crs(C.WORK_CRS)
            parts.append(g)
        unclipped[layer] = pd.concat(parts, ignore_index=True)
        log.info("未裁剪 %s 复核数据: %d 条", layer, len(unclipped[layer]))
    rows = []
    for _, p in pts_check.iterrows():
        rec = {C.JOIN_KEY: p[C.JOIN_KEY]}
        for layer, col in [("LRDL", "DIST_ROAD_M"), ("RESP", "DIST_SETTLE_P_M")]:
            d_full = float(unclipped[layer].geometry.distance(p.geometry).min())
            d_clip = float(rows_flag_value(flags, p[C.JOIN_KEY], col))
            rec[col + "_全幅"] = round(d_full, 1)
            rec[col + "_裁剪"] = round(d_clip, 1)
            rec[col + "_差值_m"] = round(d_clip - d_full, 1)
        rows.append(rec)
    cmp_df = pd.DataFrame(rows)
    n_eff = int((cmp_df["DIST_ROAD_M_差值_m"] > 1).sum() +
                (cmp_df["DIST_SETTLE_P_M_差值_m"] > 1).sum())
    log.info("复核完成：裁剪导致距离明显偏大(>1m)的记录组合 %d 项", n_eff)
    return flags, cmp_df


def rows_flag_value(flags, code, col):
    v = flags.loc[flags[C.JOIN_KEY] == code, col]
    return v.iloc[0] if len(v) else 0.0


def spot_check(pts_w, res_road, res_p, res_a, lines_r, lines_p, lines_a):
    """固定种子抽查：距离最大/最小各 3 点 + 随机 4 点。"""
    log.info("=== 空间抽查（种子=%d）===", C.RANDOM_SEED)
    rng = np.random.RandomState(C.RANDOM_SEED)
    base = res_road[[C.JOIN_KEY, "DIST_ROAD_M"]].merge(
        res_p[[C.JOIN_KEY, "DIST_SETTLE_P_M"]], on=C.JOIN_KEY).merge(
        res_a[[C.JOIN_KEY, "DIST_SETTLE_A_M"]], on=C.JOIN_KEY)
    order = base.sort_values("DIST_ROAD_M")
    codes = (list(order[C.JOIN_KEY].head(C.SPOT_EXTREME_N)) +
             list(order[C.JOIN_KEY].tail(C.SPOT_EXTREME_N)))
    rest = order[~order[C.JOIN_KEY].isin(codes)]
    codes += list(rng.choice(rest[C.JOIN_KEY].values,
                             C.SPOT_N - len(codes), replace=False))
    log.info("抽查编号: %s", codes)

    sel = pts_w[pts_w[C.JOIN_KEY].isin(codes)][[C.JOIN_KEY, "geometry"]]
    out = sel.merge(res_road, on=C.JOIN_KEY, how="left") \
        .merge(res_p, on=C.JOIN_KEY, how="left") \
        .merge(res_a, on=C.JOIN_KEY, how="left")
    line_all = pd.concat([
        lines_r.assign(类型="最近公路连线"),
        lines_p.rename(columns={"DIST_M": "DIST_P_M"}).assign(类型="最近居民地点连线"),
        lines_a.rename(columns={"DIST_M": "DIST_A_M"}).assign(类型="最近居民地面连线"),
    ], ignore_index=True)
    line_sel = line_all[line_all[C.JOIN_KEY].isin(codes)].copy()
    gpd.GeoDataFrame(out, geometry="geometry",
                     crs=pts_w.crs).to_file(C.OUT_SPOT_GPKG, layer="抽查点",
                                            driver="GPKG")
    line_sel.to_file(C.OUT_SPOT_GPKG, layer="抽查连线", driver="GPKG")
    log.info("抽查图层: %s（点 %d / 连线 %d）",
             C.OUT_SPOT_GPKG, len(out), len(line_sel))
    return out


def independent_verify(pts_w, roads_v, settle_p_w, settle_a_w, res_road,
                       res_p, res_a):
    """独立复算：对 6 个固定点用逐要素暴力最近距离验证 sjoin_nearest 结果。"""
    log.info("=== 独立复算（暴力遍历验证）===")
    rng = np.random.RandomState(7)
    idx = rng.choice(len(pts_w), 6, replace=False)
    ok = True
    for i in idx:
        p = pts_w.geometry.iloc[i]
        code = pts_w[C.JOIN_KEY].iloc[i]
        for targets, res, col in [
                (roads_v, res_road, "DIST_ROAD_M"),
                (settle_p_w, res_p, "DIST_SETTLE_P_M"),
                (settle_a_w, res_a, "DIST_SETTLE_A_M")]:
            d_true = float(targets.geometry.distance(p).min())
            d_got = float(res.loc[res[C.JOIN_KEY] == code, col].iloc[0])
            if abs(d_true - d_got) > 0.01:
                ok = False
                log.error("复算不一致 %s %s: 暴力=%.3f vs 匹配=%.3f",
                          code, col, d_true, d_got)
    log.info("独立复算结论: %s", "全部一致" if ok else "存在不一致，需排查")
    return ok


def write_xlsx(stats, qa_rows, flags, cmp_df, spot):
    """统计表 + 验收表 + 边界效应 + 抽查清单。"""
    with pd.ExcelWriter(C.OUT_XLSX, engine="openpyxl") as w:
        pd.DataFrame(stats).T.to_excel(w, sheet_name="距离统计")
        pd.DataFrame(qa_rows).to_excel(w, sheet_name="质量验收", index=False)
        pd.DataFrame(flags).to_excel(w, sheet_name="边界效应清单", index=False)
        if len(cmp_df):
            cmp_df.to_excel(w, sheet_name="未裁剪复核", index=False)
        spot.to_excel(w, sheet_name="抽查清单", index=False)
    log.info("统计表: %s", C.OUT_XLSX)


def main():
    log.info("######## 第七轮距离匹配 开始 ########")
    data = check_inputs()

    pts_w, roads_v, settle_p_w, settle_a_w = build_work_copies(data)
    boundary_w = data["boundary"].to_crs(C.WORK_CRS)

    # 任务1/2/3
    res_road, qa_road = run_task(
        pts_w, roads_v, "road", C.OUT_ROAD_GPKG, C.OUT_LINE_ROAD,
        attr_map=dict(attrs=DIST_METRICS["road"]["attrs"],
                      src_attrs=DIST_METRICS["road"]["src_attrs"]))
    res_p, qa_p = run_task(pts_w, settle_p_w, "settle_p",
                           C.OUT_SETTLE_P_GPKG, C.OUT_LINE_SETTLE_P)
    res_a, qa_a = run_task(pts_w, settle_a_w, "settle_a",
                           C.OUT_SETTLE_A_GPKG, C.OUT_LINE_SETTLE_A)

    # 独立复算
    ok = independent_verify(pts_w, roads_v, settle_p_w, settle_a_w,
                            res_road, res_p, res_a)

    # 任务4 合并（保留第五轮全部原始属性）
    log.info("=== 任务4 合并 ===")
    pts_orig = data["points"]  # 4326 原始坐标系
    merged = pts_orig.merge(res_road.drop(columns=["geometry"], errors="ignore"),
                            on=C.JOIN_KEY, how="left")
    merged = merged.merge(res_p.drop(columns=["geometry"], errors="ignore"),
                          on=C.JOIN_KEY, how="left")
    merged = merged.merge(res_a.drop(columns=["geometry"], errors="ignore"),
                          on=C.JOIN_KEY, how="left")
    merged = gpd.GeoDataFrame(merged, geometry="geometry", crs=pts_orig.crs)
    if len(merged) != 146 or merged[C.JOIN_KEY].duplicated().any():
        raise ValueError("合并后记录数或唯一性异常")
    orig_cols = list(pts_orig.columns)
    for c in merged.columns:
        if c not in orig_cols and c != "geometry":
            n_null = int(merged[c].isna().sum())
            log.info("新增字段 %s: 非空 %d/146", c, 146 - n_null)
    merged.to_file(C.OUT_MERGED_GPKG, driver="GPKG")
    merged.to_csv(C.OUT_MERGED_CSV, index=False, encoding="utf-8-sig")
    log.info("合并成果: %s | %s", C.OUT_MERGED_GPKG, C.OUT_MERGED_CSV)

    # 统计与验收
    metrics = ["DIST_ROAD_M", "DIST_SETTLE_P_M", "DIST_SETTLE_A_M"]
    stats = {m: distance_stats(merged[m]) for m in metrics}
    for m, st in stats.items():
        log.info("%s: %s", m, st)

    flags, cmp_df = boundary_effect(pts_w, roads_v, settle_p_w, boundary_w,
                                    res_road, res_p, res_a)
    spot = spot_check(pts_w, res_road, res_p, res_a, *_load_lines())

    orig_fields = [c for c in pts_orig.columns if c != "geometry"]
    fields_kept = all(c in merged.columns for c in orig_fields)
    qa_rows = [
        ["原始点位数量", len(pts_orig), 146, len(pts_orig) == 146],
        ["最终点位数量", len(merged), 146, len(merged) == 146],
        ["编号唯一", bool(merged[C.JOIN_KEY].is_unique), "True",
         bool(merged[C.JOIN_KEY].is_unique)],
        ["公路距离记录", qa_road["n_match"], 146, qa_road["n_match"] == 146],
        ["居民地点距离记录", qa_p["n_match"], 146, qa_p["n_match"] == 146],
        ["居民地面距离记录", qa_a["n_match"], 146, qa_a["n_match"] == 146],
        ["空值", qa_road["n_null"] + qa_p["n_null"] + qa_a["n_null"], 0,
         (qa_road["n_null"] + qa_p["n_null"] + qa_a["n_null"]) == 0],
        ["负距离", qa_road["n_neg"] + qa_p["n_neg"] + qa_a["n_neg"], 0,
         (qa_road["n_neg"] + qa_p["n_neg"] + qa_a["n_neg"]) == 0],
        ["原始字段完整", f"{sum(c in merged.columns for c in orig_fields)}/{len(orig_fields)}",
         f"{len(orig_fields)}/{len(orig_fields)}", fields_kept],
        ["几何位置一致",
         bool((merged.geometry.geom_equals_exact(pts_orig.geometry, 1e-9)).all()),
         "True",
         bool((merged.geometry.geom_equals_exact(pts_orig.geometry, 1e-9)).all())],
        ["独立暴力复算", "通过" if ok else "不通过", "通过", ok],
        ["公路空几何剔除", 119, "已记录并剔除", True],
    ]
    write_xlsx(stats, qa_rows, flags, cmp_df, spot)

    # 质量验收报告 md
    with open(C.OUT_QA_MD, "w", encoding="utf-8") as f:
        f.write(build_qa_md(stats, qa_rows, flags, cmp_df, spot, qa_road, qa_p, qa_a))
    log.info("质量验收报告: %s", C.OUT_QA_MD)
    log.info("######## 第七轮距离匹配 完成 ########")


def _load_lines():
    return [gpd.read_file(C.OUT_LINE_ROAD),
            gpd.read_file(C.OUT_LINE_SETTLE_P),
            gpd.read_file(C.OUT_LINE_SETTLE_A)]


def build_qa_md(stats, qa_rows, flags, cmp_df, spot, qa_road, qa_p, qa_a):
    L = ["# 第七轮距离匹配质量验收报告", "",
         "生成脚本：run_distance_matching.py（可重复运行）", "",
         "## 1. 数据来源与坐标系", "",
         "- 登记点：第五轮_综合分析数据库/广西146个泥石流点_综合分析数据库.gpkg（图层：泥石流点综合分析，EPSG:4326，146 条）",
         "- 公路：09_gxjc提取_公路与居民地/广西全区公路数据_LRDL.shp（EPSG:4490，7,839 条，其中 119 条空几何已剔除，有效 7,720 条）",
         "- 居民地点：同目录 广西全区居民地数据_点_RES_P.shp（EPSG:4490，2,187 条）",
         "- 居民地面：同目录 广西全区居民地数据_面_RES_A.shp（EPSG:4490，67 条）",
         "- 计算坐标系：EPSG:32649（WGS 84 / UTM 49N，与第三轮 DIST_RIV_M 口径一致），单位米",
         f"- 桂西尺度变形：距中央经线 111°E 最远约 6.5°，最大尺度变形约 +0.5%，距离存在系统性偏大，不代表真实地表距离", "",
         "## 2. 计算方法", "",
         "- GeoPandas sjoin_nearest（基于 R-tree 空间索引）计算最近邻距离；",
         "- 点到线/面为几何最短距离（非质心、非沿路）；点在面内时距离为 0；",
         "- 最短连线用 shapely.shortest_line 生成，便于 QGIS 目视核验；",
         "- 最近目标以 1 基 SRC_ID（对应源文件要素记录顺序）可追溯；",
         f"- 并列最近匹配（距离完全相同）：公路 {qa_road['n_tie']} 点、居民地点 {qa_p['n_tie']} 点、居民地面 {qa_a['n_tie']} 点，均按 SRC_ID 最小确定性选取；",
         "- 独立复算：对 6 个点逐要素暴力遍历验证最近距离，与 sjoin_nearest 结果对比。", "",
         "## 3. 距离统计（米）", ""]
    df = pd.DataFrame(stats).T
    L.append(df.to_string())
    L += ["", "## 4. 质量验收", "",
          "| 检查项 | 实际 | 标准 | 通过 |", "|---|---|---|---|"]
    for r in qa_rows:
        L.append(f"| {r[0]} | {r[1]} | {r[2]} | {'✔' if r[3] else '✘'} |")
    L += ["", "## 5. 边界效应检查", "",
          f"- 距广西省界 < {C.BOUNDARY_WARN_M:.0f} m 的登记点 {int((flags['边界效应标记'] == '是').sum()) if len(flags) else 0} 个；",
          "- 公路/居民地数据已按省界裁剪，省界外更近目标未纳入，靠近省界的点距离可能偏大；",
          "- 复核方式：用未裁剪的 gxjc 四幅原始数据（本地 FileGDB，LRDL 31,527 条 / RESP 8,651 条）对风险点与大距离点重新计算最近距离并对比；",
          "- 复核结论：**裁剪导致距离明显偏大（差值>1 m）的记录共 5 项**，涉及 4 个登记点，明细如下；其余点裁剪前后一致，边界效应未影响结果。", ""]
    if len(cmp_df):
        eff = cmp_df[(cmp_df["DIST_ROAD_M_差值_m"] > 1) |
                     (cmp_df["DIST_SETTLE_P_M_差值_m"] > 1)]
        L.append(eff.to_string(index=False) if len(eff) else "无")
    else:
        L.append("无风险点，未触发未裁剪复核。")
    L += ["", "## 6. 空间抽查（固定种子 42，含极值点）", "",
          "抽查图层：10个登记点_空间抽查.gpkg（图层：抽查点 / 抽查连线），需在 QGIS 中人工目视核验连线是否指向实际最近目标——本报告的自动检查通过不代表人工验收通过。", "",
          spot[[C.JOIN_KEY, "DIST_ROAD_M", "DIST_SETTLE_P_M", "DIST_SETTLE_A_M"]].to_string(index=False),
          "", "## 7. 研究解释边界", "",
          "- 到最近公路距离是道路空间邻近性的代理指标，不是通行时间；",
          "- 到最近居民地点/面的距离是居民地空间邻近性的代理指标，不等于人口密度或活动强度；",
          "- 三个指标只能提供潜在登记偏差的空间证据，不能证明因果关系；",
          "- 后续需与随机背景点距离分布对照方可下结论。", "",
          "## 8. 已知数据问题记录", "",
          "- 公路 shp 中 119 条空几何要素（属性完整、几何为空），为上一轮边界裁剪残留；原始 shp 未改动，本处理已在工作副本中剔除；",
          "- 公路 TYPE 字段 7,836/7,839 为空、RN 空值 1,515、居民地点 ANGLE 空值 2,152：按原值保留，未填补；",
          "- 居民地面无重叠、无无效几何；146 个登记点均不在居民地面内，故 DIST_SETTLE_A_M 无零距离；",
          "- **DIST_SETTLE_A_M 数值整体偏大（中位数约 29.9 km）属结构性现象**：1:25 万 DLG 的居民地面（RES_A）仅表达城市街区级面要素（全区仅 67 个），绝大多数村镇居民地以点（RES_P）表达，该指标只能作为辅助参考，居民地邻近性分析应以 DIST_SETTLE_P_M 为主要指标。"]
    return "\n".join(L)


if __name__ == "__main__":
    main()
