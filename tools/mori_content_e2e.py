#!/usr/bin/env python3
# 末日聖戰內容系統 e2e：content_d 載入 data/content.json（未產出時
# fallback mori_data+seed 樣本，/content 會標 source）後，驗證
# /content /dialogue 事件鏈 /shops /buyitem /item /skill 全表查詢
# /race /job 持久化 /faction 陣營幣勳章 /mercenary 雇傭攻城結算
# /battlefield 進場標記結算，並重連驗證 race/job/傭兵持久化。
# 前置：server 已啟動（dotnet neolith-sharp.dll -f config.mori）。
# 用法：python3 tools/mori_content_e2e.py [login_port] [game_port]
# 帳號 hero/secret（種子帳號）。可重跑：冷卻/上限/金幣不足等
# 狀態相依結果以「任一合理訊息」斷言；結束解雇傭兵、離戰場，
# 不污染既有 mori_client_e2e/mori_ws_e2e 的 AOI 斷言。
import re, socket, struct, sys, random, time
LOGIN_PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 11043
GAME_PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 2012

def enc(key, plain, marker):
    r = random.randrange(256)
    body = bytes(((~b) + key[i % len(key)] + r) & 0xff
                 for i, b in enumerate(plain))
    return struct.pack('<HBB', (~len(plain)) & 0xffff, (~r) & 0xff,
                       marker) + body

class Conn:
    def __init__(self, port, key, marker):
        self.s = socket.create_connection(('127.0.0.1', port), timeout=5)
        self.key, self.marker, self.buf = key, marker, b''
    def send(self, cmd, payload=b''):
        self.s.sendall(enc(self.key, struct.pack('<I', cmd) + payload,
                           self.marker))
    def recv(self, timeout=5):
        self.s.settimeout(timeout)
        while len(self.buf) < 4:
            d = self.s.recv(65536)
            if not d: raise EOFError('closed')
            self.buf += d
        ln = (~struct.unpack('<H', self.buf[:2])[0]) & 0xffff
        while len(self.buf) < 4 + ln:
            d = self.s.recv(65536)
            if not d: raise EOFError('closed')
            self.buf += d
        frame, self.buf = self.buf[:4 + ln], self.buf[4 + ln:]
        r = (~frame[2]) & 0xff
        plain = bytes((~((b - self.key[i % len(self.key)] - r) & 0xff))
                      & 0xff for i, b in enumerate(frame[4:]))
        return struct.unpack('<I', plain[:4])[0], plain[4:]
    def expect(self, cmd):
        c, p = self.recv(); assert c == cmd, (c, cmd); return p
    def drain_text(self, idle=0.5):
        """收齊回覆封包（聊天/摘要/廣播），回傳合併文字。"""
        out = []
        while True:
            try:
                c, p = self.recv(timeout=idle)
            except (socket.timeout, TimeoutError):
                break
            out.append(''.join(ch for ch in p.decode('utf-8', 'ignore')
                               if ch >= ' ' or ch == '\n'))
        return '\n'.join(out)

def fixed(s, n):
    b = s.encode(); return b[:n].ljust(n, b'\0')

def enter_world():
    g = Conn(GAME_PORT, b'FWWSYSUS', 0x00)
    assert g.expect(5) == b'This Is FWW Game Server'
    g.send(5, b'The Message For FWW Client' + bytes([2, 1, 6]))
    assert g.expect(6) == b'isliu'
    g.send(7, fixed('hero', 20) + fixed('secret', 20))
    g.send(33); p = g.expect(30); assert len(p) == 72
    assert p[:4] == b'Hero', p[:12]
    g.send(31, bytes([0]))
    p = g.expect(51)
    assert struct.unpack('<I', p[:4])[0] == 210
    char_num = struct.unpack('<H', p[4:6])[0]
    g.send(43); g.expect(51)
    g.send(44); p = g.expect(51)
    monsters, off = [], 0
    sizes = {212: 84, 213: 24, 214: 52}
    while off < len(p):
        op = struct.unpack('<I', p[off:off + 4])[0]
        if op == 214:
            mid = struct.unpack('<I', p[off + 4:off + 8])[0]
            def_id = struct.unpack('<H', p[off + 24:off + 26])[0]
            monsters.append((mid, def_id))
        off += 4 + sizes[op]
    print('AOI monsters', monsters)
    return g, char_num, monsters

# Login 冒煙（與既有 e2e 同形狀）
c = Conn(LOGIN_PORT, b'FWWOL', 0xff)
assert c.expect(5) == b'This Is FWW Login Server'
c.send(5, b'The Message For FWW Client' + bytes([2, 1, 6]))
assert c.expect(6) == b'isliu'
c.send(7, fixed('hero', 20) + fixed('secret', 20))
p = c.expect(16); assert p[0] == 1
c.s.close()

g, char_num, monsters = enter_world()

def cmd(text, *subs):
    b = text.encode()
    g.send(50, struct.pack('<IHH', 100, char_num, len(b)) + b)
    got = g.drain_text()
    if subs:
        assert any(s in got for s in subs), (text, subs, got[:500])
    print('ok', text, '->', got.strip().split('\n')[0][:80])
    return got

# 內容總覽 / 全表查詢
got = cmd('/content', '內容來源：')
source = 'content.json' if '來源：content.json' in got else 'fallback'
print('content source =', source)
cmd('/item 1', '物品[1]')
cmd('/skill 1', '技能[1]', '武器技巧')

# 對話事件鏈：先列分類，解析各 cat 範例 id 逐一觸發
got = cmd('/dialogue', '對話分類：')
cat_ids = dict(re.findall(r'(\S+?)（\d+則）： \[(\d+)\]', got))
print('dialogue cat sample ids', cat_ids)
assert cat_ids, got
for cat, did in list(cat_ids.items())[:8]:
    cmd(f'/dialogue {did}', f'對話[{did}]')
cmd('/dialogue 999999999', '無此對話')

# 商店：列表 -> 看貨 -> 買最便宜一件
got = cmd('/shops', '商店列表：')
m = re.search(r'\[(\d+)\](\S+?)\(\d+件\)', got)
assert m, got
got = cmd(f'/shops {m.group(1)}', '商店「')
stock = re.findall(r'\[(\d+)\][^\[\]]*? (\d+)金幣', got)
assert stock, got
iid, price = min(stock, key=lambda t: int(t[1]))
cmd(f'/buyitem {iid}', '買下', '金幣不足', '不可購買')

# 種族 / 職業（持久化，後段重連驗證）
cmd('/race', '三大種族')
cmd('/race 1', '種族已選：人類')
cmd('/job', '六大職業')
cmd('/job 1', '職業已選：戰士')

# 陣營深化：加入聯軍、領陣營幣、打怪得勳章後兌換
cmd('/faction alliance', '已加入陣營：聯軍')
cmd('/faction coin', '領取陣營幣', '冷卻')
if monsters:
    for _ in range(12):
        g.send(50, struct.pack('<IHH', 102, char_num, monsters[0][0]))
        if '擊敗' in g.drain_text(0.4):
            break
cmd('/faction medal', '兌換陣營勳章', '勳章不足')
cmd('/faction info', '傭兵上限')

# 傭兵：狀態 -> 雇傭（AOI 怪 def 優先，退而求其次試常見 def）
cmd('/mercenary', '怪物傭兵：')
candidates = [d for _, d in monsters] + [61, 1, 2, 10, 20]
hired = False
for def_id in candidates:
    got = cmd(f'/mercenary hire {def_id}', '雇傭怪物傭兵', '上限',
              '金幣不足', '無 def_id')
    if '雇傭怪物傭兵' in got:
        hired = True; break
    if '上限' in got or '金幣不足' in got:
        break
print('mercenary hired =', hired)
if hired:
    cmd('/mercenary', '傭兵[')
    cmd('/mercenary siege', '攻城結算：')

# 戰場：進場標記 -> 狀態 -> 離場 -> 結算
cmd('/battlefield enter', '進入戰場')
cmd('/battlefield', 'PVP標記中')
cmd('/battlefield leave', '離開戰場')
cmd('/battlefield settle', '戰場結算：')
cmd('/status', '人類/戰士')

# 重連驗證持久化（race/job/傭兵名冊）
g.s.close(); time.sleep(0.3)
g, char_num, monsters = enter_world()
cmd('/status', '人類/戰士')
cmd('/mercenary', '怪物傭兵：')
cmd('/race', '目前：人類')

# 清理：解雇傭兵（AOI 不留 214 額外筆）、陣營幣換回金幣
cmd('/mercenary dismiss all', '解雇全部傭兵')
cmd('/faction spend', '換金幣', '陣營幣不足')
g.s.close()
print(f'MORI CONTENT E2E PASSED (source={source})')
