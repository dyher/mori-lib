#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
末日聖戰 www sprite 真幀資產轉換：玩家 body/head + 全怪物 atlas PNG
+ sprite_manifest.json（形狀對齊神劍 convert_sj_sprites.py）。

只讀 client 檔案、不執行 exe。格式實測（2026-12-26）：
- Char/*.txb：見 convert_mori_assets.py（fmt1 調色盤 / fmt3 RGBA，
  上下翻轉後左上原點）。透明靠純黑 (0,0,0) color-key 去背
  （內部純黑像素亦變透明，疑同原 runtime）。
- Data/*.cdN（cd1 body / cd2 head / cd3 weapon / cd4 helmet /
  cd5 npc / cd6 effect / cd7 emotion / cd8 tail / cd9 monster）：
  與神劍同形狀同列數（AO 列數不同）：
    char[32] 貼圖名（.tga，Big5，少數 GBK）+ u32le frame_count
    + 動畫表：固定列數（cd1/2/3/8=208、cd4=120、cd5/9=832、
      cd6=8、cd7=128）× 20 格 i32le frame index（-1=空；
      487 檔全驗證非空恰為 0..count-1 依序）
    + frame 紀錄 count 筆 × 140B（35 float）：
      [8:12] src rect x1,y1,x2,y2（.5 小數，左上原點，x2<x1 鏡像）
      [12:20] dst quad 角點（最小角為繪製偏移 dx,dy，原點約腳下）
      其餘欄位未明。部分檔案紀錄後有額外填充，忽略。
- atlas 是 packed rect 非等格 sheet，逐幀寬高不同，必須用
  manifest frames/animations 切分。
- 動畫列語意【目測合成驗證、方向順序推斷，同神劍】：
  * 玩家 body：列 0-7 = 8 方向站立（各 1 幀，順序疑 下/左下/
    左/左上/上/右上/右/右下）、列 8-15 = 8 方向走路（各 6 幀）。
  * 玩家 head：列 0-7 / 8-15 同方向，每列 1-2 幀為圖層（非
    動畫幀）；head dst 原點與 body 差約 45px，合成需 dy-45。
  * 怪物：stand 列 = layer*4+dir（列 0-31）、walk 列 =
    32+layer*4+dir（列 32-63），layer 0..7（動物多只有 layer0，
    人形/惡魔多層，層序即繪製順序）；方向疑等距四斜向
    dir0=右下、1=右上、2=左上、3=左下。每列幀數 = idle/走路
    循環幀數。列 64+ 為其他動作（攻擊/受擊/死亡等，未接線）。
- def_id 對映【exe 靜態表實測 + index=def_id 推斷】：
  Client.exe 內有 300 筆怪物 sprite 名表（72B/筆，file offset
  0xfe610 起，字串在筆首）：M_A01_1..M_A17_4（68）、
  M_B01_1..M_B20_4（80）、M_C01_1..M_C26_4（104）、
  M_D01_1..M_D12_4（48），即族基底 A=0/B=68/C=148/D=252、
  def = 基底 + (組-1)*4 + (變體-1)。表序本身為實測字串序；
  「表 index = server def_id」未反組譯引用處驗證【推斷】，
  佐證：MonsterCache 118 個 def 中 58 個恰有同名檔、31 個
  同組有檔（共用）、29 個屬全組無檔（A16/A17/B06/B19/B20/
  C01/C09/C24，疑 patch 缺檔）；D 族植物/木箱/資源怪/屍體怪
  def252-278 恰為每圖共現的資源組。缺檔 def 以同組已轉
  sprite 共用（confidence=low），全組無檔者未對映、
  www fallback 色點。

選圖：body/head 男女 4 張 + 怪物全量 129 張（有 .cd9 且有
同名 .txb 者；M_C22_4.cd9 無 txb，但與 M_C21_4.cd9
byte-identical，共用其 sprite），www 依 def_id 懶載入 PNG。
產出：www/assets/sprites/*.png（黑底去背、裁到 frame rect
聯集）+ www/assets/sprite_manifest.json。
用法：python3 convert_mori_sprites.py [--client 目錄] [--out 目錄]
"""
import argparse
import collections
import json
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from convert_mori_assets import decode_txb, save_png  # noqa: E402

# 末日聖戰動畫表列數（實測，同神劍；與 AO 不同）
ANIM_ROWS = {".cd1": 208, ".cd2": 208, ".cd3": 208, ".cd4": 120,
             ".cd5": 832, ".cd6": 8, ".cd7": 128, ".cd8": 208,
             ".cd9": 832}
# exe 怪物名表族群組數（實測字串序，見檔頭）
FAMILY_GROUPS = {"A": 17, "B": 20, "C": 26, "D": 12}
FAMILY_BASE = {}
_base = 0
for _fam, _groups in FAMILY_GROUPS.items():
    FAMILY_BASE[_fam] = _base
    _base += _groups * 4
TABLE_SIZE = _base  # 300


def stem_of_def(def_id):
    """def_id -> 檔名 stem（exe 表序推斷）；超出表範圍回 None。"""
    for fam, base in FAMILY_BASE.items():
        if base <= def_id < base + FAMILY_GROUPS[fam] * 4:
            group = (def_id - base) // 4 + 1
            variant = (def_id - base) % 4 + 1
            return f"M_{fam}{group:02d}_{variant}"
    return None


def def_of_stem(stem):
    m = re.match(r"M_([ABCD])(\d\d)_(\d)$", stem)
    if not m or int(m.group(2)) > FAMILY_GROUPS[m.group(1)]:
        return None
    return (FAMILY_BASE[m.group(1)] + (int(m.group(2)) - 1) * 4
            + int(m.group(3)) - 1)


def group_base_of_def(def_id):
    """同組 def 區間起點，如 254 -> 252。"""
    stem = stem_of_def(def_id)
    if stem is None:
        return None
    return def_id - (def_id - FAMILY_BASE[stem[2]]) % 4


def read_exe_table(client):
    """讀 Client.exe 怪物名表字串序驗證族群組數；回傳 (表, 來源說明)。
    只讀 bytes 找字串、不執行 exe。找不到/不符時回生成表【推斷】。"""
    expected = [stem_of_def(d) for d in range(TABLE_SIZE)]
    exe = os.path.join(client, "Client.exe")
    if os.path.exists(exe):
        with open(exe, "rb") as f:
            data = f.read()
        found = [m.group().decode("ascii") for m in
                 re.finditer(rb"M_[A-Z]\d\d_\d(?![0-9A-Za-z])", data)]
        if found == expected:
            return expected, "Client.exe 字串表實測（300 筆、72B/筆）"
        return expected, (f"Client.exe 字串序與預期不符"
                          f"（found {len(found)} 筆），用生成表【推斷】")
    return expected, "無 Client.exe，用生成表【推斷】"


def parse_cd(path):
    ext = os.path.splitext(path)[1].lower()
    anim_rows = ANIM_ROWS[ext]
    with open(path, "rb") as f:
        data = f.read()
    tex_raw = data[:32].split(b"\0")[0]
    tex_name = None
    for enc in ("big5", "gbk"):
        try:
            tex_name = tex_raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if tex_name is None:
        tex_name = repr(tex_raw)
    count = struct.unpack_from("<I", data, 32)[0]
    vals = struct.unpack_from("<%di" % (anim_rows * 20), data, 36)
    rows = [[v for v in vals[r * 20:(r + 1) * 20] if v != -1]
            for r in range(anim_rows)]
    refs = [v for row in rows for v in row]
    assert refs == list(range(count)), f"{path}: 動畫表引用非 0..count-1 依序"
    off = 36 + anim_rows * 80
    frames = [struct.unpack_from("<35f", data, off + i * 140)
              for i in range(count)]
    return {"texture_name": tex_name, "count": count, "rows": rows,
            "frames": frames, "anim_rows": anim_rows,
            "extra_bytes_after_records": len(data) - (off + count * 140)}


def frame_box(rec):
    """src rect -> 像素 box (x, y, w, h, flip_x)；座標 .5 小數，取內側像素。"""
    x1, y1, x2, y2 = rec[8:12]
    return (int(min(x1, x2) + 0.5), int(min(y1, y2) + 0.5),
            int(abs(x2 - x1)), int(abs(y2 - y1)), 1 if x2 < x1 else 0)


def clean_label(tex_name):
    """貼圖名 -> 顯示名（去 .tga 與總表/編輯用等後綴，僅供標註）。"""
    s = re.sub(r"\.tga$", "", tex_name, flags=re.I)
    s = re.sub(r"(-TGA|總表|總合|總和|編輯用|完成|拷貝|排列|修正|"
               r"不用編|\(.*?\)|a|b)+$", "", s)
    return s or tex_name


def convert_sprite(client, out_dir, key, txb, cd, kind, tier):
    """轉一張 sprite：PNG（去背+裁聯集）+ manifest 條目。"""
    img, info = decode_txb(os.path.join(client, "Char", txb))
    parsed = parse_cd(os.path.join(client, "Data", cd))
    boxes = [frame_box(r) for r in parsed["frames"]]
    ux = max(min(b[0] for b in boxes), 0)
    uy = max(min(b[1] for b in boxes), 0)
    ux2 = min(max(b[0] + b[2] for b in boxes), img.width)
    uy2 = min(max(b[1] + b[3] for b in boxes), img.height)
    crop = img.crop((ux, uy, ux2, uy2)).convert("RGBA")
    # 去背：純黑 color-key（fmt1 背景黑；alpha 已 0 者一併透明）
    px = crop.load()
    black_px = 0
    for yy in range(crop.height):
        for xx in range(crop.width):
            r, g, b, a = px[xx, yy]
            if (r, g, b) == (0, 0, 0) and a != 0:
                px[xx, yy] = (0, 0, 0, 0)
                black_px += 1
    out_name = key + ".png"
    method = save_png(crop, os.path.join(out_dir, out_name))
    frames, dst_mismatch, clamped = [], 0, 0
    for rec, (x, y, fw, fh, flip) in zip(parsed["frames"], boxes):
        # dst 角點順序可左右對調：有效鏡像 = src x2<x1 XOR dst 首角在左
        dst_flip = 1 if rec[12] < rec[14] else 0
        eff_flip = flip ^ dst_flip
        dx = int(min(rec[12], rec[14], rec[16], rec[18]))
        dy = int(min(rec[13], rec[15], rec[17], rec[19]))
        if abs(abs(rec[12] - rec[14]) - fw) > 1.01 or \
           abs(abs(rec[17] - rec[13]) - fh) > 1.01:
            dst_mismatch += 1
        # 少數 frame rect 超出 atlas 1-2px（.5 座標取整）：clamp 到
        # 裁切後 PNG 內並同步修正 dx/dy（flip 時左側裁切影響右側）
        cx, cy = x - ux, y - uy
        nx, ny = max(cx, 0), max(cy, 0)
        nw = min(cx + fw, crop.width) - nx
        nh = min(cy + fh, crop.height) - ny
        if (nx, ny, nw, nh) != (cx, cy, fw, fh):
            clamped += 1
            dx = dx + fw - (nx - cx) - nw if eff_flip else dx + (nx - cx)
            dy = dy + (ny - cy)
            cx, cy, fw, fh = nx, ny, max(nw, 0), max(nh, 0)
        frames.append([cx, cy, fw, fh, eff_flip, dx, dy])
    animations = [{"row": r, "frames": row}
                  for r, row in enumerate(parsed["rows"]) if row]
    if kind == "monster":
        render = {"dirs": 4, "layers": "0..7（列存在才畫）",
                  "stand_row": "layer*4+dir（列 0-31）",
                  "walk_row": "32+layer*4+dir（列 32-63）",
                  "dir_order": "疑 右下/右上/左上/左下（等距四斜向）"}
    elif kind == "player_head":
        render = {"dirs": 8, "layers": "每列 1-2 幀為圖層全畫",
                  "stand_row": "dir（列 0-7）", "walk_row": "8+dir（列 8-15）",
                  "head_offset_y": -45,
                  "dir_order": "疑 下/左下/左/左上/上/右上/右/右下"}
    else:
        render = {"dirs": 8, "layers": 1,
                  "stand_row": "dir（列 0-7，各 1 幀）",
                  "walk_row": "8+dir（列 8-15，各 6 幀）",
                  "dir_order": "疑 下/左下/左/左上/上/右上/右/右下"}
    return {
        "file": "sprites/" + out_name,
        "kind": kind,
        "tier": tier,
        "source_txb": "Char/" + txb,
        "source_cd": "Data/" + cd,
        "cd_texture_name": parsed["texture_name"],
        "label": clean_label(parsed["texture_name"]),
        "atlas_size": [img.width, img.height],
        "source_fmt": info["fmt"],
        "crop_offset": [ux, uy],
        "image_size": [crop.width, crop.height],
        "bytes": os.path.getsize(os.path.join(out_dir, out_name)),
        "png_method": method,
        "transparency": "black-color-key",
        "black_key_pixels": black_px,
        "frame_count": parsed["count"],
        "frame_format": "[x,y,w,h,flip_x,dx,dy]，x/y 為裁切後 PNG 座標，"
                        "dx/dy 為相對實體原點的繪製偏移，flip_x=1 需水平鏡像",
        "frames": frames,
        "animations": animations,
        "animation_note": "row 為 .cd 動畫表列號，frames 為播放/圖層順序；"
                          "列語意見 render 與 manifest format_findings",
        "render": render,
        "dst_size_mismatch_frames": dst_mismatch,
        "clamped_frames": clamped,
        "def_ids": [],
    }


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description="末日聖戰 sprite 真幀轉換（www 資產）")
    ap.add_argument("--client", default=os.path.normpath(os.path.join(
        here, "..", "..", "client_extracted", "末日聖戰")),
        help="末日聖戰 client 目錄")
    ap.add_argument("--out", default=os.path.normpath(os.path.join(
        here, "..", "www", "assets")), help="assets 輸出目錄")
    args = ap.parse_args()
    client, assets = args.client, args.out
    out_dir = os.path.join(assets, "sprites")
    os.makedirs(out_dir, exist_ok=True)
    data_dir = os.path.join(client, "Data")
    char_dir = os.path.join(client, "Char")

    table, table_source = read_exe_table(client)

    # 出生數（選圖 tier/對映標註用，讀不到就留空）
    spawn_counts = collections.Counter()
    content_path = os.path.normpath(os.path.join(
        here, "..", "data", "content.json"))
    if os.path.exists(content_path):
        with open(content_path, encoding="utf-8") as f:
            content = json.load(f)
        for m in content.get("monsters", []):
            spawn_counts[m["def_id"]] += 1

    # client 怪物檔盤點：stem -> (txb, cd)；無 txb 者若 cd 與
    # 已轉 stem byte-identical 則共用其 sprite（實測 M_C22_4）
    monster_files, cd_only = {}, []
    for name in os.listdir(data_dir):
        if name.lower().endswith(".cd9"):
            stem = name.rsplit(".", 1)[0]
            txb = stem + ".txb"
            if os.path.exists(os.path.join(char_dir, txb)):
                monster_files[stem] = (txb, name)
            else:
                cd_only.append(stem)
    identical_cd = {}  # 無 txb stem -> byte-identical 已轉 stem
    if cd_only:
        import hashlib
        hashes = {}
        for stem, (_txb, cd) in monster_files.items():
            with open(os.path.join(data_dir, cd), "rb") as f:
                hashes.setdefault(hashlib.md5(f.read()).hexdigest(), stem)
        for stem in cd_only:
            with open(os.path.join(data_dir, stem + ".cd9"), "rb") as f:
                twin = hashes.get(hashlib.md5(f.read()).hexdigest())
            if twin:
                identical_cd[stem] = twin

    sprites = {}
    players = [("body_male1", "BodyMale1.txb", "BodyMale1.cd1", "player_body"),
               ("body_female1", "BodyFemale1.txb", "BodyFemale1.cd1",
                "player_body"),
               ("head_male1", "HeadMale1.txb", "HeadMale1.cd2", "player_head"),
               ("head_female1", "HeadFemale1.txb", "HeadFemale1.cd2",
                "player_head")]
    for key, txb, cd, kind in players:
        sprites[key] = convert_sprite(client, out_dir, key, txb, cd, kind, 1)
        print(f"{key}: {sprites[key]['image_size']} "
              f"{sprites[key]['bytes']}B frames={sprites[key]['frame_count']}")

    # 怪物全量轉出（www 懶載入）；tier1=cache 有出生、tier2=其餘
    stem_key = {}
    for stem in sorted(monster_files, key=lambda s: def_of_stem(s)):
        txb, cd = monster_files[stem]
        key = stem.lower()
        stem_key[stem] = key
        tier = 1 if spawn_counts.get(def_of_stem(stem), 0) else 2
        sprites[key] = convert_sprite(client, out_dir, key, txb, cd,
                                      "monster", tier)
    print(f"怪物 sprite 全量 {len(stem_key)} 張")

    # def_id 對映：exe 表全 300 def；同名檔 high、同組共用 low、
    # 全組無檔未對映（www fallback 色點）
    def_map, unmapped = {}, []
    for d in range(TABLE_SIZE):
        stem = table[d]
        entry = None
        if stem in stem_key:
            entry = {"sprite": stem_key[stem], "confidence": "high",
                     "name": sprites[stem_key[stem]]["label"],
                     "spawn_count": spawn_counts.get(d, 0),
                     "basis": "exe 名表 index=def_id【推斷】+同名檔實存"}
        elif stem in identical_cd:
            twin = identical_cd[stem]
            entry = {"sprite": stem_key[twin], "confidence": "high",
                     "name": sprites[stem_key[twin]]["label"],
                     "spawn_count": spawn_counts.get(d, 0),
                     "basis": f"exe 名表 index=def_id【推斷】+cd 與 {twin} "
                              f"byte-identical 共用 sprite（本檔無 txb）"}
        else:
            fam_base = group_base_of_def(d)
            cands = [table[fam_base + i] for i in range(4)
                     if table[fam_base + i] in stem_key]
            if cands:
                sib = min(cands, key=lambda s: abs(def_of_stem(s) - d))
                entry = {"sprite": stem_key[sib], "confidence": "low",
                         "name": sprites[stem_key[sib]]["label"],
                         "spawn_count": spawn_counts.get(d, 0),
                         "basis": f"同組共用 {sib}（本 def 無檔）【推斷】"}
        if entry:
            def_map[str(d)] = entry
            sprites[entry["sprite"]]["def_ids"].append(
                {"def_id": d, "name": entry["name"],
                 "spawn_count": entry["spawn_count"],
                 "confidence": entry["confidence"],
                 "basis": entry["basis"]})
        else:
            unmapped.append({"def_id": d, "stem": stem,
                             "spawn_count": spawn_counts.get(d, 0)})
    for s in sprites.values():
        s["def_ids"].sort(key=lambda e: e["def_id"])

    cache_defs = sorted(spawn_counts)
    cache_exact = [d for d in cache_defs
                   if def_map.get(str(d), {}).get("confidence") == "high"]
    cache_shared = [d for d in cache_defs
                    if def_map.get(str(d), {}).get("confidence") == "low"]
    cache_unmapped = [d for d in cache_defs if str(d) not in def_map]
    mapped_spawns = sum(spawn_counts[d] for d in cache_exact + cache_shared)
    total_spawns = sum(spawn_counts.values())
    manifest = {
        "note": "末日聖戰 www sprite 真幀資產；由 tools/"
                "convert_mori_sprites.py 產出，只讀 client 檔、未執行 exe。"
                "def_id 對映為 exe 名表序 + index=def_id 推斷，逐筆標 "
                "confidence，未經原 client/server 驗證。",
        "format_findings": {
            "atlas": "packed rect 而非等格 sheet；逐幀寬高不同，須用 frames 切分",
            "cd_structure": "char[32] 貼圖名(Big5/少數GBK) + u32 frame_count"
                            " + 動畫表（cd1/2/3/8=208 列、cd4=120、cd5/9=832、"
                            "cd6=8、cd7=128，同神劍）×20 格 i32 frame index"
                            "（-1 空，487 檔全驗證引用恰 0..count-1 依序）"
                            " + frame 紀錄 ×140B（35 float）",
            "frame_record": "float[8:12]=src rect（.5 小數、左上原點、x2<x1 "
                            "鏡像）；float[12:20]=dst quad，最小角為繪製偏移 "
                            "dx,dy，原點約在腳下；其餘欄位未明",
            "transparency": "純黑 (0,0,0) color-key 去背；sprite 內部"
                            "純黑像素亦變透明（原 runtime 疑同）",
            "animation_rows": "玩家 body 列0-7 八方向站立/8-15 八方向走路；"
                              "head 同列每列 1-2 圖層、合成 dy-45；怪物 "
                              "stand=layer*4+dir（列0-31）、"
                              "walk=32+layer*4+dir（列32-63），layer 0..7；"
                              "方向順序為目測推斷（玩家 下/左下/左/左上/上/"
                              "右上/右/右下，怪物 右下/右上/左上/左下）；"
                              "怪物列64+ 其他動作未接線",
            "def_id_table": f"{table_source}：A01-A17/B01-B20/C01-C26/"
                            f"D01-D12 各 _1.._4 共 300 筆，族基底 "
                            f"A0/B68/C148/D252，def=基底+(組-1)*4+(變體-1)"
                            f"【index=def_id 推斷】；cache {len(cache_defs)} "
                            f"def 中同名檔 {len(cache_exact)}、同組共用 "
                            f"{len(cache_shared)}、全組無檔 "
                            f"{len(cache_unmapped)}（A16/A17/B06/B19/B20/"
                            f"C01/C09/C24 疑 patch 缺檔）",
            "selection": f"怪物全量轉出 {len(stem_key)} 張（有 cd9+txb 者）"
                         f"+ 玩家 body/head 男女 4 張；def 對映 "
                         f"{len(def_map)}/300，出生覆蓋 "
                         f"{mapped_spawns}/{total_spawns}",
        },
        "sprites": sprites,
        "def_id_map": def_map,
        "unmapped_defs": unmapped,
        "inventory": {
            "char_txb_total": len([f for f in os.listdir(char_dir)
                                   if f.lower().endswith(".txb")]),
            "monster_cd9_total": len([f for f in os.listdir(data_dir)
                                      if f.lower().endswith(".cd9")]),
            "monster_with_txb": len(monster_files),
            "monster_cd_identical_twin": identical_cd,
            "npc_cd5_total": len([f for f in os.listdir(data_dir)
                                  if f.lower().endswith(".cd5")]),
            "exe_table_source": table_source,
            "exe_table_size": TABLE_SIZE,
            "cache_defs": len(cache_defs),
            "cache_exact": len(cache_exact),
            "cache_shared": len(cache_shared),
            "cache_unmapped": cache_unmapped,
            "converted_monster_sprites": len(stem_key),
            "mapped_defs": len(def_map),
            "spawn_coverage": [mapped_spawns, total_spawns],
        },
        "total_sprite_bytes": sum(s["bytes"] for s in sprites.values()),
        "total_frames": sum(s["frame_count"] for s in sprites.values()),
    }
    manifest_path = os.path.join(assets, "sprite_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, separators=(",", ":"))
    print(f"manifest: {manifest_path} ({os.path.getsize(manifest_path)}B)")
    print(f"sprites: {len(sprites)} 張（怪物 {len(stem_key)}），"
          f"幀總數 {manifest['total_frames']}，"
          f"PNG 總 {manifest['total_sprite_bytes']}B")
    print(f"def 對映 {len(def_map)}/300（high "
          f"{sum(1 for e in def_map.values() if e['confidence'] == 'high')} / "
          f"low {sum(1 for e in def_map.values() if e['confidence'] == 'low')}），"
          f"未對映 {len(unmapped)}；cache def {len(cache_defs)}："
          f"同名 {len(cache_exact)}/共用 {len(cache_shared)}/"
          f"無檔 {len(cache_unmapped)}，出生覆蓋 "
          f"{mapped_spawns}/{total_spawns}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
