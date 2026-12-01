# -*- coding: utf-8 -*-
"""第七轮_登记偏差评估数据匹配 配置文件。

所有路径、坐标系、随机种子和阈值集中在此，保证处理可复现。
仓库根目录 = 本文件所在目录的上一级。
"""

import os

# ---------------------------------------------------------------- 路径
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# 输入（只读，禁止修改）
SRC_POINTS_GPKG = os.path.join(REPO_ROOT, "第五轮_综合分析数据库",
                               "广西146个泥石流点_综合分析数据库.gpkg")
SRC_ROADS_SHP = os.path.join(REPO_ROOT, "09_gxjc提取_公路与居民地",
                             "广西全区公路数据_LRDL.shp")
SRC_SETTLE_P_SHP = os.path.join(REPO_ROOT, "09_gxjc提取_公路与居民地",
                                "广西全区居民地数据_点_RES_P.shp")
SRC_SETTLE_A_SHP = os.path.join(REPO_ROOT, "09_gxjc提取_公路与居民地",
                                "广西全区居民地数据_面_RES_A.shp")
SRC_BOUNDARY_SHP = r"C:/Users/sanhua/Desktop/广西灾害/泥石流/广西边界.shp"

# 用于边界效应复核的未裁剪 gxjc FileGDB（本地）
GDB_DIR = r"C:/Users/sanhua/Desktop/广西灾害/泥石流/广西基础地理数据库"
GDB_SHEETS = ["F48.gdb", "F49.gdb", "G48.gdb", "G49.gdb"]

# 输出目录 = 本文件所在目录
OUT_DIR = os.path.dirname(os.path.abspath(__file__))
WORK_GPKG = os.path.join(OUT_DIR, "GX_DF146_Work_EPSG32649.gpkg")
OUT_ROAD_GPKG = os.path.join(OUT_DIR, "DF146_to_nearest_road.gpkg")
OUT_SETTLE_P_GPKG = os.path.join(OUT_DIR, "DF146_to_nearest_settleP.gpkg")
OUT_SETTLE_A_GPKG = os.path.join(OUT_DIR, "DF146_to_nearest_settleA.gpkg")
OUT_LINE_ROAD = os.path.join(OUT_DIR, "146个点_最近公路连线.gpkg")
OUT_LINE_SETTLE_P = os.path.join(OUT_DIR, "146个点_最近居民地点连线.gpkg")
OUT_LINE_SETTLE_A = os.path.join(OUT_DIR, "146个点_最近居民地面连线.gpkg")
OUT_MERGED_GPKG = os.path.join(OUT_DIR, "广西146个泥石流点_第七轮距离匹配.gpkg")
OUT_MERGED_CSV = os.path.join(OUT_DIR, "广西146个泥石流点_第七轮距离匹配.csv")
OUT_SPOT_GPKG = os.path.join(OUT_DIR, "10个登记点_空间抽查.gpkg")
OUT_XLSX = os.path.join(OUT_DIR, "第七轮距离统计.xlsx")
OUT_QA_MD = os.path.join(OUT_DIR, "第七轮质量验收报告.md")
LOG_FILE = os.path.join(OUT_DIR, "processing.log")

# ---------------------------------------------------------------- 参数
WORK_CRS = "EPSG:32649"          # 与第三轮 DIST_RIV_M 口径一致
FINAL_CRS = "EPSG:4326"          # 最终合并成果沿用第五轮原始坐标系
JOIN_KEY = "灾害体编号"           # 唯一连接字段
RANDOM_SEED = 42                 # 抽查固定种子
SPOT_N = 10                      # 抽查点数（含极值点）
SPOT_EXTREME_N = 3               # 距离最大/最小各取的点数
BOUNDARY_WARN_M = 5000.0         # 距省界小于该值标记潜在边界效应(米)
LOG_LEVEL = "INFO"
