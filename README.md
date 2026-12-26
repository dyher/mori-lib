# 末日聖戰 — NeolithSharp + LPC 重寫骨架

協定依 2026-12-26 `Client.exe` 靜態反組譯實測整合
（`../末日聖戰封包表.md`；未執行原版 exe、真 client 未實測），
骨架源自 shenjian-lib 平移。ES2 扁平佈局：`adm/`
（boot/protocols/daemons/obj）、`clone/`、`cmds/`、`d/`、`data/`、
`feature/`、`include/`、`std/`、`tools/`、`www/`，繁體中文註解。
driver 路線同 NeolithSharp 前身
LithosNet（https://github.com/dyher/LithosNet）。

- Login :11043（`IPData.ini` 實測；Patch :11040 本骨架不開）
- Game :2012【弱推斷：Login 比神劍 11042 +1，Game 或比神劍
  推斷值 2011 +1，可信度低，真 client 實測校準】
- www :18083 / wsproxy :5996（避開神劍 18082/5997，可同時開）
- SQLite 帳號 hero/secret（`data/mori.db` 執行時產生）
- 登入→選伺服器（ASIA ONE）→選角/創角/刪角→進圖 AOI→
  聊天/移動/攻擊/NPC 對話/裝備商店/技能格/聯軍・帝國勢力

## 協定實測表（反組譯整合，2026-12-26）

server 端集中定義在 `adm/protocols.lpc`；`www/index.html`、
`tools/mori_client_e2e.py`、`tools/mori_ws_e2e.py` 各有一份副本，
改協定須同步。payload 皆含 cmd 4B。

| 項目 | 實測值 |
|---|---|
| Login 金鑰 / marker | `FWWOL`（5B）/ 0xff |
| Game 金鑰 / marker | `FWWSYSUS`（8B）/ 0x00 |
| S→C cmd5 magic | `This Is FWW Login Server`（payload 28）／`This Is FWW Game Server`（payload 27），server 主動送【推斷主動送】 |
| C→S cmd5 HELLO | `The Message For FWW Client`（26B）+ 版本 3B，payload 33（Patch.ver 02 01 06） |
| S→C cmd6 | `isliu`（5B，payload 9） |
| C→S cmd7 | id[20]+pw[20]，payload 44 |
| S→C cmd16 伺服器列表 | payload 5+72n，IP@筆+32、port u16@筆+64 |
| S→C cmd30 角色列表 | payload 76 = 2 槽×36B（name12@0、byte@16=0 為空槽判準） |
| 選角／創角／刪角 | cmd31 payload 5（slot）／cmd32 payload 41（slot+36B 筆）／cmd34 payload 5（slot）——AO 編號，與神劍相反 |
| C2S 內層（cmd50） | 66 opcode 100~177；聊天 100（外層 12+len）、移動 101（16）、攻擊 102（12）同號 |
| S2C 內層（cmd51） | 112 opcode；210 payload 888（name@+8、x/y u16@+96/+98）、211 784、212 84、213 24、214 52、220 20+len、221 4+8n、222 4+12n、223 12、224 4、232 12 |
| Game port | 2012【弱推斷保留，未實測】 |
| 出生圖 | Map01 (100,100)【推斷，地圖名未萃取】 |

## 啟動

```sh
cd mori-lib
dotnet <NeolithSharp>/neolith-sharp.dll -f config.mori
# [mori] login :11043 game :2012 (SQLite /data/mori.db)
# [mori] www http://127.0.0.1:18083/ (wsproxy :5996)
python3 tools/mori_client_e2e.py   # 模擬 client 全流程（TCP）
python3 tools/mori_ws_e2e.py       # www/WS 全流程（HTTP+wsproxy）
python3 tools/convert_mori_assets.py  # 重產 www/assets（只讀 client，不執行 exe）
python3 tools/convert_mori_sprites.py # 重產 sprite 真幀 PNG+manifest（同上）
```

env：MORI_LOGIN_PORT / MORI_GAME_PORT / MORI_PUBLIC_IP /
MORI_WWW_PORT（預設 18083，0 停用）/ MORI_WS_PORT（預設 5996，
0 停用）/ MORI_AUTOREGISTER=1（測試自動註冊，預設關）。

## www client（瀏覽器免端）

1. 啟動 server（同上，www/wsproxy 預設開啟）。
2. 瀏覽器開 <http://127.0.0.1:18083/>，預填 hero/secret，
   登入→選伺服器→角色列表（可創角 cmd32/刪角 cmd34）→
   選角 cmd31 進圖（出生圖 Map01【推斷】，出生 100,100）。
3. 操作：點格子或方向鍵/WASD 移動、點怪物攻擊、點 NPC
   對話、聊天框 Enter 送出；怪物 def_id 真幀、玩家 body+head
   八向站/走播幀（sprite_manifest.json 懶載入，未對映/未載入
   fallback 色點）、NPC 名稱色點與 HP 條、地圖
   assets/map1.png+json、登入背景 assets/loginbg.png
   （LoginBG1_800，800×600）。背包/裝備/技能/勢力為骨架面板。
4. 區網開啟：server 設 `MORI_PUBLIC_IP=<區網IP>`，並以該 IP
   開頁（wsproxy 白名單 127.0.0.1/localhost/MORI_PUBLIC_IP
   × login/game 實際 port）。port 覆寫時頁面可用
   `?ws=<ws_port>&loginPort=<login_port>` 指定。

## 內容深化（2026-12-26）

本體為末日聖戰；《巴哈姆特戰紀》是其改版，資料僅作改版
對照推導（`../內容推導補充-巴哈姆特戰記.md`）。
`tools/build_content.py` 萃取產 `data/content.json`
（deterministic）：NPC 對話 2,118 段事件鏈（`/dialogue id`
依分類接商店/職業/陣營/傭兵/戰場/任務）、物品 4,624 全表
五商店（`/shops`、`/buyitem`）、技能有名 126、怪物 1,208 隻
26 圖分佈（座標推斷、blk 真格）。三大種族六職業（`/race`
`/job` 持久化）、聯軍/帝國陣營幣與勳章、怪物傭兵
（`/mercenary`，上限依官階、將軍 100）攻城結算、戰場
（`/battlefield` PVP 標記/結算）骨架接線，www 同步按鈕面板。
驗證：`tools/mori_content_e2e.py` + 既有 client/ws e2e 全通。

## sprite 真幀（2026-12-26）

`tools/convert_mori_sprites.py`：.cd 動畫表列數同神劍
（cd1/2/3/8=208、cd4=120、cd5/9=832、cd6=8、cd7=128，
487 檔全驗證引用恰 0..count-1），packed rect 逐幀切分、
純黑 color-key 去背。產出 `www/assets/sprites/` 133 張 PNG
（怪物全量 129 + 玩家 body/head 男女 4，9,231,351B）+
`www/assets/sprite_manifest.json`（1,585,550B，幀總數
40,969）。def_id 對映依 Client.exe 內 300 筆怪物名表序
（A01-A17/B01-B20/C01-C26/D01-D12 各 _1.._4，族基底
A0/B68/C148/D252；index=def_id【推斷】，未反組譯引用處）：
對映 212/300（high 130 含 M_C22_4 與 M_C21_4 cd
byte-identical 共用、low 同組共用 82、未對映 88）；
MonsterCache 118 def 中同名 58/共用 31/全組無檔 29
（A16/A17/B06/B19/B20/C01/C09/C24 疑 patch 缺檔），
出生覆蓋 1023/1208。怪物 stand=layer*4+dir（列 0-31）、
walk=32+layer*4+dir（列 32-63，layer 0..7）、玩家八向
站列 0-7/走列 8-15 + head dy-45，方向序目測推斷；
列 64+ 其他動作未接線，NPC 維持色點。驗證：JS 語法檢查、
manifest 幀座標全在 PNG 內、ws e2e（含 sprite 資產 GET）
與 client e2e 全通；瀏覽器實機未測。

## 內容種子（萃取來源）

- NPC：新手導師/商會會長/基礎技能導師/陣營總管
  （`Data/NPC_*.cd5` 檔頭 Big5 貼圖名去後綴）；怪物：女強盜/魔僵屍
  （`Data/M_*.cd9` 檔頭）。座標/HP/exp/掉落【推斷種子】。
- 物品/技能樣本：`Item.ctn`（有名 4,624）、`Skill.ctn`（256 筆），
  見 `data/seed.json`、`data/mori_data.json`；技能格數/cap【佔位推斷】
  （`Skill.dat` 256×216B 未解析）。
- 裝備商店：`NPCClientData.cat` 分級對話（0-20/21-50/51-80 級，
  骨架先開 0-20 級種子，價格推斷，貨幣金幣）。
- 玩法差異（盤點）：三大種族六職業、聯軍/帝國、帶怪物傭兵攻城、
  即時格鬥戰場——本骨架先接勢力與商店，傭兵/攻城/戰場待後批。
  限制級內容未納入種子，保留範圍待使用者決定。

## 誠實保留

真 client 未實測（未執行原版 exe、無抓包）；Game port 2012 為
弱推斷；狀態訊息碼逐項語意、角色筆欄位語意、210/211 擴充區
（888/784 中骨架補零部分）、C2S 117/175/177 與買賣 106/107
變長形狀、S2C 未量項語意皆未驗證；cmd38/39 結果訊息語意、
分頁摘要 op246/265/266 與地面物品 op280 形狀仍為骨架推斷
（與實測推進量 246=4、265/266=4+4n 不符，待後批校準）；
www client 瀏覽器未實測（JS 語法檢查 + WS e2e 驗證協定面）；
地圖名未萃取、格值語意未解析；sprite def 對映 index=def_id、
方向序與 head dy-45 為推斷（見 sprite 真幀節）；
HP/MP 與怪物 HP server 未下發（www 顯示骨架預設/只畫框）；
Patch server（11040）未做。
