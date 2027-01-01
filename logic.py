import json
import re
import os
import unicodedata
import itertools
import asyncio
import pandas as pd
import numpy as np
from datetime import datetime
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright
import streamlit as st
from typing import List, Dict

# Playwrightブラウザのセットアップ
import sys
os.system(f"{sys.executable} -m playwright install chromium")

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config_data.json")

def load_config():
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

CONFIG = load_config()

PARAMS = CONFIG.get("PARAMS", {})
JOCKEY_RANKS = CONFIG.get("JOCKEY_RANKS", {})
GRADE_SCORES = CONFIG.get("GRADE_SCORES", {})
GRADE_RACE_MAP = CONFIG.get("GRADE_RACE_MAP", {})

JRA_TRACKS = ["東京", "中山", "阪神", "京都", "中京", "小倉", "新潟", "福島", "札幌", "函館"]

RACE_GRADE_DICT = {}
for g_level, r_list in GRADE_RACE_MAP.items():
    for r_name in r_list:
        RACE_GRADE_DICT[r_name] = g_level

KANJI_REPLACE_MAP = str.maketrans({
    "戶": "戸", "⺠": "民", "櫻": "桜", "髙": "高", "﨑": "崎",
    "廐": "厩", "真": "真", "實": "実", "榮": "栄", "國": "国",
    "萬": "万", "廣": "広", "島": "島", "澤": "沢"
})

def normalize_text(text):
    if not text:
        return ""
    text = str(text).translate(KANJI_REPLACE_MAP)
    text = unicodedata.normalize("NFKC", text)
    return text.upper().strip()

def log_debug(msg, is_simple=False):
    if not is_simple:
        st.text(msg)

def detect_grade(run, default="1勝C"):
    explicit_grade = run.get("grade")
    if explicit_grade:
        norm_grade = normalize_text(explicit_grade)
        if norm_grade in GRADE_SCORES:
            return norm_grade

    r_name_raw = str(run.get("race_name", "") or run.get("race_title", "")).strip()
    r_name = normalize_text(r_name_raw)

    for g_level, r_list in GRADE_RACE_MAP.items():
        for race_keyword in r_list:
            norm_keyword = normalize_text(race_keyword)
            if norm_keyword and norm_keyword in r_name:
                return g_level

    if re.search(r'(\bJPN1\b|\bJPN2\b|\bJPN3\b|\bJPN\b|JPNⅠ|JPNⅡ|JPNⅢ)', r_name):
        return "JPN"
    elif re.search(r'(\bG1\b|GⅠ|\bJ\.?G1\b)', r_name):
        return "G1"
    elif re.search(r'(\bG2\b|GⅡ|\bJ\.?G2\b)', r_name):
        return "G2"
    elif re.search(r'(\bG3\b|GⅢ|\bJ\.?G3\b)', r_name):
        return "G3"
    elif re.search(r'(\(L\)|リステッド|\bL\b)', r_name):
        return "L"
    elif re.search(r'(オープン|\bOP\b)', r_name):
        return "OP"
    elif re.search(r'(3勝|3勝C|3勝クラス|1600万|1600万下)', r_name):
        return "3勝C"
    elif re.search(r'(2勝|2勝C|2勝クラス|1000万|1000万下)', r_name):
        return "2勝C"
    elif re.search(r'(1勝|1勝C|1勝クラス|500万|500万下)', r_name):
        return "1勝C"
    elif "新馬" in r_name:
        return "新馬"
    elif ("未勝利" in r_name) or ("未勝" in r_name):
        return "未勝利"

    return default

def get_jockey_score_and_rank(jockey_name):
    j_str = str(jockey_name).strip()
    
    if any(symbol in j_str for symbol in ['☆', '△', '▲', '◇']):
        return -2, "D", "減点記号付き騎手"
    
    for rank, j_list in JOCKEY_RANKS.items():
        if j_str in j_list:
            if rank == "SS": return 5, "SS", f"SSランク（{j_str}）"
            elif rank == "S": return 3, "S", f"Sランク（{j_str}）"
            elif rank == "A": return 1, "A", f"Aランク（{j_str}）"
            elif rank == "B": return 0, "B", f"Bランク（{j_str}）"
            elif rank == "C": return -1, "C", f"Cランク（{j_str}）"
            
    is_foreign_pattern = bool(re.fullmatch(r'^[\u30A0-\u30FF A-Za-z・ー\.\-]+$', j_str))
    
    if is_foreign_pattern:
        return 1, "A", f"外国人・未登録（外人表記判定: Aランク [+1点] {j_str}）"

    return -2, "D", f"その他（Dランク: {j_str}）"

def calc_raw_r_score(run):
    run_track = normalize_text(run.get("track", ""))
    race_title = normalize_text(run.get('race_name', '') or run.get('race_title', ''))

    grade = detect_grade(run, default="1勝C")
    is_jpn_race = (grade == "JPN")

    if run.get("is_foreign_or_local", False) and not is_jpn_race:
        return 0.0, "地方・海外競馬のため対象外", False

    LOCAL_TRACKS = ["大井", "川崎", "船橋", "浦和", "門別", "盛岡", "水沢", "金沢", "笠松", "名古屋", "園田", "姫路", "高知", "佐賀", "韓"]
    is_local_or_foreign = any(lt in run_track or lt in race_title for lt in LOCAL_TRACKS)
    is_valid_track = (any(t in run_track for t in JRA_TRACKS) or any(t in race_title for t in JRA_TRACKS)) and not is_local_or_foreign

    if not is_valid_track and not is_jpn_race:
        return 0.0, f"対象外の競馬場（{race_title}）のため計算対象外", False

    g_score = GRADE_SCORES.get(grade, 10)

    rank = run.get("rank", 99)
    if rank == 1: r_score = 10
    elif rank == 2: r_score = 8
    elif rank == 3: r_score = 5
    elif rank == 4: r_score = 3
    elif rank == 5: r_score = 1
    else: r_score = 0

    diff = run.get("diff", 9.9)
    if rank == 1:
        if diff <= 0.2: diff_score = 20
        elif diff <= 0.4: diff_score = 25
        else: diff_score = 30
    else:
        if diff == 0.0: diff_score = 20
        elif diff == 0.1: diff_score = 15
        elif diff == 0.2: diff_score = 12
        elif diff == 0.3: diff_score = 10
        elif diff == 0.4: diff_score = 7
        elif diff == 0.5: diff_score = 3
        else: diff_score = 0

    pop = run.get("pop", 99)
    if pop == 1: pop_score = 3
    elif pop == 2: pop_score = 2
    elif pop == 3: pop_score = 1
    else: pop_score = 0

    total = g_score + r_score + diff_score + pop_score
    detail = f"（{race_title} / 判定格付:[{grade}]）: 格点{g_score} ＋ 着順点{r_score} ＋ 着差点{diff_score} ＋ 人気点{pop_score} ＝ 生R_Score[{total}]"
    return total, detail, True

def estimate_position_type_final_corner(past_runs):
    if not past_runs:
        return "差"

    ratios = []
    for run in past_runs:
        pass_4 = run.get("final_corner_rank") or run.get("pass_4") or run.get("corner_4")
        total_horses = run.get("total_horses") or run.get("head_count") or run.get("head_num")

        if pass_4 and total_horses and total_horses > 0:
            try:
                ratio = float(pass_4) / float(total_horses)
                ratios.append(ratio)
            except (ValueError, TypeError):
                continue

    if not ratios:
        return "差"

    avg_ratio = sum(ratios) / len(ratios)

    if avg_ratio <= 0.15: return "逃"
    elif avg_ratio <= 0.40: return "先"
    elif avg_ratio <= 0.75: return "差"
    else: return "追"

def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))

def calc_support_rates(odds: List[float]) -> List[float]:
    inverse = [1.0 / x for x in odds if x > 0]
    total = sum(inverse)
    if total == 0:
        return [0.0 for _ in odds]
    return [x / total for x in inverse]

def adjust_win_rates_with_synthesis_rank(
    base_win_probs: List[float],
    synthesis_ranks: List[int],
    gamma: float = 0.30
) -> List[float]:
    """
    単勝オッズから算出した推定勝率（0.0〜1.0）に対し、
    合成順位の相対位置に応じた重み補正を掛けて再正規化する。
    """
    n = len(base_win_probs)
    if n <= 1 or len(synthesis_ranks) != n:
        return base_win_probs

    mean_rank = (n + 1) / 2.0
    denom = max(1.0, float(n - 1))

    weighted_probs = []
    for prob, rank in zip(base_win_probs, synthesis_ranks):
        rel_pos = (mean_rank - float(rank)) / denom  # 上位ほど正、下位ほど負（-0.5〜+0.5）
        multiplier = max(0.1, 1.0 + gamma * rel_pos)
        weighted_probs.append(prob * multiplier)

    total = sum(weighted_probs)
    if total <= 0.0:
        return base_win_probs
    return [p / total for p in weighted_probs]

def calc_harville_place_rates(odds: List[float]) -> List[float]:
    """
    ハーヴィルの式により各馬の3着以内確率（0.0〜1.0）を計算する。
    """
    n = len(odds)
    if n == 0:
        return []

    win_probs = calc_support_rates(odds)
    if n == 1:
        return [min(1.0, win_probs[0])]

    place_probs = [0.0] * n
    eps = 1e-12

    for a in range(n):
        p_a = win_probs[a]
        if p_a <= 0.0:
            place_probs[a] = 0.0
            continue

        # 1着確率: P1(A) = P_A
        p1 = p_a

        # 2着確率: P2(A) = sum_{j != A} P_j * (P_A / (1 - P_j))
        p2 = 0.0
        for j in range(n):
            if j == a:
                continue
            denom_j = 1.0 - win_probs[j]
            if denom_j > eps:
                p2 += win_probs[j] * (p_a / denom_j)

        # 3着確率: P3(A) = sum_{j != A} sum_{k != A, j} P_j * (P_k / (1 - P_j)) * (P_A / (1 - P_j - P_k))
        p3 = 0.0
        if n >= 3:
            for j in range(n):
                if j == a:
                    continue
                denom_j = 1.0 - win_probs[j]
                if denom_j <= eps:
                    continue
                for k in range(n):
                    if k == a or k == j:
                        continue
                    denom_jk = 1.0 - win_probs[j] - win_probs[k]
                    if denom_jk > eps:
                        p3 += win_probs[j] * (win_probs[k] / denom_j) * (p_a / denom_jk)

        place_probs[a] = min(1.0, max(0.0, p1 + p2 + p3))

    return place_probs

def adjust_place_rates_with_synthesis(
    base_place_probs: List[float],
    synthesis_scores: List[float],
    coef: float = 2.5,
    max_delta_pct: float = 5.0
) -> List[float]:
    """
    ハーヴィル式で算出した3着以内確率（0.0〜1.0）に対し、
    レース内の合成値Zスコアに基づく補正（±max_delta_pct%）を加える。
    """
    n = len(base_place_probs)
    if n == 0 or len(synthesis_scores) != n:
        return base_place_probs

    scores = np.array(synthesis_scores, dtype=float)
    mean_s = float(np.mean(scores))
    std_s = float(np.std(scores))

    adjusted = []
    for prob, s in zip(base_place_probs, scores):
        base_pct = prob * 100.0
        if std_s > 1e-9:
            z = (float(s) - mean_s) / std_s
            delta_pct = max(-max_delta_pct, min(max_delta_pct, z * coef))
        else:
            delta_pct = 0.0
        adj_pct = max(0.0, min(100.0, base_pct + delta_pct))
        adjusted.append(adj_pct / 100.0)

    return adjusted

def calculate_race_features(odds: List[float]) -> Dict:
    odds = sorted(odds)
    if len(odds) < 5:
        raise ValueError("最低5頭分の単勝オッズが必要です")
    support = calc_support_rates(odds)
    
    odds_1 = odds[0]
    odds_2 = odds[1]
    odds_3 = odds[2]
    odds_5 = odds[4] if len(odds) >= 5 else odds[-1]
    
    ratio_2_1 = odds_2 / odds_1 if odds_1 > 0 else 0
    ratio_3_1 = odds_3 / odds_1 if odds_1 > 0 else 0
    ratio_5_1 = odds_5 / odds_1 if odds_1 > 0 else 0
    
    support_1 = support[0] if len(support) > 0 else 0
    support_top2 = sum(support[:2])
    support_top3 = sum(support[:3])
    support_top5 = sum(support[:5])
    
    count_under5 = sum(x < 5 for x in odds)
    count_5_10 = sum(5 <= x < 10 for x in odds)
    count_10_20 = sum(10 <= x < 20 for x in odds)
    count_20_50 = sum(20 <= x < 50 for x in odds)
    count_over50 = sum(x >= 50 for x in odds)
    
    return {
        "出走頭数": len(odds),
        "1番人気オッズ": odds_1,
        "2番人気オッズ": odds_2,
        "3番人気オッズ": odds_3,
        "5番人気オッズ": odds_5,
        "2人気_1人気比": ratio_2_1,
        "3人気_1人気比": ratio_3_1,
        "5人気_1人気比": ratio_5_1,
        "1番人気支持率": support_1,
        "上位2頭支持率": support_top2,
        "上位3頭支持率": support_top3,
        "上位5頭支持率": support_top5,
        "5倍未満頭数": count_under5,
        "5_10倍頭数": count_5_10,
        "10_20倍頭数": count_10_20,
        "20_50倍頭数": count_20_50,
        "50倍以上頭数": count_over50,
    }

def calculate_rough_score(features: Dict) -> Dict:
    score_odds1 = clamp((features["1番人気オッズ"] - 1.5) / (6.0 - 1.5))
    score_odds2 = clamp((features["2番人気オッズ"] - 3.0) / (10.0 - 3.0))
    score_odds3 = clamp((features["3番人気オッズ"] - 4.0) / (15.0 - 4.0))
    score_odds5 = clamp((features["5番人気オッズ"] - 6.0) / (25.0 - 6.0))
    odds_score = (
        score_odds1 * 8 +
        score_odds2 * 5 +
        score_odds3 * 4 +
        score_odds5 * 3
    )
    
    ratio21_score = 1 - clamp((features["2人気_1人気比"] - 1.0) / 2.0)
    ratio31_score = 1 - clamp((features["3人気_1人気比"] - 1.0) / 3.0)
    ratio51_score = 1 - clamp((features["5人気_1人気比"] - 1.0) / 5.0)
    ratio_score = (
        ratio21_score * 8 +
        ratio31_score * 7 +
        ratio51_score * 5
    )
    
    support1 = features["1番人気支持率"]
    support1_score = (1 - clamp((support1 - 0.15) / (0.40 - 0.15))) * 15
    
    top2_score = (1 - clamp((features["上位2頭支持率"] - 0.30) / (0.65 - 0.30)))
    top3_score = (1 - clamp((features["上位3頭支持率"] - 0.40) / (0.75 - 0.40)))
    top5_score = (1 - clamp((features["上位5頭支持率"] - 0.55) / (0.90 - 0.55)))
    concentration_score = (
        top2_score * 6 +
        top3_score * 8 +
        top5_score * 6
    )
    
    n = features["出走頭数"]
    if n > 0:
        middle_ratio = (
            features["5_10倍頭数"] +
            features["10_20倍頭数"] +
            features["20_50倍頭数"]
        ) / n
        favorite_ratio = features["5倍未満頭数"] / n
    else:
        middle_ratio = 0
        favorite_ratio = 0
        
    distribution_score = (
        clamp(middle_ratio / 0.60) * 15 +
        clamp((0.30 - favorite_ratio) / 0.30) * 5
    )
    
    horse_count_score = clamp((features["出走頭数"] - 10) / 8) * 5
    
    total_score = (
        odds_score +
        ratio_score +
        support1_score +
        concentration_score +
        distribution_score +
        horse_count_score
    )
    total_score = round(total_score, 1)
    
    if total_score < 30:
        category = "堅"
    elif total_score < 50:
        category = "並"
    elif total_score < 60:
        category = "小荒"
    elif total_score < 70:
        category = "中荒"
    else:
        category = "大荒"
        
    return {
        "荒れスコア": total_score,
        "荒れ度": category,
        "上位人気オッズ点": round(odds_score, 1),
        "オッズ比点": round(ratio_score, 1),
        "1番人気支持率点": round(support1_score, 1),
        "支持集中度点": round(concentration_score, 1),
        "オッズ分布点": round(distribution_score, 1),
        "出走頭数点": round(horse_count_score, 1),
    }

def analyze_race(odds: List[float]) -> Dict:
    features = calculate_race_features(odds)
    result = calculate_rough_score(features)
    return {
        **features,
        **result
    }

PLACE_CODE_MAP = {
    "01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
    "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"
}

# 想定倍率マトリックス定義（荒れ度 × 相手候補頭数：オッズ範囲指定に統一）
PATTERN_ODDS_RANGE_NAME = "オッズ範囲指定"
MAIN_ODDS_MATRIX_TRACKS = {"東京", "阪神", "京都"}

ODDS_MATRIX = {
    "堅":   {4: "🔴～20倍 5点",   5: "🟢～30倍 5点",   6: "🟢～40倍 6点",   7: "🟡～60倍 8点",   8: "🔴～60倍 8点",    9: "🔴～70倍 10点"},
    "並":   {4: "🟢～30倍 5点",   5: "🟢～40倍 6点",   6: "🟢～50倍 7点",   7: "🟡～60倍 8点",   8: "🔴～60倍 8点",    9: "🔴～80倍 10点"},
    "小荒": {4: "🟢～30倍 5点",   5: "🟢～40倍 6点",   6: "🟢～50倍 7点",   7: "🟡～60倍 8点",   8: "🔴～60倍 8点",    9: "🔴～90倍 12点"},
    "中荒": {4: "🟡～40倍 6点",   5: "🟢～50倍 7点",   6: "🟢～60倍 8点",   7: "🟡～60倍 8点",   8: "🔴～90倍 12点",   9: "🔴～100倍 15点"},
    "大荒": {4: "🔴～40倍 6点",   5: "🔴～40倍 6点",   6: "🟡～60倍 8点",   7: "🟡～70倍 10点",  8: "🔴～120倍 20点",  9: "🔴～120倍 20点"},
}

ODDS_MATRIX_OTHER = {
    "堅":   {4: "🔴～20倍 5点",   5: "🟢～30倍 5点",   6: "🟢～40倍 6点",   7: "🟡～60倍 8点",   8: "🔴～60倍 8点",    9: "🔴～70倍 10点"},
    "並":   {4: "🟢～30倍 5点",   5: "🟢～40倍 6点",   6: "🟢～50倍 7点",   7: "🟡～60倍 8点",   8: "🔴～60倍 8点",    9: "🔴～80倍 10点"},
    "小荒": {4: "🟢～30倍 5点",   5: "🟢～40倍 6点",   6: "🟢～50倍 7点",   7: "🟡～60倍 8点",   8: "🔴～60倍 8点",    9: "🔴～90倍 12点"},
    "中荒": {4: "🟡～40倍 6点",   5: "🟢～50倍 7点",   6: "🟢～60倍 8点",   7: "🟡～60倍 8点",   8: "🔴～90倍 12点",   9: "🔴～100倍 15点"},
    "大荒": {4: "🔴～40倍 6点",   5: "🔴～40倍 6点",   6: "🟡～60倍 8点",   7: "🟡～70倍 10点",  8: "🔴～120倍 20点",  9: "🔴～120倍 20点"},
}

def get_matrix_odds(pattern: str, n_aite: int, matrix_pattern: str = PATTERN_ODDS_RANGE_NAME, track: str = "東京") -> str:
    target_matrix = ODDS_MATRIX if track in MAIN_ODDS_MATRIX_TRACKS else ODDS_MATRIX_OTHER
    if pattern not in target_matrix:
        return "20倍以上"
    if n_aite <= 4:
        key = 4
    elif n_aite >= 9:
        key = 9
    else:
        key = n_aite
    return target_matrix[pattern].get(key, "20倍以上")

def run_pipeline(df, race_info, good_horses=None, bad_horses=None, is_simple=False, trend="フラット", matrix_pattern=PATTERN_ODDS_RANGE_NAME):
    if good_horses is None: good_horses = []
    if bad_horses is None: bad_horses = []
    active_matrix_pattern = PATTERN_ODDS_RANGE_NAME

    raw_text = str(race_info.get("raw_header", "")) + str(race_info.get("race_name", "")) + str(race_info.get("track", ""))
    
    track = next((t for t in JRA_TRACKS if t in raw_text), race_info.get("track_name", "東京"))
    race_no = race_info.get("race_no") or (int(re.search(r'(\d{1,2})\s*R', raw_text, re.IGNORECASE).group(1)) if re.search(r'(\d{1,2})\s*R', raw_text, re.IGNORECASE) else 11)

    df_target = df.copy().reset_index(drop=True)
    df_target["is_good_condition"] = df_target["馬番"].isin(good_horses)
    df_target["is_bad_condition"] = df_target["馬番"].isin(bad_horses)

    try:
        tansho_odds = sorted([float(o) for o in df_target["単勝オッズ"].dropna() if float(o) > 0])
    except Exception:
        tansho_odds = []

    under_10_count = sum(1 for o in tansho_odds if o <= 10.0)
    if under_10_count <= 3:
        under_10_mark = "🟡"
    elif under_10_count <= 4:
        under_10_mark = "🟢"
    else:
        under_10_mark = "🔴"
    under_10_str = f"{under_10_mark}{under_10_count}頭"

    under_30_count = sum(1 for o in tansho_odds if o <= 30.0)
    if under_30_count <= 7:
        under_30_mark = "🟢"
    elif under_30_count <= 8:
        under_30_mark = "🟡"
    else:
        under_30_mark = "🔴"
    under_30_str = f"{under_30_mark}{under_30_count}頭"

    analysis_result = None
    if len(tansho_odds) >= 5:
        try:
            analysis_result = analyze_race(tansho_odds)
            race_pattern = analysis_result["荒れ度"]
            rough_score = analysis_result["荒れスコア"]
        except Exception:
            race_pattern = "データ不足"
            rough_score = 0.0
    else:
        race_pattern = "データ不足"
        rough_score = 0.0

    surface = "ダート" if "ダート" in raw_text else ("芝" if "芝" in raw_text else str(race_info.get("track", "")))
    
    try:
        distance = int(re.sub(r'\D', '', str(race_info.get("distance", 1800))))
    except ValueError:
        distance = 1800

    race_name = race_info.get("race_name", "第XX回 レース")

    # ハンデ戦判定
    handicap_raw = str(
        race_info.get("handicap", "")
        or race_info.get("weight_type", "")
        or race_info.get("condition", "")
    )
    is_handicap = ("ハンデ" in raw_text) or ("ハンデ" in handicap_raw) or bool(race_info.get("is_handicap", False))
    handicap_suffix = " / ハンデ" if is_handicap else ""
    
    param = PARAMS.get(track, PARAMS.get("東京", {"Odds_W": 0.70, "Ability_W": 0.30}))
    odds_w, ability_w = param.get("Odds_W", 0.70), param.get("Ability_W", 0.30)

    avg_weight = df_target["斤量"].mean()

    f3_averages = []
    for idx, row in df_target.iterrows():
        f3_list = [r["f3_time"] for r in row.get("past_runs", [])[:4] if not r.get("is_foreign_or_local", False) and "f3_time" in r]
        avg_f3 = sum(f3_list) / len(f3_list) if f3_list else 999.0
        f3_averages.append((idx, avg_f3))

    f3_averages.sort(key=lambda x: x[1])
    f3_ranks = {orig_idx: rank_idx + 1 for rank_idx, (orig_idx, _) in enumerate(f3_averages)}

    phase1_lines = ["#### ■ PHASE 1：全頭「補正前」R_Score計算"]
    phase2_lines = ["#### ■ PHASE 2：全頭「補正後」Adj_R_Score＆最終スコア計算\n"]

    weights = [1.00, 0.90, 0.90, 0.90]
    calculated_horses = []

    for idx, row in df_target.iterrows():
        h_num, h_name = row["馬番"], row["馬名"]
        past_runs = row.get("past_runs", [])[:4]

        valid_ranks = []
        for r in past_runs:
            try:
                rk = int(r.get("rank", 99))
                if 1 <= rk <= 28:
                    valid_ranks.append(rk)
            except (ValueError, TypeError):
                continue
        top3_rate_4 = round((sum(1 for rk in valid_ranks if rk <= 3) / len(valid_ranks) * 100), 1) if valid_ranks else 0.0
        
        raw_pos = row.get("位置取り")
        pos_type = str(raw_pos).strip() if raw_pos and not pd.isna(raw_pos) and str(raw_pos).strip() not in ["", "nan"] else estimate_position_type_final_corner(past_runs)

        phase1_lines.append(f"##### **【馬番{h_num}：{h_name}】")
        
        adj_scores, raw_scores_info, jra_valid_count = [], [], 0
        
        for run_i, run in enumerate(past_runs):
            run_label = ["前走", "2走前", "3走前", "4走前"][run_i]
            raw_score, detail, is_jra = calc_raw_r_score(run)
            
            if is_jra:
                jra_valid_count += 1
                adj_val = round(raw_score * weights[run_i], 2)
                adj_scores.append((adj_val, run.get("distance", distance), run_label))
                raw_scores_info.append((run_label, raw_score, weights[run_i], adj_val))
            phase1_lines.append(f"* {run_label}：{detail}")

        phase1_lines.append("")

        N = jra_valid_count if jra_valid_count > 0 else 1
        phase2_lines.append(f"##### **【馬番{h_num}：{h_name}（実出走数 N = {N}）】")

        tot_adj = round(sum(a_val for _, _, _, a_val in raw_scores_info), 2)
        for r_label, r_raw, w, a_val in raw_scores_info:
            phase2_lines.append(f"* {r_label}：{r_raw} × {w:.2f} ＝ Adj_R_Score [{a_val:.2f}]")
        phase2_lines.append(f"Adj_R_Score合計 ＝ {tot_adj:.2f}")

        var_A = round(tot_adj / N, 2)

        distance_scores = [
            calc_raw_r_score(run)[0] * (1.00 if abs(int(run.get("distance", distance)) - distance) <= 200 else (0.85 if abs(int(run.get("distance", distance)) - distance) <= 400 else 0.45))
            for run in past_runs if calc_raw_r_score(run)[2]
        ]
        distance_aptitude = sum(distance_scores) / len(distance_scores) if distance_scores else var_A
        dist_adj = round(max(-5.0, min(5.0, (distance_aptitude - var_A) * 0.20)), 2)

        phase2_lines.append("\n###### 距離適性補正判定プロセス")
        phase2_lines.append(f"* 今回距離＝{distance}m | 距離適性R_Score＝{distance_aptitude:.2f} | 通常R_Score平均＝{var_A:.2f} | Dist_補正＝{dist_adj:+.2f}")

        w_diff = round(row["斤量"] - avg_weight, 2)
        weight_adj = 5 if w_diff <= -2.0 else (3 if w_diff <= -1.0 else (1 if w_diff <= -0.5 else (0 if -0.5 < w_diff < 0.5 else (-1 if w_diff < 1.0 else (-3 if w_diff < 2.0 else -5)))))

        phase2_lines.append("\n###### 斤量補正判定プロセス")
        phase2_lines.append(f"* 平均斤量＝{avg_weight:.2f}kg | 当該馬斤量＝{row['斤量']}kg | 差＝{w_diff:+.2f}kg → Weight_補正＝{weight_adj:+d}")

        j_score, j_rank, j_desc = get_jockey_score_and_rank(row["騎手"])
        oversea_adj = 2 if past_runs and past_runs[0].get("is_foreign_or_local", False) else 0
        
        f3_rank = f3_ranks.get(idx, 99)
        f3_adj = (4 if f3_rank == 1 else (3 if f3_rank == 2 else (2 if f3_rank == 3 else (1 if f3_rank in [4, 5] else 0)))) if pos_type in ["逃", "先"] else (2 if f3_rank == 1 else (1 if f3_rank in [2, 3] else 0))
        cond_adj = 5 if row.get("is_good_condition", False) else (-5 if row.get("is_bad_condition", False) else 0)

        rest_adj = 0
        rest_weeks_str = "対象外/前走データなし"
        if past_runs and past_runs[0].get("date"):
            try:
                prev_date = datetime.strptime(past_runs[0]["date"].replace("/", "."), "%Y.%m.%d")
                current_date = datetime.strptime(race_info.get("date", "").replace("/", "."), "%Y%m%d") if race_info.get("date") else datetime.now()
                weeks = (current_date - prev_date).days // 7
                rest_weeks_str = f"前走から{weeks}週（{rest_adj:+d}点）"
            except Exception:
                rest_weeks_str = "日付解析エラー（0点）"

        OUTER_TRACKS = {"新潟": [1600, 1800, 2000], "京都": [1400, 1600, 1800, 2200, 2400, 3000, 3200], "阪神": [1600, 1800, 2400]}
        is_sashi_favored = (track == "東京") or (track in OUTER_TRACKS and distance in OUTER_TRACKS[track])
        pos_adj = 3 if (is_sashi_favored and pos_type in ["差", "追"]) or (not is_sashi_favored and pos_type in ["逃", "先"]) else 0

        try: frame_num = int(row.get("枠番", 0))
        except (ValueError, TypeError): frame_num = 0

        frame_type = "内枠" if frame_num in [1, 2] else ("外枠" if frame_num in [7, 8] else "中枠")
        is_outer_favored = (track, surface, distance) in [("新潟", "芝", 1000), ("東京", "ダート", 1600), ("中山", "ダート", 1200), ("阪神", "ダート", 1400), ("京都", "ダート", 1400), ("阪神", "芝", 1600), ("中京", "ダート", 1200)]
        is_inner_favored = (track, surface, distance) in [("東京", "芝", 2000), ("中山", "芝", 2000), ("中山", "芝", 1800), ("中山", "芝", 2200), ("阪神", "芝", 1400), ("京都", "芝", 1400), ("小倉", "芝", 1200), ("函館", "芝", 1200), ("福島", "芝", 1200), ("札幌", "芝", 1500)]

        frame_adj = 2 if (is_outer_favored and frame_type == "外枠") or (is_inner_favored and frame_type == "内枠") else 0
        trend_adj = 5 if (trend == "前有利" and pos_type in ["逃", "先"]) or (trend == "後有利" and pos_type in ["差", "追"]) else 0
        trend_desc = f"{trend}（+5点）" if trend_adj else "フラット（加点なし）"

        etc_total = j_score + oversea_adj + f3_adj + cond_adj + pos_adj + frame_adj + rest_adj + trend_adj

        phase2_lines.append("\n####### その他補正判定プロセス")
        phase2_lines.append(f"* 騎手名：{row['騎手']}（{j_desc} → {j_score:+d}点） | Etc_補正合計 ＝ {etc_total:+d}")

        final_ability_score = round(var_A + dist_adj + weight_adj + etc_total, 2)
        phase2_lines.append(f"* 変数A[{var_A:.2f}] ＋ Dist_補正[{dist_adj:+2f}] ＋ Weight_補正[{weight_adj:+d}] ＋ Etc_補正[{etc_total:+d}] ＝ 最終能力スコア[{final_ability_score:.2f}]\n")

        calculated_horses.append({
            "馬番": h_num,
            "馬名": h_name,
            "単勝オッズ": row["単勝オッズ"],
            "3着内率(4走)": top3_rate_4,
            "最終能力スコア": final_ability_score,
            "位置取り": pos_type,
            "走数": jra_valid_count
        })

    df_calc = pd.DataFrame(calculated_horses)
    max_ability_score = df_calc["最終能力スコア"].max()
    df_calc["能力スコア"] = (df_calc["最終能力スコア"] / max_ability_score * 100).round(1) if max_ability_score > 0 else 0.0

    min_odds, max_odds_val = df_calc["単勝オッズ"].min(), df_calc["単勝オッズ"].max()
    odds_range = max_odds_val - min_odds

    df_calc["オッズスコア"] = [round(100.0 * (max_odds_val - o) / odds_range, 1) if odds_range > 0 else 100.0 for o in df_calc["単勝オッズ"]]
    df_calc["能力順位"] = df_calc["能力スコア"].rank(ascending=False, method="min").astype(int)
    df_calc["オッズ順位"] = df_calc["単勝オッズ"].rank(ascending=True, method="min").astype(int)

    phase5_lines = ["#### ■ PHASE 5：全頭合成値（馬番順リスト）\n"]
    for idx, r in df_calc.iterrows():
        ab_term, odds_term = round(r["能力スコア"] * ability_w, 2), round(r["オッズスコア"] * odds_w, 2)
        syn_val = round(ab_term + odds_term, 2)
        df_calc.loc[idx, ["能力項", "オッズ項", "合成値"]] = [ab_term, odds_term, syn_val]
        phase5_lines.append(f"馬番{r['馬番']} [{r['馬名']}]：能力項[{ab_term:.2f}] ＋ オッズ項[{odds_term:.2f}] ＝ 合成値[{syn_val:.2f}]")

    # 合成値などの降順でソートし、正しい「合成順位」を算出・保持する
    df_sorted = df_calc.sort_values(by=["合成値", "能力スコア", "オッズ順位", "馬番"], ascending=[False, False, False, True]).reset_index(drop=True)
    df_sorted["合成順位"] = range(1, len(df_sorted) + 1)
    
    # 最終ランキング表示のために単勝オッズ昇順に並び替え
    df_sorted = df_sorted.sort_values(by="単勝オッズ", ascending=True).reset_index(drop=True)

    # ハーヴィルの式（単勝オッズからの推定勝率 P_i に合成順位補正、複勝率 P_1 + P_2 + P_3 に合成値補正）で算出
    odds_for_harville = [float(o) if pd.notna(o) and float(o) > 0 else 0.0 for o in df_sorted["単勝オッズ"]]
    base_win_probs = calc_support_rates(odds_for_harville)
    adjusted_win_probs = adjust_win_rates_with_synthesis_rank(
        base_win_probs,
        df_sorted["合成順位"].tolist(),
        gamma=0.30
    )

    harville_place_probs = calc_harville_place_rates(odds_for_harville)
    adjusted_place_probs = adjust_place_rates_with_synthesis(
        harville_place_probs,
        df_sorted["合成値"].tolist(),
        coef=2.5,
        max_delta_pct=5.0
    )

    df_sorted["勝率(MC)"] = [round(p * 100.0, 1) for p in adjusted_win_probs]
    df_sorted["複勝率(MC)"] = [round(p * 100.0, 1) for p in adjusted_place_probs]
    df_sorted["期待値"] = (df_sorted["単勝オッズ"] * (df_sorted["勝率(MC)"] / 100.0)).round(2)

    sorted_by_odds = df_sorted.sort_values(by="単勝オッズ").reset_index(drop=True)

    PATTERN_DESCS = {
        "堅": "オッズが上位に集中、堅い決着",
        "並": "標準的なオッズ分布、堅実から中位人気の決着",
        "小荒": "中位人気馬にもチャンスあり、少し荒れる",
        "中荒": "人気が割れており、中穴層の台頭で中程度荒れる",
        "大荒": "オッズが大きく分散、大波乱が十分に想定される",
        "データ不足": "条件を満たさず、レンジを無理に決めない"
    }

    pattern_desc = PATTERN_DESCS.get(race_pattern, "")

    odds_1 = sorted_by_odds.iloc[0]["単勝オッズ"] if not sorted_by_odds.empty else 1.0
    fav1_num = sorted_by_odds.iloc[0]["馬番"] if len(sorted_by_odds) >= 1 else 1
    fav2_num = sorted_by_odds.iloc[1]["馬番"] if len(sorted_by_odds) >= 2 else fav1_num
    
    # 軸候補は常に1番人気と2番人気の2頭とする
    is_single_jiku = False
    jiku_horses = sorted_by_odds.iloc[:2] if len(sorted_by_odds) >= 2 else sorted_by_odds

    jiku_nums = jiku_horses["馬番"].tolist()
    jiku_display_str = ", ".join(map(str, jiku_nums)) if jiku_nums else "該当なし"

    jiku_1_num = jiku_nums[0] if len(jiku_nums) >= 1 else 1
    jiku_2_num = jiku_nums[1] if len(jiku_nums) >= 2 else jiku_1_num

    if len(sorted_by_odds) >= 2:
        o1 = sorted_by_odds.iloc[0]["単勝オッズ"]
        o2 = sorted_by_odds.iloc[1]["単勝オッズ"]
        jiku_odds_str = f"{o1:.1f}倍 / {o2:.1f}倍"
    else:
        jiku_odds_str = f"{odds_1:.1f}倍,-"

    df_without_jiku = df_sorted[~df_sorted["馬番"].isin(set(jiku_nums))].copy()
    
    # ★★相手候補の選定条件：荒れ度が「堅」は 複勝率(MC) >= 10.0%、それ以外は 複勝率(MC) >= 10.0% AND 単勝オッズ < 30.0倍
    min_fukusho_rate = 10.0 if race_pattern in ["堅"] else 10.0
    aite_cond = (df_without_jiku["複勝率(MC)"] >= min_fukusho_rate) & (df_without_jiku["単勝オッズ"] < 30.0)
    aite_df = df_without_jiku[aite_cond].sort_values(by="合成順位")
    
    aite_df_sorted = aite_df.sort_values(by="単勝オッズ")
    base_aite_list = aite_df_sorted["馬番"].tolist()

    if not is_single_jiku and len(sorted_by_odds) >= 2:
        aite_list_1 = base_aite_list.copy()
        if fav2_num not in aite_list_1:
            aite_list_1.append(fav2_num)
        aite_list_1 = sorted(aite_list_1, key=lambda h: df_sorted[df_sorted["馬番"] == h]["単勝オッズ"].values[0] if not df_sorted[df_sorted["馬番"] == h].empty else 999.0)

        aite_list_2 = base_aite_list.copy()
        if fav1_num not in aite_list_2:
            aite_list_2.append(fav1_num)
        aite_list_2 = sorted(aite_list_2, key=lambda h: df_sorted[df_sorted["馬番"] == h]["単勝オッズ"].values[0] if not df_sorted[df_sorted["馬番"] == h].empty else 999.0)
    else:
        aite_list_1 = base_aite_list
        aite_list_2 = base_aite_list

    selected_horse_numbers = set(jiku_nums) | set(aite_list_1) | set(aite_list_2)

    # 「買い目候補の1番下以外」= 買い目候補（selected_horse_numbers）のうち、単勝オッズ最高（リスト末尾＝1番下）以外の馬番
    selected_sorted_by_odds = sorted_by_odds[sorted_by_odds["馬番"].isin(selected_horse_numbers)]
    if len(selected_sorted_by_odds) > 1:
        candidate_non_bottom_numbers = set(selected_sorted_by_odds.iloc[:-1]["馬番"].astype(int).tolist())
    else:
        candidate_non_bottom_numbers = set()

    odds_fault_nums = []
    odds_fault_ranks = []
    if len(sorted_by_odds) >= 2:
        for i in range(len(sorted_by_odds) - 1):
            curr_row = sorted_by_odds.iloc[i]
            next_row = sorted_by_odds.iloc[i + 1]
            curr_o = curr_row["単勝オッズ"]
            next_o = next_row["単勝オッズ"]
            if curr_o > 0 and (next_o / curr_o) >= 2.0:
                odds_fault_nums.append(int(curr_row["馬番"]))
                odds_fault_ranks.append(int(curr_row.get("オッズ順位", i + 1)))

    if not odds_fault_nums:
        odds_fault_str = "🟢なし"
    else:
        has_3rd_fav_fault = any(r == 3 for r in odds_fault_ranks)
        has_candidate_non_bottom_fault = any(h in candidate_non_bottom_numbers for h in odds_fault_nums)
        if has_3rd_fav_fault:
            fault_mark = "🔴"
        elif has_candidate_non_bottom_fault:
            fault_mark = "🟡"
        else:
            fault_mark = "🟢"
        odds_fault_str = f"{fault_mark}{', '.join(map(str, odds_fault_nums))}"

    n_aite_1 = len(aite_list_1)

    # 相手候補の表示からは軸馬を除外する（4. 入力用買い目の計算は aite_list_1 / aite_list_2 を維持）
    jiku_set = set(jiku_nums)
    aite_display_list = [h for h in aite_list_1 if h not in jiku_set]
    n_aite_display = len(aite_display_list)
    aite_nums_str = f"{', '.join([str(h) for h in aite_display_list])}（{n_aite_display}頭）" if aite_display_list else "該当なし"

    odds_condition = get_matrix_odds(race_pattern, n_aite_1, matrix_pattern=active_matrix_pattern, track=track)

    is_data_insufficient = (race_pattern == "データ不足")
    has_symbol_in_odds = ("🟡" in str(odds_condition)) or ("🔴" in str(odds_condition)) or ("見送り" in str(odds_condition))
    is_marked_purchase = not (is_data_insufficient or has_symbol_in_odds)
    purchase_verdict = "購入" if is_marked_purchase else "見送り"

    if len(tansho_odds) >= 5 and analysis_result is not None:
        display_race_pattern = f"{race_pattern}{'（購入対象）' if is_marked_purchase else '（見送り対象）'}"
        analysis_table_md = (
            "\n| 荒れ度判定 | 荒れスコア | 1番人気オッズ | 2番人気オッズ | 3番人気オッズ | 1番人気支持率 |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            f"| **{display_race_pattern}** | **{rough_score}点** | {analysis_result['1番人気オッズ']:.1f}倍 | {analysis_result['2番人気オッズ']:.1f}倍 | {analysis_result['3番人気オッズ']:.1f}倍 | {analysis_result['1番人気支持率']*100:.1f}% |"
        )
    elif len(tansho_odds) >= 5:
        analysis_table_md = "\n* **荒れ度分析**: 計算エラー"
    else:
        analysis_table_md = "\n* **荒れ度分析**: データ不足のため算出不可"

    def split_by_place_rate(horse_nums, rate_map, threshold: float = 15.0):
        high_group = []
        low_group = []
        seen_low = False

        for h in horse_nums:
            rate = float(rate_map.get(h, 0.0))
            if not seen_low and rate >= threshold:
                high_group.append(h)
            else:
                seen_low = True
                low_group.append(h)

        return high_group, low_group

    def format_aite_str(horse_nums, rate_map, threshold: float = 20.0):
        high_group, low_group = split_by_place_rate(horse_nums, rate_map, threshold=threshold)
        if high_group and low_group:
            return f"{','.join(map(str, high_group))} / {','.join(map(str, low_group))}"
        return ",".join(map(str, horse_nums))

    place_rate_map = {
        row["馬番"]: float(row["複勝率(MC)"])
        for _, row in df_sorted.iterrows()
    }

    def format_input_bet_line(jiku_num, aite_list, rate_map):
        if not aite_list:
            return f"{jiku_num}-該当なし（0点）"

        # 3連複フォーメーション [jiku_num] - [high_group] - [all_aite] の重複なし組み合わせ数
        high_group, _ = split_by_place_rate(aite_list, rate_map, threshold=20.0)
        leg1 = [jiku_num]
        leg2 = list(dict.fromkeys(high_group if high_group else aite_list))
        leg3 = list(dict.fromkeys([h for h in aite_list if h != jiku_num]))
        combos = {
            frozenset((a, b, c))
            for a, b, c in itertools.product(leg1, leg2, leg3)
            if len({a, b, c}) == 3
        }
        pts = len(combos)

        aite_str = format_aite_str(aite_list, rate_map)
        return f"{jiku_num} - {aite_str}（{pts}点）"

    def format_second_fav_bet_line(j1_num, j2_num, aite_list, rate_map):
        axis_pair = f"{j1_num},{j2_num}"
        axis_set = {j1_num, j2_num}
        rest_aite = [h for h in aite_list if h not in axis_set]

        # 3連複フォーメーション [j1, j2] - [j1, j2, high_group] - [j1, j2, rest_aite] の重複なし組み合わせ数
        high_group, _ = split_by_place_rate(rest_aite, rate_map, threshold=20.0)
        leg1 = list(dict.fromkeys([j1_num, j2_num]))
        leg2 = list(dict.fromkeys([j1_num, j2_num] + (high_group if high_group else rest_aite)))
        leg3 = list(dict.fromkeys([j1_num, j2_num] + rest_aite))
        combos = {
            frozenset((a, b, c))
            for a, b, c in itertools.product(leg1, leg2, leg3)
            if len({a, b, c}) == 3
        }
        pts = len(combos)

        if not rest_aite:
            return f"{axis_pair}-{axis_pair}（{pts}点）"
        rest_str = format_aite_str(rest_aite, rate_map)
        return f"{axis_pair} - {axis_pair},{rest_str}（{pts}点）"

    if is_single_jiku:
        bet_line_1 = format_input_bet_line(jiku_1_num, aite_list_1, place_rate_map)
        buying_lines = [
            "**【買い目候補】**  ",
            f"軸候補 ：{jiku_display_str}  ",
            f"相手候補：{aite_nums_str}",
            "\n#### 4. 入力用買い目\n",
            f"* 1番人気軸：{bet_line_1}"
        ]
    else:
        bet_line_1 = format_input_bet_line(jiku_1_num, aite_list_1, place_rate_map)
        bet_line_2 = format_second_fav_bet_line(jiku_1_num, jiku_2_num, aite_list_2, place_rate_map)
        buying_lines = [
            "**【買い目候補】**  ",
            f"軸候補 ：{jiku_display_str}  ",
            f"相手候補：{aite_nums_str}",
            "\n#### 4. 入力用買い目\n",
            f"* 1番人気軸  ：{bet_line_1}",
            f"* 1,2番人気軸：{bet_line_2}",
        ]

    phase6_lines = [
        "#### ■ PHASE 6：最終ランキングと買い目\n",
        f"#### 1. レース情報\n",#[{race_name} / {track}{race_no}R / {surface} / {distance}m]",
        f"\n* **荒れ度分析（スコア判定）**:\n{analysis_table_md}",
        f"\n* **荒れ度分析（スコア判定）**:\n{analysis_table_md}\n\n  荒れ度判定の基準：堅＜30、並＜50、小荒＜60、中荒＜70、大荒≧70",
    ]

    phase6_lines.append("\n#### 2. 最終ランキング\n| 順位 | 馬 | オッズ | 3着内率 | 合成値(順位) | オッズ(順位) | 能力(順位) | 勝率 | 複勝率 | 位置 | 走数 |\n| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")

    for idx, r in df_sorted.iterrows():
        prefix = "**" if r["馬番"] in selected_horse_numbers else ""
        phase6_lines.append(f"| {prefix}{idx + 1}{prefix} | {prefix}{r['馬番']} {r['馬名']}{prefix} | {prefix}{r['単勝オッズ']}倍{prefix} | {prefix}{r['3着内率(4走)']:.1f}%{prefix} | {prefix}{r['合成値']:.2f} ({r['合成順位']}位){prefix} | {prefix}{r['オッズスコア']:.1f} ({r['オッズ順位']}位){prefix} | {prefix}{r['能力スコア']:.1f} ({r['能力順位']}位){prefix} | {prefix}{r['勝率(MC)']:.1f}%{prefix} | {prefix}{r['複勝率(MC)']:.1f}%{prefix} | {prefix}{r.get('位置取り', '差')}{prefix} | {prefix}{r.get('走数', 0)}{prefix} |")

    def get_odds_signal(odds_val: float) -> str:
        if odds_val < 3.0:
            return "🟢"
        if odds_val < 4.0:
            return "🟡"
        return "🔴"

    if len(sorted_by_odds) >= 1:
        o1 = float(sorted_by_odds.iloc[0]["単勝オッズ"])
        odds_1_str = f"{get_odds_signal(o1)}{o1:.1f}倍"
    else:
        o1 = None
        odds_1_str = "-"

    if len(sorted_by_odds) >= 2:
        o2 = float(sorted_by_odds.iloc[1]["単勝オッズ"])
        odds_2_str = f"{get_odds_signal(o2)}{o2:.1f}倍"
    else:
        o2 = None
        odds_2_str = "-"

    if len(sorted_by_odds) >= 3:
        o3 = float(sorted_by_odds.iloc[2]["単勝オッズ"])
        odds_3_str = f"{get_odds_signal(o3)}{o3:.1f}倍"
    else:
        o3 = None
        odds_3_str = "-"

    if o1 is not None and o2 is not None:
        diff_2_1 = round(o2 - o1, 1)
        if diff_2_1 <= 0.2:
            diff_mark = "🔴"
        elif diff_2_1 <= 0.5:
            diff_mark = "🟡"
        else:
            diff_mark = "🟢"
        jiku_select_str = f"{odds_1_str} / {odds_2_str} / {odds_3_str}\u3000{diff_mark}オッズ差{diff_2_1:.1f}"
    else:
        jiku_select_str = f"{odds_1_str} / {odds_2_str} / {odds_3_str}"

    def format_pop_eval(row_series) -> str:
        syn_rank = int(row_series["合成順位"])
        odds_rank = int(row_series["オッズ順位"])
        ab_rank = int(row_series["能力順位"])
        rank_sum = syn_rank + odds_rank + ab_rank

        if rank_sum == 3:
            mark = "🟢"
        elif rank_sum <= 6:
            mark = "🟡"
        else:
            mark = "🔴"

        return (
            f"{mark}{row_series['合成値']:.2f} ({syn_rank}位) / "
            f"{row_series['オッズスコア']:.1f} ({odds_rank}位) / "
            f"{row_series['能力スコア']:.1f} ({ab_rank}位)"
        )

    fav1_eval_str = format_pop_eval(sorted_by_odds.iloc[0]) if len(sorted_by_odds) >= 1 else "-"
    fav2_eval_str = format_pop_eval(sorted_by_odds.iloc[1]) if len(sorted_by_odds) >= 2 else "-"

    phase6_lines.extend([
        f"\n#### 3. 買い目判定（会場: {track}{race_no}R / {surface} / {distance}m{handicap_suffix}）\n",
        f"* **レース判定結果**：{race_pattern}（{odds_condition}）",
        f"* **軸選定**： {jiku_select_str}",
        f"* **1番人気評価**：{fav1_eval_str}",
        f"* **2番人気評価**：{fav2_eval_str}",
        f"* **オッズ10倍以下の頭数**：{under_10_str}",
        f"* **オッズ30倍以下の頭数**：{under_30_str}",
        f"* **オッズ断層**：{odds_fault_str} \n"
    ])
    phase6_lines.extend(buying_lines)

    phase6_lines.extend([
        "\n#### 5. 注意事項\n",
        "* ",
        "* ",
    ])

    return "\n".join(phase6_lines if is_simple else phase1_lines + phase2_lines + phase5_lines + ["\n#### ■ 3-3. 軸馬・相手馬決定判定プロセス"] + phase6_lines)