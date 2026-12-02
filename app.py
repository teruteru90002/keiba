import streamlit as st
import pandas as pd
import re
import unicodedata
import time
from datetime import datetime
from logic_2 import run_pipeline, RACE_GRADE_DICT, detect_grade

# 画面上のヘッダーや右上のメニューを非表示にする設定
st.markdown(
    """
    <style>
    #MainMenu {visibility: hidden;}
    header {visibility: hidden;}
    footer {visibility: hidden;}
    </style>
    """,
    unsafe_allow_html=True,
)

st.set_page_config(page_title="Ver2.18 競馬分析システム（競馬ラボ対応）", layout="centered", initial_sidebar_state="collapsed")

st.markdown("""
    <style>
    div[data-testid="stMarkdownContainer"] table {
        font-size: 0.82rem !important;
        width: 100% !important;
    }
    div[data-testid="stMarkdownContainer"] table th,
    div[data-testid="stMarkdownContainer"] table td {
        padding: 4px 6px !important;
        white-space: nowrap !important;
    }
    /* テーブル内の太字（**...**）を強調（ライトモード：黒文字） */
    div[data-testid="stMarkdownContainer"] table strong,
    div[data-testid="stMarkdownContainer"] table b {
        font-weight: 900 !important;
        color: #000000 !important;
    }
    /* ダークモード時は白文字＋ハイライト背景で視認性を確保 */
    @media (prefers-color-scheme: dark) {
        div[data-testid="stMarkdownContainer"] table strong,
        div[data-testid="stMarkdownContainer"] table b {
            font-weight: 900 !important;
            color: #ffffff !important;
            background-color: rgba(255, 255, 255, 0.14) !important;
            padding: 1px 3px !important;
            border-radius: 3px !important;
        }
    }
    </style>
""", unsafe_allow_html=True)

st.markdown("### 🏇 競馬分析システム Ver2.18（競馬ラボ対応）")
st.write("競馬ラボの出馬表テキストに基づき、過去バイアスゼロ・完全固定ロジックで自動分析を実行します。")

# --- セッション状態の初期化 ---
if "race_text" not in st.session_state:
    st.session_state.race_text = ""
if "good_input_str" not in st.session_state:
    st.session_state.good_input_str = ""
if "bad_input_str" not in st.session_state:
    st.session_state.bad_input_str = ""
if "is_simple" not in st.session_state:
    st.session_state.is_simple = True  
if "trend_input" not in st.session_state:
    st.session_state.trend_input = "フラット"
if "analysis_result" not in st.session_state:
    st.session_state.analysis_result = None
if "df_parsed" not in st.session_state:
    st.session_state.df_parsed = None

def clear_all():
    st.session_state.race_text = ""
    st.session_state.good_input_str = ""
    st.session_state.bad_input_str = ""
    st.session_state.is_simple = True  
    st.session_state.trend_input = "フラット"
    st.session_state.analysis_result = None
    st.session_state.df_parsed = None

# 1. 出馬表テキストエリア
raw_input = st.text_area(
    "競馬ラボの出馬表ページテキストをここに貼り付けてください",
    key="race_text",
    height=140,
    placeholder="競馬ラボの出馬表（馬柱）ページを全選択してペースト...",
    label_visibility="visible"
)

# 2. 当日状態（調子）・傾向の設定
st.subheader("⚙️ 設定・補正")

trend_input = st.selectbox(
    "📊 当日傾向",
    options=["フラット", "前有利", "後有利"],
    key="trend_input",
    help="フラット: 加点なし / 前有利: 逃げ・先行 +5点 / 後有利: 差し・追い +5点"
)

col_good, col_bad = st.columns(2)

with col_good:
    good_input_str = st.text_input(
        "🟢 調子のいい馬（能力スコア +5点）",
        key="good_input_str",
        placeholder="例: 1, 3, 10",
        help="馬番をカンマ区切りで入力してください（例: 1,3,10）"
    )

with col_bad:
    bad_input_str = st.text_input(
        "🔴 調子の悪い馬（能力スコア -5点）",
        key="bad_input_str",
        placeholder="例: 2, 5, 12",
        help="馬番をカンマ区切りで入力してください（例: 2,5,12）"
    )

# 3. ボタン2つ（分析実行・クリア）
col_run, col_clear = st.columns([1, 1])

with col_run:
    run_clicked = st.button("🚀 分析を実行", type="primary", use_container_width=True)

with col_clear:
    st.button("🗑️ クリア", on_click=clear_all, use_container_width=True)

# 4. ボタンの下に簡易表示チェックボックスを配置
is_simple = st.checkbox("⚡ 簡易表示（計算過程を省略し、最終結果のみ表示）", key="is_simple")

def parse_horse_numbers(input_str):
    if not input_str.strip():
        return []
    horses = []
    for item in input_str.replace("，", ",").split(","):
        item = item.strip()
        if item.isdigit():
            horses.append(int(item))
    return horses

KANJI_REPLACE_MAP = str.maketrans({
    "戶": "戸", "⺠": "民", "櫻": "桜", "髙": "高", "﨑": "崎",
    "廐": "厩", "眞": "真", "實": "実", "榮": "栄", "國": "国",
    "萬": "万", "廣": "広", "島": "島", "澤": "沢"
})

def preprocess_raw_text(text):
    text = text.translate(KANJI_REPLACE_MAP)
    text_norm = unicodedata.normalize("NFKC", text)
    for race_name, grade in RACE_GRADE_DICT.items():
        if race_name in text_norm:
            text_norm = re.sub(
                re.escape(race_name) + r'[\s\u3000]*[\(（]?(1勝C|1勝クラス|2勝C|2勝クラス|3勝C|3勝クラス|未勝利|新馬|OP)[\)）]?',
                f"{race_name}（{grade}）",
                text_norm
            )
    return text_norm

# --- 競馬ラボ用：レース基本情報解析関数 ---
def parse_race_info(text):
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    
    # 例: 2026/11/29(日) 5回東京8日目
    date_match = re.search(r'(\d{4})/(\d{1,2})/(\d{1,2})\([日月火水木金土]\)\s*\d+回(東京|中山|阪神|京都|中京|小倉|新潟|福島|札幌|函館)\d+日目', text)
    if date_match:
        race_date = f"{date_match.group(1)}{int(date_match.group(2)):02d}{int(date_match.group(3)):02d}"
        track_name = date_match.group(4)
    else:
        d_m = re.search(r'(\d{4})[年\/.-](\d{1,2})[月\/.-](\d{1,2})', text)
        race_date = f"{d_m.group(1)}{int(d_m.group(2)):02d}{int(d_m.group(3)):02d}" if d_m else datetime.now().strftime("%Y%m%d")
        t_m = re.search(r'(東京|中山|阪神|京都|中京|小倉|新潟|福島|札幌|函館)競馬|(東京|中山|阪神|京都|中京|小倉|新潟|福島|札幌|函館)', text)
        track_name = (t_m.group(1) or t_m.group(2)) if t_m else "東京"

    # レース番号の取得（"当日レース一覧"の直後にある "12R" などを優先）
    r_no_match = re.search(r'当日レース一覧\s*(\d{1,2})R', text)
    if not r_no_match:
        r_no_match = re.search(r'(\d{1,2})R\s*\n\s*\d{4}/\d{1,2}/\d{1,2}', text)
    if not r_no_match:
        r_no_match = re.search(r'(?:東京|中山|阪神|京都|中京|小倉|新潟|福島|札幌|函館)競馬\s*(\d{1,2})R', text)
    race_no = int(r_no_match.group(1)) if r_no_match else 11

    # コース種別と距離（例: "芝2400m 18頭 15:40発走"）
    dist_match = re.search(r'(芝|ダート|ダ|障害)(\d{3,4})m\s*\d+頭', text)
    if dist_match:
        surface = "ダート" if dist_match.group(1) in ["ダート", "ダ"] else dist_match.group(1)
        distance = int(dist_match.group(2))
    else:
        surface_m = re.search(r'(芝|ダート|ダ|障害)', text)
        surface = ("ダート" if surface_m.group(1) in ["ダート", "ダ"] else surface_m.group(1)) if surface_m else "芝"
        dist_m2 = re.search(r'(\d{3,4})m', text)
        distance = int(dist_m2.group(1)) if dist_m2 else 1800

    # レース名の取得（"5回東京8日目" の次行など）
    race_name = "レース"
    for i, l in enumerate(lines):
        if re.search(r'\d+回(?:東京|中山|阪神|京都|中京|小倉|新潟|福島|札幌|函館)\d+日目', l) and i + 1 < len(lines):
            race_name = lines[i + 1]
            break

    try:
        grade = detect_grade({"race_name": race_name})
    except Exception:
        grade = "1勝C"

    is_handicap = "ハンデ" in text

    return {
        "date": race_date,
        "race_no": race_no,
        "track_name": track_name,
        "track": surface,
        "distance": distance,
        "grade": grade,
        "race_name": race_name,
        "is_handicap": is_handicap,
        "raw_header": f"{track_name}{race_no}R {surface}{distance}m {race_name}"
    }

# --- 競馬ラボ用：展開予想図からの脚質マップ取得 ---
def extract_keibalab_positions(text):
    pos_map = {}
    section_m = re.search(r'展開予想図.*?(?=データ上位評価|この記事をシェアする|$)', text, re.DOTALL)
    if not section_m:
        return pos_map

    sec_text = section_m.group(0)
    current_pos = None
    label_to_type = {"逃げ": "逃", "先行": "先", "中団": "差", "後方": "追"}

    for raw_line in sec_text.splitlines():
        line = re.sub(r'^[\-\*\s]+', '', raw_line).strip()
        if line in label_to_type:
            current_pos = label_to_type[line]
        elif current_pos and line.isdigit():
            pos_map[int(line)] = current_pos

    return pos_map

# --- 競馬ラボ用：過去走パース ---
def parse_keibalab_past_runs(text, num_horses, default_distance=1800, default_year="2026"):
    # "1走前" から "5走前"（または二度目の枠番ヘッダ）までを抽出
    start_m = re.search(r'1走前', text)
    if not start_m:
        return [[] for _ in range(num_horses)]

    sub_text = text[start_m.start():]
    end_m = re.search(r'5走前', sub_text)
    if end_m:
        # 5走前見出しの直前まで（1走前〜4走前）を対象にする
        sub_text = sub_text[:end_m.start()]

    lines = [l.strip() for l in sub_text.splitlines() if l.strip()]

    # 各走スロットの直前にある開催場情報（例: "1走前3阪神4", "2走前0フラ0", "3走前5東京8"）を保持
    slot_tracks = {}
    for l in lines:
        m_slot_hdr = re.match(r'^([1-4])走前(.*)$', l)
        if m_slot_hdr:
            s_idx = int(m_slot_hdr.group(1)) - 1
            slot_tracks[s_idx] = m_slot_hdr.group(2).strip()

    # 過去走レコードの抽出（各走は "- MM/DD" で始まる）
    records = []
    i = 0
    current_slot = 0
    last_track_hint = ""

    while i < len(lines):
        line = lines[i]
        m_slot_hdr = re.match(r'^([1-4])走前(.*)$', line)
        if m_slot_hdr:
            current_slot = int(m_slot_hdr.group(1)) - 1
            last_track_hint = m_slot_hdr.group(2).strip()
            i += 1
            continue

        m_date = re.match(r'^-\s*(\d{2}/\d{2})$', line)
        if m_date and i + 5 < len(lines):
            date_mmdd = m_date.group(1)
            cond_line = re.sub(r'^-\s*', '', lines[i + 1]).strip()   # 例: 芝22雨重 / 芝239良 / ダ16晴良
            rank_line = lines[i + 2].strip()                        # 例: 3 / 中止 / 除外
            rtitle_line = lines[i + 3].strip()                      # 例: 宝塚記 	ＧⅠ
            pop_time_line = lines[i + 4].strip()                    # 例: 3人2:12.6 / --人2:56.7
            detail_line = re.sub(r'^-\s*', '', lines[i + 5]).strip() # 例: 35.0M520kg(＋4)⑪⑫⑫⑨18頭1番戸崎圭太58.0ﾒｲｼｮｳﾀ(0.5)

            # 末尾に次の走の開催場（例: "3京都9" や "0イギ0"）がくっついている場合を分離
            next_track_hint = ""
            m_tail_track = re.search(r'\)\s*(\d[^\s\)]+)$', detail_line)
            if m_tail_track:
                next_track_hint = m_tail_track.group(1).strip()
                detail_line = detail_line[:m_tail_track.start() + 1]

            # 距離・馬場種別（競馬ラボは "芝24" = 2400m、"芝239" = 2390m のように表記）
            m_cd = re.match(r'^(芝|ダ|障)(\d{2,4})', cond_line)
            if m_cd:
                surf_char = m_cd.group(1)
                surface = "ダート" if surf_char == "ダ" else ("障害" if surf_char == "障" else "芝")
                raw_d = int(m_cd.group(2))
                if raw_d < 100:
                    dist = raw_d * 100
                elif raw_d < 1000:
                    dist = raw_d * 10
                else:
                    dist = raw_d
            else:
                surface = "芝"
                dist = default_distance

            # 着順
            rank_digits = re.sub(r'\D', '', rank_line)
            rank_val = int(rank_digits) if rank_digits else 99

            # 人気
            m_pop = re.search(r'(\d+)人', pop_time_line)
            pop_val = int(m_pop.group(1)) if m_pop else 99

            # 上がり3F
            m_f3 = re.match(r'^(\d{2}\.\d)', detail_line)
            f3_val = float(m_f3.group(1)) if m_f3 else 36.0

            # 通過順（丸数字 ①〜⑱）
            circled = re.findall(r'[①-⑱]', detail_line)
            circ_map = {c: idx_c + 1 for idx_c, c in enumerate("①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱")}
            pass_order = "-".join(str(circ_map[c]) for c in circled) if circled else ""
            final_corner_rank = circ_map[circled[-1]] if circled else None

            # 頭数
            m_head = re.search(r'(\d+)頭', detail_line)
            total_horses = int(m_head.group(1)) if m_head else 16

            # 着差
            m_diff = re.search(r'\(([+-]?\d+\.\d+)\)\s*$', detail_line)
            diff_val = abs(float(m_diff.group(1))) if m_diff else 0.0

            # 競馬場・地方/海外判定
            track_hint = last_track_hint
            jra_match = re.search(r'(東京|中山|阪神|京都|中京|小倉|新潟|福島|札幌|函館)', track_hint)
            run_track = jra_match.group(1) if jra_match else track_hint

            is_foreign_or_local = (
                bool(re.match(r'^0[^\d]+0$', track_hint))
                or ("計不kg" in detail_line)
                or ("--人" in pop_time_line)
                or any(k in track_hint for k in ["大井", "川崎", "船橋", "浦和", "門別", "盛岡", "水沢", "金沢", "笠松", "名古屋", "園田", "姫路", "高知", "佐賀", "フラ", "イギ", "香港", "ドバ", "サウ", "アメ", "豪", "韓"])
            )

            clean_rtitle = re.sub(r'\s+', ' ', rtitle_line).strip()

            records.append({
                "slot": current_slot,
                "run": {
                    "date": f"{default_year}.{date_mmdd.replace('/', '.')}",
                    "race_name": clean_rtitle,
                    "rank": rank_val,
                    "total_horses": total_horses,
                    "diff": diff_val,
                    "pop": pop_val,
                    "distance": dist,
                    "surface": surface,
                    "f3_time": f3_val,
                    "pass_order": pass_order,
                    "final_corner_rank": final_corner_rank,
                    "is_foreign_or_local": is_foreign_or_local,
                    "track": run_track,
                }
            })

            if next_track_hint:
                last_track_hint = next_track_hint
            i += 6
            continue

        i += 1

    # スロットごと（1走前〜4走前）に集約し、各馬へ割り当て
    # 注意：初出走やキャリア3戦未満の馬がいる場合でも、レコードが並んだ順にスロット内で割り当てる
    past_runs_per_horse = [[] for _ in range(num_horses)]
    slot_buckets = {0: [], 1: [], 2: [], 3: []}
    for rec in records:
        s = rec["slot"]
        if s in slot_buckets:
            slot_buckets[s].append(rec["run"])

    for s in range(4):
        bucket = slot_buckets[s]
        for h_idx in range(min(num_horses, len(bucket))):
            past_runs_per_horse[h_idx].append(bucket[h_idx])

    return past_runs_per_horse

# --- 競馬ラボ用：出馬表全体のパース ---
def parse_text_to_df(text):
    # 馬柱上部ブロック（1走前より前）を対象にする
    before_past = text.split("1走前")[0] if "1走前" in text else text
    lines = [l.strip() for l in before_past.splitlines() if l.strip()]

    # 1. 枠番・馬番行の検出（例: "888777665544332211枠番181716151413121110987654321馬番..."）
    waku_list = []
    umaban_list = []
    for l in lines:
        if "枠番" in l and "馬番" in l:
            m_wu = re.search(r'(\d+)枠番(\d+)馬番', l)
            if m_wu:
                waku_str = m_wu.group(1)
                uma_str = m_wu.group(2)
                waku_list = [int(ch) for ch in waku_str]
                # 18〜1 の連番を切り出す
                n_h = len(waku_list)
                umaban_list = list(range(n_h, 0, -1))
                break

    # 2. 馬名の抽出（"母名"〜"馬 名" の直前ブロックから逆順に取得）
    horse_names = []
    try:
        idx_umamei = lines.index("馬 名")
        # 枠番・馬番行の直後から "母名" の手前までを走査
        start_scan = 0
        for idx_l, l in enumerate(lines):
            if "枠番" in l and "馬番" in l:
                start_scan = idx_l + 1
                break

        block_lines = lines[start_scan:idx_umamei]
        # 各馬のブロックは「(母父) → 馬名 → 母名 → 父名 → 印4つ」の構造
        for k in range(len(block_lines) - 1):
            curr_l = block_lines[k]
            next_l = block_lines[k + 1]
            # 母父行 "(...)" の直後に来る行が馬名
            if re.match(r'^\([^\)]+\)$', curr_l):
                if next_l not in ["B", "母名", "母父", "馬 名", "父名"] and not next_l.startswith("-"):
                    horse_names.append(next_l)
    except ValueError:
        pass

    num_horses = len(umaban_list) if umaban_list else len(horse_names)
    if num_horses == 0:
        return pd.DataFrame()

    if not umaban_list:
        umaban_list = list(range(num_horses, 0, -1))
    if len(waku_list) != num_horses:
        waku_list = [((u - 1) * 8 // num_horses) + 1 for u in umaban_list]

    # 3. 単勝オッズ・人気の抽出（"単勝(人)" を含む行）
    odds_list = []
    pop_list = []
    for l in lines:
        if "単勝(人)" in l:
            pairs = re.findall(r'(\d+\.\d+)\s*\((\d+)\)', l)
            odds_list = [float(o) for o, _ in pairs]
            pop_list = [int(p) for _, p in pairs]
            break

    # 4. 斤量の抽出（"斤量" を含む行）
    weight_list = []
    for l in lines:
        if l.endswith("斤量") and re.search(r'\d{2}\.\d', l):
            weight_list = [float(w) for w in re.findall(r'\d{2}\.\d', l)]
            break

    # 5. 騎手の抽出（"騎手" で終わる行）
    jockey_list = []
    jockey_master = [
        "坂井瑠星", "スミヨン", "戸崎圭太", "荻野極", "Mデムー", "プーシャ",
        "トーレス", "横山典弘", "ムーア", "バルザロ", "ビュイッ", "モレイラ",
        "ルメール", "古川吉洋", "Cデムー", "武豊", "丹内祐次", "マーカン",
        "川田将雅", "横山武史", "横山和生", "北村友一", "岩田望来", "松山弘平",
        "鮫島克駿", "西村淳也", "三浦皇成", "大野拓弥", "吉田豊", "高倉稜",
        "田辺裕信", "津村明秀", "菅原明良", "団野大成", "藤岡佑介", "池添謙一",
        "浜中俊", "岩田康誠", "松若風馬", "幸英明", "和田竜二", "菱田裕二",
        "富田暁", "斎藤新", "亀田温心", "角田大和", "永島まな", "今村聖奈",
        "佐々木大", "キング", "レーン", "マーフィ", "ドイル", "マクドナ"
    ]
    for l in lines:
        if l.endswith("騎手") and len(l) > 6:
            body = re.sub(r'騎手$', '', l)
            pos = 0
            while pos < len(body):
                matched = next((jk for jk in jockey_master if body.startswith(jk, pos)), None)
                if matched:
                    jockey_list.append(matched)
                    pos += len(matched)
                else:
                    # 未登録騎手対策：2〜4文字塊を拾う
                    m_unk = re.match(r'([A-Za-zァ-ヶー]{2,5}|[一-龥]{2,4})', body[pos:])
                    if m_unk:
                        jockey_list.append(m_unk.group(1))
                        pos += len(m_unk.group(1))
                    else:
                        pos += 1
            break

    # 6. 過去走・展開予想図の取得
    date_m = re.search(r'(\d{4})/\d{1,2}/\d{1,2}', text)
    default_year = date_m.group(1) if date_m else str(datetime.now().year)
    past_runs_all = parse_keibalab_past_runs(text, num_horses, default_year=default_year)
    pos_map = extract_keibalab_positions(text)

    # 7. 競馬ラボは左から「馬番18 → 馬番1」の降順で並んでいるため、昇順（1 → 18）に整列して格納
    horses = []
    for idx in range(num_horses):
        u_num = umaban_list[idx]
        w_num = waku_list[idx]
        h_name = horse_names[idx] if idx < len(horse_names) else f"馬{u_num}"
        odds_val = odds_list[idx] if idx < len(odds_list) else 99.9
        pop_val = pop_list[idx] if idx < len(pop_list) else 99
        weight_val = weight_list[idx] if idx < len(weight_list) else 57.0
        jockey_val = jockey_list[idx] if idx < len(jockey_list) else "未定"
        p_runs = past_runs_all[idx] if idx < len(past_runs_all) else []

        pos_type = pos_map.get(u_num, "差")
        if u_num not in pos_map and p_runs and p_runs[0].get("pass_order"):
            try:
                first_pos = int(p_runs[0]["pass_order"].split("-")[0])
                if first_pos == 1:
                    pos_type = "逃"
                elif first_pos <= 4:
                    pos_type = "先"
                elif first_pos <= 9:
                    pos_type = "差"
                else:
                    pos_type = "追"
            except (ValueError, IndexError):
                pass

        horses.append({
            "枠番": w_num,
            "馬番": u_num,
            "馬名": h_name,
            "単勝オッズ": odds_val,
            "人気": pop_val,
            "斤量": weight_val,
            "騎手": jockey_val,
            "位置取り": pos_type,
            "取得過去走数": f"{len(p_runs)}走分" if len(p_runs) > 0 else "初出走",
            "past_runs": p_runs
        })

    df = pd.DataFrame(horses)
    if not df.empty:
        df = df.sort_values(by="馬番", ascending=True).reset_index(drop=True)
    return df

st.divider()

if run_clicked:
    if not raw_input.strip():
        st.warning("⚠️ 出馬表テキストを入力してください。")
    else:
        progress_bar = st.progress(0)
        status_text = st.empty()
        
        status_text.text("⚙️ 1/3 競馬ラボ出馬表および過去4走データを解析中...")
        progress_bar.progress(25)
        time.sleep(0.3)
        
        cleaned_input = preprocess_raw_text(raw_input)
        
        race_info = parse_race_info(cleaned_input)
        df_parsed = parse_text_to_df(cleaned_input)
        
        if df_parsed.empty:
            progress_bar.empty()
            status_text.empty()
            st.error("⚠️ テキストから馬データを読み取れませんでした。競馬ラボの馬柱ページ全体がコピーされているか確認してください。")
        else:
            st.session_state.df_parsed = df_parsed
            
            status_text.text("🔍 2/3 スコアリング・フィルター処理を実行中...")
            progress_bar.progress(65)
            time.sleep(0.4)
            
            good_horses = parse_horse_numbers(good_input_str)
            bad_horses = parse_horse_numbers(bad_input_str)
            
            result = run_pipeline(
                df_parsed, 
                race_info, 
                good_horses=good_horses, 
                bad_horses=bad_horses,
                is_simple=is_simple,
                trend=trend_input
            )
            st.session_state.analysis_result = result
            
            status_text.text("✅ 3/3 分析が正常に完了しました！")
            progress_bar.progress(100)
            time.sleep(0.3)
            
            progress_bar.empty()
            status_text.empty()
            st.success("分析完了！")

if st.session_state.df_parsed is not None and not st.session_state.df_parsed.empty and not st.session_state.is_simple:
    st.subheader(f"📋 解析された出馬表 （検出馬数: {len(st.session_state.df_parsed)}頭）")
    
    df_display = st.session_state.df_parsed.copy()
    
    md_table_lines = [
        "| 枠番 | 馬番 | 馬名 | 単勝オッズ | 人気 | 斤量 | 騎手 | 位置取り | 取得過去走数 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"
    ]
    
    for _, r in df_display.iterrows():
        past_runs_count = f"{len(r['past_runs'])}走分" if len(r['past_runs']) > 0 else "初出走"
        pos_type = r.get("位置取り", "差")
        odds_str = f"{r['単勝オッズ']:.1f}"
        
        md_table_lines.append(
            f"| {r['枠番']} | {r['馬番']} | {r['馬名']} | {odds_str} | {r['人気']} | {r['斤量']} | {r['騎手']} | {pos_type} | {past_runs_count} |"
        )
        
    st.markdown("\n".join(md_table_lines))

if st.session_state.analysis_result:
    st.markdown("---")
    st.markdown(st.session_state.analysis_result)