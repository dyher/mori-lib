#!/usr/bin/env python3
"""末日聖戰內容資料生成：client 萃取 -> mori-lib/data/content.json（可重跑、deterministic）。

來源（唯讀，不改原件）：
  ../../client_extracted/末日聖戰/Data/NPCClientData.cat  zlib+Big5，id\\ttext# 段落
  ../../client_extracted/末日聖戰/Data/Item.ctn           zlib+Big5，id\\tname\\tname
  ../../client_extracted/末日聖戰/Data/Skill.ctn          zlib+Big5，256 筆（有名 126）
  ../../client_extracted/末日聖戰/Data/SkillDesc.cat      zlib+Big5（passive 判定）
  ../../client_extracted/末日聖戰/Data/Skill.dat          256 x 216B（slots=header byte3【推斷】）
  ../../client_extracted/末日聖戰/Data/MonsterCache.dat   76,800B = 64 筆 x 300 個 i32
      【推斷形狀】-1 為空槽；非空 26 筆落在筆 2..31 內，與 33 張地圖 index 對齊
      （圖 0/1/5/6/7/8/32 空，同神劍 MonsterCache 每圖怪物 id 清單形狀）。
  ../../client_extracted/末日聖戰/Data/M_*.cd9            怪物貼圖名（檔頭 Big5 字串）
  ../../client_extracted/末日聖戰/Map/MapXX.blk           33 張，8B 檔頭 w,h i32 + w*h byte

輸出 schema：
  {dialogues:[{id,text,cat,tags}], items:[{id,name,price,shop}],
   skills:[{id,name,slots,passive}],
   monsters:[{id,def_id,name,map,x,y,hp,exp,atk,drop_item}],
   maps:[{id,walkable_value}], summary:{...}}

推斷標記（誠實保留，勿當原版事實）：
  - 對話分類：關鍵字推斷，cat=優先序首個命中
    （傳送>商店>職業>陣營>傭兵>戰場>任務），tags=全部命中；無命中=一般。
  - 商店分類依物品名關鍵字推斷；價格公式推斷（類別基價 x id 序位，
    id 以 2500 為週期取序位，四個相同物品塊同名同價）。
    Item.ctn 有名 4,624 = 1,156 x 4 塊完全相同（實測逐筆相等），全量保留。
  - 技能 slots=Skill.dat header byte3【推斷技能格需求】；
    passive 依 SkillDesc 說明「被動技能」標記。
  - 怪物座標【推斷座標，blk真格】：座標本身是生成的，但保證落在 blk 值=1
    的格上（值1=可行走【推斷】，源自 AO/神劍對照；格值 2/3/4 語意未定，不使用）。
    索引假設 row-major：cell = grid[y*w+x]【推斷，未對照 exe】。
    每圖生成數 = min(64, max(12, cache條目數*4))，def_id 依 cache 條目
    round-robin，sector 散佈 + hash 選格，同圖座標不重複。
  - 怪物 name：def_id 與 cd9 檔名無對照表，name 為 cd9 去重名池
    （含道具/資源類貼圖名，如寶箱/木箱）依 def_id hash deterministic
    指派【推斷對應】，同 def_id 跨圖同名。
  - 怪物 hp/exp/atk/drop_item：公式/hash 推斷（見 monster_stats），
    def_id 順序不假設強弱，同 def_id 跨圖數值一致；
    drop_item 自第一塊有名物品（id<2500）hash 選取，保證為真物品 id。
輸出單檔 compact JSON（<3MB），無時間戳，同輸入必同輸出。
"""
import argparse
import hashlib
import json
import math
import re
import struct
import sys
import zlib
from collections import Counter
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent          # mori-lib/
ROOT = LIB.parent                                       # projects/mori/
CLIENT = ROOT / "client_extracted" / "末日聖戰"

# ---------------------------------------------------------------- 對話分類
# 優先序即 cat 判定序：傳送 > 商店 > 職業 > 陣營 > 傭兵 > 戰場 > 任務 > 一般
DIALOGUE_KEYWORDS = [
    ("傳送", ["傳送", "送我至", "送我到", "送我去", "移動到"]),
    ("商店", ["商店", "購買", "選購", "販賣", "售價", "價格", "多少錢",
              "要買", "不想買", "購入", "商品", "貨品", "買下", "賣給"]),
    ("職業", ["職業", "轉職", "就職", "學習技能", "我要學習", "技能書",
              "重置技能", "技能格", "技能點數", "轉生"]),
    ("陣營", ["陣營", "聯軍", "帝國", "軍階", "官階", "聲望"]),
    ("傭兵", ["傭兵", "招喚士兵", "招喚兵", "士兵", "兵種", "雇用", "招募"]),
    ("戰場", ["戰場", "戰區", "攻城", "城主", "破城"]),
    ("任務", ["任務", "委託", "收集", "消滅", "討伐", "尋找", "交給我", "證明"]),
]


def classify_dialogue(text):
    tags = [cat for cat, kws in DIALOGUE_KEYWORDS if any(k in text for k in kws)]
    return (tags[0] if tags else "一般"), tags


# ---------------------------------------------------------------- 物品分類/價格
# 依物品名關鍵字推斷；順序即優先序（書冊/染料等先歸雜貨，避免「技能書」進武器店）
ITEM_EXCLUDE_MISC = ["書", "冊", "頁", "染料", "令牌", "勳章", "家書", "地圖",
                     "鑰匙", "通行證", "捲軸", "卷軸", "水晶", "碎片", "結晶",
                     "精石", "魔石", "套件"]
ITEM_KEYWORDS = [
    ("武器店", ["劍", "刀", "槍", "弓", "杖", "鞭", "戟", "斧", "鎚", "錘",
                "棍", "棒", "扇", "爪", "刃", "鏢", "弩", "炮", "拳套",
                "箭", "匕首", "矛", "鐮", "叉"]),
    ("防具店", ["甲", "鎧", "衣", "袍", "帽", "盔", "靴", "鞋", "護腕", "護手",
                "盾", "褲", "裙", "衫", "面具", "耳環", "項鍊", "戒指",
                "手套", "腰帶", "披風", "護肩", "護腿", "頭巾", "冠", "服",
                "刺環", "戰裝", "裝備"]),
    ("藥品店", ["藥", "丹", "丸", "膏", "繃帶", "解毒", "回復", "恢復",
                "治療", "癒合", "補血", "補氣", "仙草", "靈芝", "人參"]),
    ("食物店", ["肉", "酒", "飯", "麵包", "湯", "茶", "水果", "蛋", "魚",
                "蝦", "蟹", "菜", "餅", "糕", "糖", "瓜", "豆", "桃", "梨",
                "包子", "饅頭", "餃", "烤", "炒", "燉", "熱狗", "點心"]),
]
ITEM_BASE_PRICE = {"武器店": 250, "防具店": 140, "藥品店": 60,
                   "食物店": 12, "雜貨店": 40}


def classify_item(name):
    if any(k in name for k in ITEM_EXCLUDE_MISC):
        return "雜貨店"
    for shop, kws in ITEM_KEYWORDS:
        if any(k in name for k in kws):
            return shop
    return "雜貨店"


def item_price(shop, item_id):
    """價格推斷：基價 x (1+2*序位)，序位=(id%2500)/2499（四塊同名同價），
    四捨五入到 5，下限 5。"""
    rank_frac = (item_id % 2500) / 2499.0
    raw = ITEM_BASE_PRICE[shop] * (1 + 2 * rank_frac)
    return max(5, int(round(raw / 5.0)) * 5)


# ---------------------------------------------------------------- 怪物
def monster_stats(def_id):
    """數值推斷公式：level_est 為 def_id 的 deterministic 偽等級（5..50），
    不假設 id 順序代表強弱；hp=30+18*lv+(def_id%7)*10，exp=10+8*lv，atk=3+lv//2。"""
    lv = 5 + (def_id * 37) % 46
    return {"hp": 30 + 18 * lv + (def_id % 7) * 10,
            "exp": 10 + 8 * lv, "atk": 3 + lv // 2}


def _hash_int(*parts):
    return int(hashlib.md5(":".join(str(p) for p in parts).encode()).hexdigest()[:8], 16)


def load_blk(path):
    b = path.read_bytes()
    w, h = struct.unpack("<ii", b[:8])
    grid = b[8:]
    assert len(grid) == w * h, f"{path}: blk 長度 {len(grid)} != {w}*{h}"
    return w, h, grid


def scatter_spawns(map_id, entries, w, h, grid):
    """每圖生成數 = min(64, max(12, 條目數*4))，def_id 依 cache 條目順序
    round-robin（重複條目自然權重較高）；地圖切 sector 逐格散佈，
    sector 內以 hash 選 blk 值=1 的格，碰撞時 deterministic 探測下一格。
    座標【推斷】，格值為真。"""
    target = min(64, max(12, len(entries) * 4))
    walk_value = 1
    walkable = [(i % w, i // w) for i, v in enumerate(grid) if v == walk_value]
    assert walkable, f"map{map_id}: 無 blk 值={walk_value} 的格"
    cols = max(1, math.ceil(math.sqrt(target * w / h)))
    rows = max(1, math.ceil(target / cols))
    sectors = {}
    for x, y in walkable:
        sectors.setdefault((min(cols - 1, x * cols // w),
                            min(rows - 1, y * rows // h)), []).append((x, y))
    used, spawns = set(), []
    for i in range(target):
        def_id = entries[i % len(entries)]
        occ = i // len(entries)
        cells = sectors.get((i % cols, (i // cols) % rows)) or walkable
        start = _hash_int("mori-spawn", map_id, def_id, occ, i) % len(cells)
        for step in range(len(cells)):
            x, y = cells[(start + step) % len(cells)]
            if (x, y) not in used:
                break
        else:  # sector 全滿，退回全圖探測
            start = _hash_int("mori-spawn-fb", map_id, i) % len(walkable)
            for step in range(len(walkable)):
                x, y = walkable[(start + step) % len(walkable)]
                if (x, y) not in used:
                    break
        used.add((x, y))
        spawns.append((def_id, x, y))
    return spawns, len(walkable), walk_value


# ---------------------------------------------------------------- 來源解析
def read_zlib_big5(path):
    return zlib.decompress(path.read_bytes()).decode("big5", errors="replace")


def parse_hash_records(text):
    """id\\ttext#\\r\\n 段落（text 可含換行）-> [(id, text)]，換行正規化為 \\n。"""
    recs = []
    for chunk in text.split("#\r\n"):
        if not chunk.strip():
            continue
        sid, sep, body = chunk.partition("\t")
        assert sep and sid.isdigit(), f"段落格式異常: {chunk[:40]!r}"
        recs.append((int(sid), body.replace("\r\n", "\n").strip()))
    return recs


def monster_name_pool(data_dir):
    """M_*.cd9 檔頭 Big5 貼圖名 -> 去重名池（去 .tga 與編輯後綴，排序 deterministic）。"""
    names = []
    for path in sorted(data_dir.glob("M_*.cd9")):
        raw = path.read_bytes().split(b"\x00")[0]
        name = raw.decode("big5", errors="replace")
        name = re.sub(r"\.tga$", "", name, flags=re.I)
        name = re.sub(r"[-_]?(TGA|編輯用|人類方).*$", "", name)
        name = re.sub(r"(總和|總表|總合|拷貝)+$", "", name)
        name = re.sub(r"^(不用編|N-)", "", name).strip()
        if name and name not in names:
            names.append(name)
    return names


# ---------------------------------------------------------------- 主流程
def build(client_dir):
    data_dir = client_dir / "Data"
    map_dir = client_dir / "Map"

    # 1) dialogues 全量
    dialogues = []
    for did, text in parse_hash_records(read_zlib_big5(data_dir / "NPCClientData.cat")):
        cat, tags = classify_dialogue(text)
        dialogues.append({"id": did, "text": text, "cat": cat, "tags": tags})
    dialogues.sort(key=lambda d: d["id"])

    # 2) items 有名全量（排除 未知/Unknown；四塊相同全保留）
    items = []
    for line in read_zlib_big5(data_dir / "Item.ctn").splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or not parts[0].isdigit():
            continue
        iid, name = int(parts[0]), parts[1].strip()
        if name in ("", "未知", "Unknown", "無"):
            continue
        shop = classify_item(name)
        items.append({"id": iid, "name": name,
                      "price": item_price(shop, iid), "shop": shop})
    items.sort(key=lambda i: i["id"])

    # 3) skills 有名（Skill.ctn 256 筆中排除 無/UnKnown）+ slots/passive
    desc = dict(parse_hash_records(read_zlib_big5(data_dir / "SkillDesc.cat")))
    skill_dat = (data_dir / "Skill.dat").read_bytes()
    assert len(skill_dat) == 256 * 216, f"Skill.dat {len(skill_dat)} != 256*216"
    skills = []
    for line in read_zlib_big5(data_dir / "Skill.ctn").splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or not parts[0].isdigit():
            continue
        sid, name = int(parts[0]), parts[1].strip()
        if name in ("", "無", "UnKnown", "Unknown"):
            continue
        skills.append({"id": sid, "name": name,
                       "slots": skill_dat[sid * 216 + 3],
                       "passive": 1 if "被動技能" in desc.get(sid, "") else 0})
    skills.sort(key=lambda s: s["id"])

    # 4) maps 33 張 + MonsterCache 每圖條目 -> monsters 散佈
    cache_raw = (data_dir / "MonsterCache.dat").read_bytes()
    assert len(cache_raw) == 64 * 300 * 4, f"MonsterCache.dat {len(cache_raw)} != 64*300*4"
    cache = []
    for rec in range(64):
        vals = struct.unpack("<300i", cache_raw[rec * 1200:(rec + 1) * 1200])
        cache.append([v for v in vals if v != -1])

    name_pool = monster_name_pool(data_dir)
    drop_pool = [i["id"] for i in items if i["id"] < 2500]
    assert name_pool and drop_pool

    maps, monsters = [], []
    per_map = {}
    next_id = 1
    for map_id in range(33):
        w, h, grid = load_blk(map_dir / f"Map{map_id:02d}.blk")
        entries = cache[map_id]
        walkable_cells = sum(1 for v in grid if v == 1)
        maps.append({"id": map_id, "walkable_value": 1})
        per_map[str(map_id)] = {"cache_entries": len(entries),
                                "walkable_cells": walkable_cells, "monsters": 0}
        if not entries:
            continue
        spawns, n_walk, _ = scatter_spawns(map_id, entries, w, h, grid)
        assert n_walk == walkable_cells
        per_map[str(map_id)]["monsters"] = len(spawns)
        for def_id, x, y in spawns:
            monsters.append({
                "id": next_id, "def_id": def_id,
                "name": name_pool[_hash_int("mori-mon-name", def_id) % len(name_pool)],
                "map": map_id, "x": x, "y": y,
                **monster_stats(def_id),
                "drop_item": drop_pool[_hash_int("mori-drop", def_id) % len(drop_pool)],
            })
            next_id += 1

    dialogue_by_cat = Counter(d["cat"] for d in dialogues)
    summary = {
        "generated_by": "tools/build_content.py（可重跑，deterministic，無時間戳）",
        "sources": ["Data/NPCClientData.cat", "Data/Item.ctn", "Data/Skill.ctn",
                    "Data/SkillDesc.cat", "Data/Skill.dat", "Data/MonsterCache.dat",
                    "Data/M_*.cd9", "Map/MapXX.blk"],
        "counts": {
            "dialogues": len(dialogues),
            "dialogue_by_cat": {c: dialogue_by_cat.get(c, 0) for c, _ in
                                DIALOGUE_KEYWORDS + [("一般", [])]},
            "items": len(items),
            "items_by_shop": dict(Counter(i["shop"] for i in items)),
            "skills": len(skills),
            "skills_passive": sum(s["passive"] for s in skills),
            "skills_by_slots": {str(k): v for k, v in
                                sorted(Counter(s["slots"] for s in skills).items())},
            "monsters": len(monsters),
            "monster_maps": len(maps),
            "monster_maps_nonempty": sum(1 for v in per_map.values() if v["monsters"]),
            "monster_cache_entries": sum(len(cache[m]) for m in range(33)),
            "monster_def_ids": len({m["def_id"] for m in monsters}),
            "monster_name_pool": len(name_pool),
        },
        "per_map": per_map,
        "inference_notes": {
            "dialogue_cat": "關鍵字推斷，優先序 傳送>商店>職業>陣營>傭兵>戰場>任務>一般；tags 為全部命中類別",
            "dialogue_keywords": {c: kws for c, kws in DIALOGUE_KEYWORDS},
            "item_shop": "依物品名關鍵字推斷（書冊/染料/令牌/捲軸/碎片/套件等先歸雜貨店；武器>防具>藥品>食物>雜貨）",
            "item_price": "【推斷公式】類別基價（武器250/防具140/藥品60/食物12/雜貨40）x(1+2*(id%2500)/2499)，四捨五入至5，下限5；Item.ctn 有名4624=1156x4塊完全相同（實測），全量保留且同名同價",
            "skill_slots": "Skill.dat header byte3【推斷技能格需求】；passive 依 SkillDesc.cat 說明「被動技能」標記；Skill.ctn 256筆僅取有名126（排除 無/UnKnown）",
            "monster_cache": "MonsterCache.dat 76800B 解析為 64筆x300個i32（-1空槽）【推斷形狀】，非空26筆落在筆2..31內，對齊33張地圖 index（圖0/1/5/6/7/8/32空）；def_id 語意為怪物定義 id【推斷】",
            "monster_coord": "【推斷座標，blk真格】座標生成但保證落在 blk 值=1 的格（值1=可行走【推斷】源自AO/神劍對照，2/3/4語意未定不使用）；索引 row-major grid[y*w+x]【推斷】；每圖生成 min(64,max(12,條目*4)) 隻，def_id 依 cache 條目 round-robin，sector 散佈+hash 選格，同圖不重複",
            "monster_name": "def_id 與 M_*.cd9 無對照表；name 自 cd9 檔頭貼圖名去重名池（含寶箱/木箱等道具資源類）依 def_id hash deterministic 指派【推斷對應】，同 def 跨圖同名",
            "monster_stats": "【推斷公式】level_est=5+(def_id*37)%46；hp=30+18*lv+(def_id%7)*10；exp=10+8*lv；atk=3+lv//2；drop_item 自第一塊有名物品（id<2500）依 def_id hash 選取。def_id 順序不假設強弱，同 def 跨圖一致",
        },
    }
    return {"dialogues": dialogues, "items": items, "skills": skills,
            "monsters": monsters, "maps": maps, "summary": summary}


def validate(content, client_dir):
    """獨立驗證：筆數、座標皆在 blk 值=1 格且同圖不重複、掉落為真物品。"""
    c = content["summary"]["counts"]
    assert c["dialogues"] == 2118 == len(content["dialogues"])
    assert sum(c["dialogue_by_cat"].values()) == 2118
    assert c["items"] == 4624 == len(content["items"])
    assert sum(c["items_by_shop"].values()) == 4624
    assert c["skills"] == 126 == len(content["skills"])
    assert len(content["maps"]) == 33
    assert [m["id"] for m in content["maps"]] == list(range(33))
    assert all(m["walkable_value"] == 1 for m in content["maps"])
    item_ids = {i["id"] for i in content["items"]}
    assert all(m["drop_item"] in item_ids for m in content["monsters"])
    assert [m["id"] for m in content["monsters"]] == \
        list(range(1, len(content["monsters"]) + 1))
    by_map = {}
    for m in content["monsters"]:
        by_map.setdefault(m["map"], []).append(m)
    for map_id, mons in by_map.items():
        assert len(mons) <= 64
        w, h, grid = load_blk(client_dir / "Map" / f"Map{map_id:02d}.blk")
        pts = [(m["x"], m["y"]) for m in mons]
        assert len(set(pts)) == len(pts), f"map{map_id} 座標重複"
        for x, y in pts:
            assert 0 <= x < w and 0 <= y < h and grid[y * w + x] == 1, \
                f"map{map_id} ({x},{y}) 非 blk 值=1 格"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--client-dir", type=Path, default=CLIENT)
    ap.add_argument("--out", type=Path, default=LIB / "data" / "content.json")
    args = ap.parse_args()

    content = build(args.client_dir)
    validate(content, args.client_dir)
    text = json.dumps(content, ensure_ascii=False, separators=(",", ":")) + "\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    reloaded = json.loads(args.out.read_text(encoding="utf-8"))
    assert reloaded["summary"]["counts"] == content["summary"]["counts"]
    size = args.out.stat().st_size
    assert size < 3 * 1024 * 1024, f"content.json {size} bytes >= 3MB"
    print(json.dumps(content["summary"]["counts"], ensure_ascii=False, indent=1))
    print(f"out={args.out} bytes={size} ({size/1024:.0f} KiB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
