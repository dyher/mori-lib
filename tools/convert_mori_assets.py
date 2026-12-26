#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
末日聖戰（FWWonline）client 資源轉換工具：供 www client 使用的分級資產產出。

只讀取 client 檔案、不執行任何 exe、不改 client。格式與 AO/神劍同源
（參考 shenjian/tools/convert_sj_assets.py），盤點實測（../末日聖戰盤點.md）：
- .txb 2,594 張全量可解：header 32B，magic "TXB "，u16le width@4、
  height@6、fmt byte@8。
  - fmt3：zlib@32 解出 RGBA（w*h*4）+ 26B 尾 "TRUEVISION-XFILE."
    （地圖 Shadow 圖無尾），上下翻轉。RGB24 變體（w*h*3）以 variant 支援。
  - fmt1：調色盤 256x4B@32（ARGB 順序）+ zlib@1056 解出 w*h 索引
    （+26B 尾），上下翻轉。
- .blk 33 張：u32le 寬高 + 每格 1 byte（值域實測 0..4，語意未確認；
  Map00 僅 0/1、Map32 值 {0,1,3,4}）。JSON 形狀同神劍 map*.json
  （width/height/encoding/cells/value_counts/encoding_sizes/note，
  RLE 與 base64 取較小者）。
- .Me2 33 張：整檔 zlib，解出 "MEL2"（同 AO .Mel）：u32le@4 = 貼圖名
  數量，offset 40 起 len 前綴字串；幾何/物件區段未解析，誠實標記。
- 地圖 MapNN.txb 是小地圖（256x256 畫布），不是全圖地面貼圖；地面
  貼圖在 Map/Textures/*.txb，由 .Me2 幾何引用，本批不轉。
- 其他格式（Data/*.cd1..cd9/.cat/.ctn/.dat、Bgm mp3、Sound wav 等）
  只盤點數量/大小/magic，不解析。

分級資產選擇：
- loginbg.png <- Texture/LoginBG1_800.txb（1024x1024 畫布，alpha 裁後
  為登入背景）。同目錄另有 LoginBG2/3_800 與 *_1024 版（疑似不同
  種族/勢力背景，未驗證）、Declaration_* 使用條款頁、desktop* 桌布，
  故只取 LoginBG1_800。
- 地圖挑 4 張：map1 出生圖【推斷 spawn，另含 shadow】+ map0/map2/map3
  （地圖名未萃取，僅 Map00..32 檔名，見 data/seed.json）。
  每張 png（alpha 裁後小地圖）+ json（blk）。
- body_male1.png / body_female1.png <- Char/BodyMale1.txb（512x1024）/
  BodyFemale1.txb（1024x1024）動作 sprite sheet，fmt1，黑底。

用法：
  python3 tools/convert_mori_assets.py [--client <末日聖戰 client 目錄>]
                                       [--out <assets 目錄>]
預設路徑以本檔位置推算（mori-lib/tools/ -> ../../client_extracted/末日聖戰
與 ../www/assets）。可重跑：覆寫同名產物，不刪其他檔案（mori_data.json
由種子產生流程維護，本工具不覆寫）。
產出：分級 PNG/JSON 資產 + manifest.json（全量統計 + Me2/其他格式盤點）。
"""
import argparse
import base64
import collections
import io
import json
import os
import struct
import sys
import zlib

from PIL import Image

TXB_TAIL = b"TRUEVISION-XFILE."  # 解壓尾巴 26B 內的標記字串
# PNG 超過此大小改用 256 色量化，控制 www 資產總量 ~3MB 內但保持可看
# （門檻 500KB 主要影響 loginbg，控制 www 資產總量）
PNG_QUANTIZE_THRESHOLD = 500_000

# 分級地圖：(map id, 名稱)；地圖名未萃取，名稱為檔名/推斷標記
GRADED_MAPS = [
    (1, "出生圖 Map01【推斷】"),   # spawn【推斷】
    (0, "Map00"),
    (2, "Map02"),
    (3, "Map03"),
]


# ---------------------------------------------------------------- TXB 解碼
def parse_txb_header(data):
    """解析 TXB header，回傳 (width, height, fmt)。"""
    if len(data) < 32:
        raise ValueError(f"檔案太短（{len(data)}B < 32B header）")
    if data[:4] != b"TXB ":
        raise ValueError(f"magic 不是 'TXB '：{data[:4]!r}")
    width, height = struct.unpack_from("<HH", data, 4)
    fmt = data[8]
    if width == 0 or height == 0:
        raise ValueError(f"寬高異常：{width}x{height}")
    return width, height, fmt


def decompress_txb_payload(data, width, height, fmt):
    """解壓 TXB 像素資料並驗證長度/尾巴。
    回傳 (像素 bytes, 是否有 TRUEVISION 尾, variant)；
    variant 為 "rgba"/"rgb24"/"palette"。"""
    if fmt == 3:
        raw = zlib.decompress(data[32:])
        expect = width * height * 4
        variant = "rgba"
        # RGB24 變體：像素剛好 w*h*3（可帶 26B 尾），同系工具保留支援
        rgb_expect = width * height * 3
        if len(raw) in (rgb_expect, rgb_expect + 26) and len(raw) < expect:
            expect, variant = rgb_expect, "rgb24"
    elif fmt == 1:
        if len(data) < 1056:
            raise ValueError("fmt1 檔案短於調色盤結束位置 1056")
        raw = zlib.decompress(data[1056:])
        expect = width * height
        variant = "palette"
    else:
        raise ValueError(f"未知 fmt={fmt}")
    if len(raw) < expect:
        raise ValueError(f"解壓長度不足：{len(raw)} < {expect}")
    tail = raw[expect:]
    if len(tail) == 0:
        return raw, False, variant
    if TXB_TAIL not in tail:
        raise ValueError(f"解壓尾巴異常（尾長 {len(tail)}B，無 TRUEVISION 標記）")
    return raw[:expect], True, variant


def decode_txb(path):
    """把 .txb 解成 RGBA PIL Image（已上下翻轉），回傳 (image, info)。"""
    with open(path, "rb") as f:
        data = f.read()
    width, height, fmt = parse_txb_header(data)
    pixels, has_tail, variant = decompress_txb_payload(data, width, height, fmt)
    if fmt == 3 and variant == "rgb24":
        img = Image.frombytes("RGB", (width, height), pixels).convert("RGBA")
    elif fmt == 3:
        img = Image.frombytes("RGBA", (width, height), pixels)
    else:
        # 調色盤 @32：每項 4B，順序 A,R,G,B
        palette = data[32:32 + 256 * 4]
        rgb_lut = []
        alpha_lut = []
        for i in range(256):
            a, r, g, b = palette[i * 4:i * 4 + 4]
            rgb_lut.extend((r, g, b))
            alpha_lut.append(a)
        idx = Image.frombytes("P", (width, height), pixels)
        idx.putpalette(rgb_lut)
        img = idx.convert("RGBA")
        # convert 會把 alpha 設 255，改用調色盤 alpha 逐索引套用
        img.putalpha(idx.convert("L").point(alpha_lut))
    img = img.transpose(Image.FLIP_TOP_BOTTOM)
    return img, {"width": width, "height": height, "fmt": fmt,
                 "variant": variant, "truevision_tail": has_tail}


def check_txb(path):
    """只驗證可解（header+zlib+長度+尾巴），不建圖，供全量統計。"""
    with open(path, "rb") as f:
        data = f.read()
    width, height, fmt = parse_txb_header(data)
    _pixels, has_tail, variant = decompress_txb_payload(data, width, height, fmt)
    palette_alpha_all255 = None
    if fmt == 1:
        palette_alpha_all255 = all(data[32 + i * 4] == 255 for i in range(256))
    return width, height, fmt, has_tail, palette_alpha_all255, variant


# ---------------------------------------------------------------- blk 轉 JSON
def blk_to_json_obj(path):
    """讀 .blk，回傳 JSON 物件（形狀同 AO map*.json）。
    格值編碼在 RLE 與 base64 間選序列化較小者。"""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 8:
        raise ValueError("blk 太短")
    width, height = struct.unpack_from("<II", data, 0)
    cells = data[8:]
    if len(cells) != width * height:
        raise ValueError(f"blk 長度不符：{len(data)} != 8+{width}*{height}")
    # RLE：row-major 攤平的 [值, 連續長度] 對
    rle = []
    for v in cells:
        if rle and rle[-2] == v:
            rle[-1] += 1
        else:
            rle.extend((v, 1))
    b64 = base64.b64encode(cells).decode("ascii")
    rle_size = len(json.dumps(rle, separators=(",", ":")))
    if rle_size <= len(b64):
        encoding, payload = "rle", rle
    else:
        encoding, payload = "base64", b64
    return {
        "width": width,
        "height": height,
        "encoding": encoding,  # rle: [值,長度,...] row-major；base64: 每格 1 byte row-major
        "cells": payload,
        "value_counts": {str(k): v for k, v in sorted(collections.Counter(cells).items())},
        "encoding_sizes": {"rle_json_bytes": rle_size, "base64_bytes": len(b64)},
        "note": "格值語意未確認（實測 0..4，各圖主值不同）；座標原點/方向未驗證，row-major 原序輸出",
    }


# ---------------------------------------------------------------- Me2 盤點
def inventory_me2(path, texture_stems=None):
    """盤點 .Me2：整檔 zlib 解出 MEL2，解析貼圖名清單；其餘區段未解析。"""
    with open(path, "rb") as f:
        data = f.read()
    info = {"file": os.path.basename(path), "size": len(data)}
    try:
        raw = zlib.decompress(data)
    except Exception as e:
        info["zlib_ok"] = False
        info["error"] = f"zlib 解壓失敗：{e}"
        return info
    info["zlib_ok"] = True
    info["decompressed_size"] = len(raw)
    if raw[:4] != b"MEL2":
        info["magic_ok"] = False
        info["error"] = f"解壓後 magic 不是 MEL2：{raw[:4]!r}"
        return info
    info["magic_ok"] = True
    name_count, count_b, count_c = struct.unpack_from("<III", raw, 4)
    info["header_u32"] = {"texture_name_count": name_count,
                          "count_b_unparsed": count_b,
                          "count_c_unparsed": count_c}
    # offset 16..40 六個 float：語意推測未驗證（同 AO）
    info["header_floats_16_40_unverified"] = [
        round(v, 4) for v in struct.unpack_from("<6f", raw, 16)]
    # offset 40 起：u32 len（含結尾 NUL）+ ASCII 檔名
    names, off = [], 40
    while len(names) < name_count and off + 4 <= len(raw):
        n = struct.unpack_from("<I", raw, off)[0]
        if n == 0 or n > 64 or off + 4 + n > len(raw):
            break
        s = raw[off + 4:off + 4 + n]
        if not s.endswith(b"\0") or not all(32 <= c < 127 for c in s[:-1]):
            break
        names.append(s[:-1].decode("ascii"))
        off += 4 + n
    info["texture_names_parsed"] = len(names)
    info["texture_names_complete"] = len(names) == name_count
    info["names_end_offset"] = off
    info["unparsed_bytes_after_names"] = len(raw) - off
    if texture_stems is not None:
        # 對照 Map/Textures/*.txb 是否有同名貼圖（.tga -> .txb）
        missing = [n for n in names
                   if os.path.splitext(n)[0].lower() not in texture_stems]
        info["textures_found_in_map_textures"] = len(names) - len(missing)
        info["textures_missing_count"] = len(missing)
        info["textures_missing_sample"] = missing[:10]
    info["note"] = "貼圖名清單之後的幾何/物件區段未解析"
    return info


# ---------------------------------------------------------------- PNG 輸出
def save_png(img, path):
    """存 PNG：先試無損 optimize，超過門檻改 256 色量化。回傳方法字串。"""
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    method = "lossless-optimize"
    if buf.tell() > PNG_QUANTIZE_THRESHOLD:
        q = img.quantize(colors=256, method=Image.Quantize.FASTOCTREE)
        qbuf = io.BytesIO()
        q.save(qbuf, "PNG", optimize=True)
        if qbuf.tell() < buf.tell():
            buf, method = qbuf, "quantize-256"
    with open(path, "wb") as f:
        f.write(buf.getvalue())
    return method


def crop_alpha(img):
    """裁到 alpha 非零內容範圍，回傳 (裁後圖, crop_box 或 None)。"""
    bbox = img.getchannel("A").getbbox()
    if bbox is None or bbox == (0, 0, img.width, img.height):
        return img, None
    return img.crop(bbox), list(bbox)


# ---------------------------------------------------------------- 全量統計
def collect_files(client_dir, ext):
    out = []
    for root, _dirs, files in os.walk(client_dir):
        for name in files:
            if name.lower().endswith(ext):
                out.append(os.path.join(root, name))
    return sorted(out)


def run_stats(client_dir):
    """全量試解統計（只統計、不全轉存）+ 其他格式盤點。"""
    stats = {}

    txbs = collect_files(client_dir, ".txb")
    by_fmt = collections.Counter()
    ok_by_fmt = collections.Counter()
    by_dir = collections.Counter()
    ok_by_dir = collections.Counter()
    tail_counts = collections.Counter()
    variant_counts = collections.Counter()
    palette_alpha_counts = collections.Counter()
    failures = []
    for p in txbs:
        rel = os.path.relpath(p, client_dir)
        top = rel.split(os.sep)[0] if os.sep in rel else "."
        by_dir[top] += 1
        try:
            with open(p, "rb") as f:
                _w, _h, fmt = parse_txb_header(f.read(32))
            by_fmt[fmt] += 1
        except Exception:
            pass  # header 壞掉者由下方 check_txb 記錄 failure
        try:
            _w, _h, fmt, has_tail, pal_a255, variant = check_txb(p)
            ok_by_fmt[fmt] += 1
            variant_counts[variant] += 1
            ok_by_dir[top] += 1
            tail_counts["with_truevision_tail" if has_tail else "no_tail"] += 1
            if pal_a255 is not None:
                palette_alpha_counts[
                    "palette_alpha_all255" if pal_a255
                    else "palette_alpha_varies"] += 1
        except Exception as e:  # 統計用：記錄失敗原因，不中斷
            failures.append({"file": rel, "error": str(e)})
    stats["txb"] = {
        "total": len(txbs), "ok": sum(ok_by_fmt.values()),
        "by_fmt_total": {str(k): v for k, v in sorted(by_fmt.items())},
        "by_fmt_ok": {str(k): v for k, v in sorted(ok_by_fmt.items())},
        "by_top_dir_total": dict(sorted(by_dir.items())),
        "by_top_dir_ok": dict(sorted(ok_by_dir.items())),
        "tail": dict(tail_counts),
        "variants_ok": dict(sorted(variant_counts.items())),
        "fmt1_palette_alpha": dict(palette_alpha_counts),
        "fmt1_palette_alpha_note": "全 255 者透明度疑似靠 color-key（黑/洋紅）"
                                   "於 runtime 處理，未驗證",
        "failures": failures,
    }

    blks = collect_files(client_dir, ".blk")
    blk_ok, blk_fail, blk_values = 0, [], collections.Counter()
    for p in blks:
        try:
            obj = blk_to_json_obj(p)
            blk_ok += 1
            for k, v in obj["value_counts"].items():
                blk_values[int(k)] += v
        except Exception as e:
            blk_fail.append({"file": os.path.relpath(p, client_dir),
                             "error": str(e)})
    stats["blk"] = {"total": len(blks), "ok": blk_ok,
                    "value_counts_all": {str(k): v for k, v in sorted(blk_values.items())},
                    "value_note": "格值 0..4 語意未確認；各圖主值不同"
                                  "（如 Map00 僅 0/1、Map32 值 {0,1,3,4}）",
                    "failures": blk_fail}

    # 其他格式盤點：副檔名 -> 數量/總大小/所在頂層目錄/檔頭 4B 樣本
    by_ext = {}
    for root, _dirs, files in os.walk(client_dir):
        for name in files:
            p = os.path.join(root, name)
            rel = os.path.relpath(p, client_dir)
            top = rel.split(os.sep)[0] if os.sep in rel else "."
            ext = os.path.splitext(name)[1].lower() or "(none)"
            e = by_ext.setdefault(ext, {"count": 0, "bytes": 0,
                                        "top_dirs": collections.Counter(),
                                        "head4": collections.Counter()})
            e["count"] += 1
            e["bytes"] += os.path.getsize(p)
            e["top_dirs"][top] += 1
            with open(p, "rb") as f:
                head = f.read(4)
            printable = "".join(chr(c) if 32 <= c < 127 else "."
                                for c in head)
            e["head4"][printable] += 1
    stats["other_formats"] = {
        ext: {"count": e["count"], "bytes": e["bytes"],
              "top_dirs": dict(sorted(e["top_dirs"].items())),
              "head4_top": [[h, c] for h, c in e["head4"].most_common(3)],
              "parsed": ext in (".txb", ".blk", ".me2")}
        for ext, e in sorted(by_ext.items())
    }
    stats["other_formats_note"] = (
        "parsed=false 者僅盤點未解析：Data/*.cd1..cd9 疑似角色/怪物/技能"
        "動作定義（檔頭多為 Big5 字元或名稱）、*.cat/*.ctn 為 zlib 包的"
        "資料表、Bgm/*.mp3 與 Sound/*.wav 為音樂音效、ScreenShot/*.bmp"
        " 為截圖、GuildTemp/*.tmp 未知；exe 不執行。")
    return stats


def map_inventory(client_dir, seed_maps):
    """地圖 0..32 存在性盤點（名稱來自 seed.json，缺檔如實標）。"""
    out = []
    max_id = max([m["id"] for m in seed_maps], default=32)
    names = {m["id"]: m["name"] for m in seed_maps}
    for i in range(max_id + 1):
        files = {}
        for label, fname in (("txb", f"Map{i:02d}.txb"),
                             ("shadow_txb", f"Map{i:02d}Shadow.txb"),
                             ("blk", f"Map{i:02d}.blk"),
                             ("me2", f"Map{i:02d}.Me2")):
            files[label] = os.path.exists(
                os.path.join(client_dir, "Map", fname))
        out.append({"id": i, "name": names.get(i), "files": files})
    return out


# ---------------------------------------------------------------- 分級資產
def build_assets(client_dir, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    assets = []

    def record(out_name, src_rel, img, method, extra=None):
        entry = {"file": out_name, "source": src_rel,
                 "width": img.width, "height": img.height,
                 "bytes": os.path.getsize(os.path.join(out_dir, out_name)),
                 "png_method": method}
        if extra:
            entry.update(extra)
        assets.append(entry)

    def convert_txb(out_name, src_rel, do_crop, extra=None):
        src = os.path.join(client_dir, src_rel)
        if not os.path.exists(src):
            assets.append({"file": out_name, "source": src_rel,
                           "error": "來源不存在，略過"})
            return
        img, info = decode_txb(src)
        e = {"source_fmt": info["fmt"],
             "source_size": [info["width"], info["height"]]}
        if do_crop:
            img, box = crop_alpha(img)
            e["alpha_crop_box"] = box  # None 表示 alpha 全滿、未裁
        # 洋紅 (255,0,255) 疑似 color-key，計數供 www 批決定是否去背
        rgb = img.convert("RGB")
        e["magenta_key_pixels"] = sum(
            1 for px in rgb.getdata() if px == (255, 0, 255))
        e["transparent_pixels"] = img.getchannel("A").histogram()[0]
        if extra:
            e.update(extra)
        method = save_png(img, os.path.join(out_dir, out_name))
        record(out_name, src_rel, img, method, e)

    # 登入背景（選擇理由見檔頭 docstring）
    convert_txb("loginbg.png", "Texture/LoginBG1_800.txb", True, {
        "note": "LoginBG1_800 登入背景（1024 畫布 alpha 裁）；"
                "LoginBG2/3 與 *_1024 疑似其他種族/勢力版未驗證、"
                "Declaration_* 為條款頁、desktop* 為桌布，故不取"})

    # 地圖小地圖 png（alpha 裁）+ blk json；map1 另含 shadow
    for map_id, map_name in GRADED_MAPS:
        convert_txb(f"map{map_id}.png", f"Map/Map{map_id:02d}.txb", True, {
            "map_id": map_id, "map_name": map_name,
            "note": "小地圖（alpha 裁後約 blk 尺寸一半，含彩色標記點），"
                    "非全圖地面貼圖"})
        if map_id == 1:
            convert_txb("map1_shadow.png", "Map/Map01Shadow.txb", False, {
                "map_id": 1, "map_name": map_name,
                "note": "Shadow 圖無 TRUEVISION 尾；alpha 全滿，"
                        "陰影語意/疊圖方式未驗證"})
        blk_rel = f"Map/Map{map_id:02d}.blk"
        blk_src = os.path.join(client_dir, blk_rel)
        if not os.path.exists(blk_src):
            assets.append({"file": f"map{map_id}.json", "source": blk_rel,
                           "error": "來源不存在，略過"})
            continue
        obj = blk_to_json_obj(blk_src)
        out_name = f"map{map_id}.json"
        with open(os.path.join(out_dir, out_name), "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        assets.append({"file": out_name, "source": blk_rel,
                       "map_id": map_id, "map_name": map_name,
                       "width": obj["width"], "height": obj["height"],
                       "bytes": os.path.getsize(os.path.join(out_dir, out_name)),
                       "encoding": obj["encoding"],
                       "encoding_sizes": obj["encoding_sizes"],
                       "value_counts": obj["value_counts"]})

    # 身體 sprite sheet
    convert_txb("body_male1.png", "Char/BodyMale1.txb", False,
                {"note": "動作 sprite sheet（男 512x1024/女 1024x1024），黑底，格切分未解析"
                         "（對應 Data/BodyMale1.cd1）"})
    convert_txb("body_female1.png", "Char/BodyFemale1.txb", False,
                {"note": "動作 sprite sheet（男 512x1024/女 1024x1024），黑底，格切分未解析"
                         "（對應 Data/BodyFemale1.cd1）"})
    return assets


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description="末日聖戰 client 資源轉換（www 分級資產）")
    ap.add_argument("--client", default=os.path.normpath(os.path.join(
        here, "..", "..", "client_extracted", "末日聖戰")),
        help="末日聖戰 client 目錄")
    ap.add_argument("--out", default=os.path.normpath(os.path.join(
        here, "..", "www", "assets")), help="assets 輸出目錄")
    args = ap.parse_args()

    if not os.path.isdir(args.client):
        print(f"找不到 client 目錄：{args.client}", file=sys.stderr)
        return 1

    print("全量統計中（txb/blk 試解 + 其他格式盤點）...")
    stats = run_stats(args.client)
    for kind in ("txb", "blk"):
        s = stats[kind]
        print(f"  {kind}: {s['ok']}/{s['total']} 可解")

    print("Me2 盤點中...")
    tex_dir = os.path.join(args.client, "Map", "Textures")
    stems = set()
    if os.path.isdir(tex_dir):
        stems = {os.path.splitext(n)[0].lower()
                 for n in os.listdir(tex_dir) if n.lower().endswith(".txb")}
    me2_files = collect_files(args.client, ".me2")
    me2_inventory = [inventory_me2(p, stems) for p in me2_files]
    me2_ok = sum(1 for m in me2_inventory
                 if m.get("magic_ok") and m.get("texture_names_complete"))
    print(f"  Me2: {me2_ok}/{len(me2_inventory)} zlib+MEL2 且貼圖名清單完整")

    # 地圖名稱（seed.json 存在才讀，缺了不擋轉換）
    seed_maps = []
    seed_path = os.path.normpath(os.path.join(
        here, "..", "data", "seed.json"))
    if os.path.exists(seed_path):
        with open(seed_path, encoding="utf-8") as f:
            seed_maps = json.load(f).get("maps", [])
    maps = map_inventory(args.client, seed_maps)
    missing_maps = [m["id"] for m in maps if not any(m["files"].values())]
    print(f"  地圖盤點: {len(maps)} 張，整組缺檔 id={missing_maps}")

    print("產出分級資產...")
    assets = build_assets(args.client, args.out)
    total_bytes = sum(a.get("bytes", 0) for a in assets)
    for a in assets:
        print(f"  {a['file']}: {a.get('bytes', 0)}B"
              + (f" ({a['error']})" if "error" in a else ""))

    manifest = {
        "note": "末日聖戰 www client 分級資產；由 tools/convert_mori_assets.py 產出，"
                "只讀 client 檔、未執行 exe。未解析項目已誠實標記。",
        "spawn": {"map": 1, "map_name": "出生圖 Map01【推斷】", "x": 100, "y": 100},
        "stats": stats,
        "me2": {
            "total": len(me2_inventory),
            "zlib_mel2_and_names_ok": me2_ok,
            "map_textures_txb_count": len(stems),
            "files": me2_inventory,
        },
        "maps": maps,
        "assets": assets,
        "assets_total_bytes": total_bytes,
    }
    manifest_path = os.path.join(args.out, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    print(f"manifest: {manifest_path}（{os.path.getsize(manifest_path)}B）")
    print(f"資產總量（不含 manifest）：{total_bytes}B = {total_bytes/1e6:.2f}MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
