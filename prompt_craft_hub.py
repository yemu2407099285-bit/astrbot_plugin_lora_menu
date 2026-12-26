"""构图工坊（Prompt-Craft）后端接口模块：供绘图终端第 5 个标签页调用。

设计原则：
- 独立模块，只在 main.py _proxy() 里做一处入口分发，尽量减少对原插件的侵入；
- 直接读写 AstrBot bot 共用的 core/data/skills/prompt-craft 目录，保证网页端与聊天 bot 数据一致；
- 若本机同时存在 ~/.gemini/config/skills/prompt-craft，角色卡与题材卡保存时顺手镜像同步。
"""

from __future__ import annotations

import base64
import hashlib
import concurrent.futures
import json
import os
import random
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any


import contextlib
import ipaddress
import http.client
import io
import threading

_cache_lock = threading.RLock()
import math
import logging
import contextvars


_log = logging.getLogger(__name__)
_mirror_errors = contextvars.ContextVar('mirror_errors', default=None)
_script_slots = threading.BoundedSemaphore(2)

_write_lock = threading.RLock()


@contextlib.contextmanager
def _shared_write():
    """AstrBot 和独立工坊桥共享文件锁，异常退出时由系统释放。"""
    key = hashlib.sha256(os.fsencode(os.path.normcase(str(PLUGIN_DIR)))).hexdigest()[:20]
    lock_path = Path(tempfile.gettempdir()) / f"lora-menu-craft-{key}.lock"
    with _write_lock, lock_path.open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            deadline = time.monotonic() + 45
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise ValueError("工坊文件正在保存，请稍后重试")
                    time.sleep(0.1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)

def _atomic(path, text, encoding="utf-8"):
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_text(text, encoding=encoding)
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)

def _verify_image(data):
    from PIL import Image
    if len(data)>30*1024**2:
        raise ValueError("图片超过30MB")
    with Image.open(io.BytesIO(data)) as im:
        if im.width*im.height > 32000000 or im.format not in ("JPEG","PNG","GIF","WEBP","BMP"):
            raise ValueError("图片尺寸或格式不支持")
        mime = Image.MIME[im.format]
        im.verify()
        return mime

def _decode_image(raw):
    if len(raw)>40*1024**2:
        raise ValueError("图片超过30MB")
    data = base64.b64decode(raw,validate=True)
    _verify_image(data)
    return data

def _public_image(u, *, limit=30 * 1024**2):
    if u.scheme not in ("http","https") or not u.hostname:
        raise ValueError("非法地址")
    if u.username or u.password or u.port not in (None,80,443):
        raise ValueError("非法地址")
    cls = http.client.HTTPSConnection if u.scheme=="https" else http.client.HTTPConnection
    with contextlib.closing(cls(u.hostname,u.port,timeout=15)) as conn:
        address = socket.getaddrinfo(u.hostname,conn.port,socket.AF_INET,socket.SOCK_STREAM)[0][4][0]
        ip = ipaddress.ip_address(address)
        if not ip.is_global or ip.is_multicast:
            raise ValueError("禁止内网地址")
        conn._create_connection = lambda dest,*args,**kw: socket.create_connection((address,conn.port),*args,**kw)
        path = urllib.parse.urlunsplit(("", "", u.path or "/", u.query,""))
        conn.request("GET",urllib.parse.quote(path,safe="/?=&%:+"),headers={"User-Agent":"Mozilla/5.0"})
        with conn.getresponse() as resp:
            if resp.status != 200:
                raise ValueError("图片下载失败")
            data = resp.read(limit + 1)
            if len(data) > limit:
                raise ValueError("图片超过大小限制")
            return _verify_image(data),data

def _trusted_comfy(url):
    return bool(re.fullmatch(r"http://(?:127\.0\.0\.1|localhost):(?:8188|18188)",url))

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None

_open_local = urllib.request.build_opener(urllib.request.ProxyHandler({}),_NoRedirect()).open

def _model_json(text, kind=dict):
    source = str(text or "")
    if len(source) > 512*1024:
        return None
    decoder = json.JSONDecoder()
    marker = r"\{" if kind is dict else r"\["
    for n,match in enumerate(re.finditer(marker,source)):
        if n >= 64:
            break
        try:
            value,_ = decoder.raw_decode(source,match.start())
            if isinstance(value,kind):
                return value
        except (ValueError,RecursionError):
            continue
    return None

PLUGIN_DIR = Path(__file__).resolve().parent
BOT_SKILL_DIR = PLUGIN_DIR.parent.parent / "skills" / "prompt-craft"
MIRROR_SKILL_DIR = Path.home() / ".gemini" / "config" / "skills" / "prompt-craft"
VIEW_HTML = PLUGIN_DIR / "views" / "prompt-craft" / "index.html"

COVER_LAYOUT_META = {
    "L1_circle_column": {"name": "L1 圆形纵列", "desc": "主图居左 65% 高，右侧纵排 3 个圆框"},
    "L2_hexagon_cluster": {"name": "L2 蜂窝六边形", "desc": "主图居中偏下，左右交错 4 个六边形"},
    "L3_diagonal_strips": {"name": "L3 倾斜带状", "desc": "主图中央斜区，上中下 3 条斜切带格"},
    "L4_film_strip": {"name": "L4 电影胶片", "desc": "主图占右 2/3，左侧贯通 4 格胶片条"},
    "L5_window_panes": {"name": "L5 车窗 / 格窗", "desc": "主图前景贴近，背景 3 格圆角窗格"},
    "L6_fan_cards": {"name": "L6 卡片扇形", "desc": "主图居上/右前倾，底部 3 张扇形卡片"},
    "L7_polaroid_string": {"name": "L7 拍立得挂绳", "desc": "主图居下仰角，顶部挂绳夹 3 张相片"},
}

COVER_THEMES = [
    {
        "id": "hospital", "name": "医院 / 诊所 / 保健室",
        "props": "medical clipboard, clinic badge, IV drip stand, stethoscope, blister-pack capsules, clinical thermometer, adhesive bandage",
        "sfx": ["ドキドキ", "びくっ", "じゅるっ"],
        "scene_en": "quiet pastel infirmary room behind parted white medical curtains, warm clinical window light",
        "outfit_en": "tailored white nurse dress with stethoscope around neck, parted front buttons, sheer white stockings",
        "titles": ["真夜中の秘密診察", "保健室のナイショ手当"],
        "subtitles": ["SECRET CLINIC CHECKUP", "PRIVATE INFIRMARY CARE"],
        "bubbles": ["お熱、測りましょうか？", "静かに…誰か来ちゃうよっ"],
        "notes": ["ふたりだけの特別な診察時間♡", "内緒の処方箋はまだまだ続く…"],
        "badges": ["特別診察", "秘密カルテ"],
    },
    {
        "id": "flight", "name": "航班 / 空乘 / 头等舱",
        "props": "folded cabin tray table, boarding pass, luggage tag, metal seatbelt buckle, sunlit oval cabin window, overhead call light",
        "sfx": ["わくわく", "ぷしゅっ", "ドキドキ"],
        "scene_en": "luxury first-class aircraft cabin beside sunlit oval windows, warm twilight sky view outside",
        "outfit_en": "fitted navy flight attendant uniform with silk neck scarf, tailored pencil skirt, sheer black tights",
        "titles": ["高度一万メートルの秘めごと", "ファーストクラスの秘密便"],
        "subtitles": ["FIRST CLASS FLIGHT", "MIDNIGHT CABIN SERVICE"],
        "bubbles": ["お客様、特別サービスいかがですか？", "シートベルト外しちゃダメですよ♡"],
        "notes": ["雲の上で二人きりの夜間フライト♡", "着陸まで誰にも内緒の特別便"],
        "badges": ["VIP搭乗", "深夜特別便"],
    },
    {
        "id": "shrine", "name": "神社 / 巫女 / 祭典",
        "props": "vermilion wooden torii silhouette, embroidered omamori charm, wooden ema plaque, shimenawa bell rope, folding paper fan, drifting sakura petals",
        "sfx": ["しゃらん", "きらきら", "ぽわぽわ"],
        "scene_en": "secluded vermilion shrine veranda draped in drifting sakura petals, golden lantern dusk",
        "outfit_en": "traditional white kosode and crimson hakama worn loosely off one shoulder with tied obi ribbon",
        "titles": ["宵闇神社の秘密参拝", "巫女姫の禁断ご奉仕"],
        "subtitles": ["TWILIGHT SHRINE RITUAL", "SECRET MAIDEN BLESSING"],
        "bubbles": ["神様には…内緒にしてね♡", "お祓い、もっと近くでするよ？"],
        "notes": ["鈴の音と二人きりの特別な夜詣で♡", "願いが叶う秘密のお守り収録"],
        "badges": ["宵祭特別版", "ご奉仕編"],
    },
    {
        "id": "cafe", "name": "咖啡厅 / 女仆",
        "props": "hand-lettered chalkboard menu, silver serving tray, latte art mug, strawberry cream cake slice, lace doily, silver teaspoon",
        "sfx": ["きらきら", "とろーん", "あまあま"],
        "scene_en": "cozy antique maid cafe corner with warm amber chandelier light and velvet booth seating",
        "outfit_en": "ruffled black-and-white classic maid apron dress with lace headband and thigh-high garter stockings",
        "titles": ["ご主人様だけの裏メニュー", "甘くとろける秘密カフェ"],
        "subtitles": ["MAID CAFE AFTER HOURS", "SWEET SPECIAL MENU"],
        "bubbles": ["おかえりなさいませ、ご主人様♡", "お店が閉まった後の特別メニューですっ"],
        "notes": ["ミルクより甘い二人だけの閉店後♡", "シークレットカフェ特装アルバム"],
        "badges": ["裏メニュー", "閉店後編"],
    },
    {
        "id": "train", "name": "电车 / 末班通勤",
        "props": "hanging white commuter straps, sunlit window glass reflections, magnetic train ticket, station route strip, glowing door chime indicator",
        "sfx": ["ガタンゴトン", "ドキドキ", "ぎゅっ"],
        "scene_en": "dim swaying last commuter train car lit by passing neon city lights through glass windows",
        "outfit_en": "slightly rumpled commuter blouse with unbuttoned collar, pleated skirt, shoulder strap slipping",
        "titles": ["終電車のひみつ密着", "真夜中各駅停車の誘惑"],
        "subtitles": ["MIDNIGHT LAST TRAIN", "SECRET COMMUTER LINE"],
        "bubbles": ["次の駅まで…動かないでっ", "終電だから、誰も見てないよ…"],
        "notes": ["揺れる車内で重なるふたりの吐息♡", "終着駅に着くまで戻れない夜"],
        "badges": ["終電特別号", "車内密着"],
    },
    {
        "id": "magical", "name": "魔法少女 / 奇幻契约",
        "props": "glowing magic circle, transformation tarot cards, star-tipped wand sparkles, floating satin ribbons, crystal brooch",
        "sfx": ["きらきら", "きゅぴーん", "ふわふわ"],
        "scene_en": "enchanted starlit sanctum filled with floating crystal sparkles and pastel magical ribbons",
        "outfit_en": "frilly pastel magical girl battle bodice with crystal chest brooch, starry capelet, satin ribbons",
        "titles": ["秘密変身ラブリーパクト", "魔法少女の甘愛契約"],
        "subtitles": ["MAGICAL SECRET PACT", "STARLIGHT TRANSFORMATION"],
        "bubbles": ["変身解除だけは…見ないでっ！", "この魔法、きみにだけ効いちゃうの♡"],
        "notes": ["星の契約で結ばれたひみつの変身♡", "フルカラー魔法図鑑スペシャル"],
        "badges": ["魔力覚醒", "契約特装版"],
    },
    {
        "id": "school", "name": "校园 / 放课后教室",
        "props": "chalkboard eraser, colored chalk sticks, wooden desk corner, student ID card, notebook binder, venetian blind sunbeams, canvas schoolbag",
        "sfx": ["ドキドキ", "こそっ", "ざわわ"],
        "scene_en": "warm sunset classroom beside wooden desks and glowing venetian blind sunbeams",
        "outfit_en": "tailored academy blazer over crisp ribboned shirt and pleated skirt, tie slightly loosened",
        "titles": ["放課後教室のナイショ補習", "夕暮れ校舎の秘密ノート"],
        "subtitles": ["AFTER SCHOOL SECRET", "SUNSET CLASSROOM DIARY"],
        "bubbles": ["みんな帰ったから…二人きりだね", "チャイム鳴るまで待てないよっ♡"],
        "notes": ["放課後の教室に残された甘い記憶♡", "二人だけの特別補習コレクション"],
        "badges": ["放課後編", "特別補習"],
    },
    {
        "id": "onsen", "name": "温泉 / 秘汤旅馆",
        "props": "hinoki cypress wooden bucket, folded white hand towel, yukata obi sash, bamboo shoji screen, warm steam curls, wooden geta",
        "sfx": ["ぽかぽか", "とろん", "ちゃぷん"],
        "scene_en": "steamy hinoki cypress hot-spring bath and tatami ryokan veranda under warm amber lanterns",
        "outfit_en": "loosely draped floral bath yukata slipped off shoulders or damp white bath towel clinging softly",
        "titles": ["秘湯旅館の湯けむり夜話", "貸切温泉でとろける夜"],
        "subtitles": ["SECRET HOT SPRING", "STEAMY RYOKAN NIGHT"],
        "bubbles": ["のぼせちゃいそう…背中流して♡", "貸切だから、タオル外してもいいよね"],
        "notes": ["湯気の中でほぐれる甘い旅籠の夜♡", "貸切風呂スペシャル撮りおろし"],
        "badges": ["貸切秘湯", "湯けむり編"],
    },
    {
        "id": "beach", "name": "海滩 / 泳装度假",
        "props": "striped beach ball, tinted sunglasses, shaved ice cup, parasol edge, seashells, sunscreen bottle, sparkling water splashes",
        "sfx": ["きらきら", "ぱしゃっ", "わくわく"],
        "scene_en": "sunny tropical turquoise shoreline with sparkling sea foam and white beach parasol shade",
        "outfit_en": "glossy vibrant summer bikini with translucent beach pareo wrap and wet glistening skin",
        "titles": ["真夏のプライベートビーチ", "太陽と水着のサマーデイズ"],
        "subtitles": ["TROPICAL SUMMER KISS", "PRIVATE BEACH VACATION"],
        "bubbles": ["日焼け止め、背中にも塗ってっ♡", "波の音で誰も聞こえないよ？"],
        "notes": ["きらめく砂浜でふたりだけの夏休み♡", "水着満載サマー特別号"],
        "badges": ["夏休み限定", "海辺特装版"],
    },
    {
        "id": "office", "name": "办公室 / 深夜残业OL",
        "props": "lanyard employee ID badge, manila document folder, unbuttoned blouse collar, venetian blinds, thin-framed glasses, takeaway coffee cup, pumps",
        "sfx": ["ドキドキ", "ぎくっ", "しーん"],
        "scene_en": "late-night executive office lit by city skyline window lights and desk lamp reflection",
        "outfit_en": "fitted translucent white office blouse partially unbuttoned, high-waist pencil skirt, black sheer stockings",
        "titles": ["深夜オフィスの密室残業", "先輩OLの秘密査定"],
        "subtitles": ["OVERTIME OFFICE AFFAIR", "MIDNIGHT DESK SECRET"],
        "bubbles": ["定時過ぎたら…ただの女の子だよ？", "資料より先に、私をチェックして♡"],
        "notes": ["誰もいないオフィスで始まる秘密残業♡", "背徳オフィス特装コレクション"],
        "badges": ["深夜残業", "秘書室限定"],
    },
    {
        "id": "stream", "name": "直播间 / 偶像主播",
        "props": "ring-light catchlight, bunny-ear headphones, condenser microphone with pop filter, floating live chat bubbles, heart tip stickers",
        "sfx": ["きらきら", "きゅん", "わいわい"],
        "scene_en": "pastel RGB gaming and streaming bedroom lit by ring light and neon LED accents",
        "outfit_en": "cute oversized off-shoulder streamer hoodie with choker, bunny headphones, garter shorts",
        "titles": ["配信オフ後の秘密ファンサ", "裏チャンネル深夜限定ライブ"],
        "subtitles": ["OFF STREAM FAN SERVICE", "PRIVATE LIVE CHANNEL"],
        "bubbles": ["カメラ止めたから…キミだけの配信♡", "スパチャのお礼、直接あげるねっ"],
        "notes": ["リスナーには絶対内緒の裏配信♡", "限定メンバーシップ秘蔵アーカイブ"],
        "badges": ["裏配信限定", "オフカメラ"],
    },
    {
        "id": "konbini", "name": "便利店 / 深夜打工",
        "props": "barcode scanner, store apron name badge, paper receipt ribbon, glowing drink chiller door, oden paper cup, automatic glass door glare",
        "sfx": ["ピッ", "ドキドキ", "きらきら"],
        "scene_en": "quiet midnight convenience store aisle lit by bright fluorescent cooler lights",
        "outfit_en": "striped convenience store work apron worn open over fitted t-shirt and short skirt",
        "titles": ["深夜コンビニのバックヤード", "夜勤アルバイトの秘密シフト"],
        "subtitles": ["MIDNIGHT KONBINI SHIFT", "BACKROOM NIGHT DUTY"],
        "bubbles": ["いまお客さん来ないから…少しだけ♡", "店長には絶対ナイショだよっ"],
        "notes": ["深夜三時のレジ裏でふたりだけの休憩♡", "夜勤シフト特別収録アルバム"],
        "badges": ["夜勤限定", "裏シフト"],
    },
    {
        "id": "fitting", "name": "更衣室 / 试衣间帘后",
        "props": "parted velvet fitting curtain, full-length dressing mirror, wooden hangers, spare lingerie tags, scattered satin straps, price-free boutique tags",
        "sfx": ["すっ", "ドキドキ", "ぱちっ"],
        "scene_en": "intimate boutique fitting room behind heavy velvet curtains framed by dressing mirrors",
        "outfit_en": "half-tried delicate lace lingerie set with loosened silk straps and slipped cardigan",
        "titles": ["試着室カーテン越しの誘惑", "鏡の前で秘密のファッションショー"],
        "subtitles": ["FITTING ROOM SECRET", "MIRROR TRY ON AFFAIR"],
        "bubbles": ["ねぇ…このサイズ、似合ってる？", "カーテン開けたら誰かに見られちゃう…♡"],
        "notes": ["狭い試着室で息が触れ合う試着タイム♡", "ミラー越し撮りおろし特装版"],
        "badges": ["試着室編", "鏡面密着"],
    },
    {
        "id": "pool", "name": "学校泳池 / 夜间更衣柜",
        "props": "wet poolside tile reflection, fluttering starting block flags, rescue buoy, stainless locker keys, goggles, dripping water droplets",
        "sfx": ["ちゃぷ", "ざぶん", "はぁっ"],
        "scene_en": "glistening twilight indoor pool deck with turquoise water ripples and locker room light",
        "outfit_en": "wet clinging navy competition swimsuit unzipped halfway down the chest with glistening water drops",
        "titles": ["放課後プールの濡れ肌誘惑", "夜間更衣室のひみつ特訓"],
        "subtitles": ["TWILIGHT SWIM CLUB", "LOCKER ROOM SECRET"],
        "bubbles": ["水着が透けちゃってるの…見ないで♡", "更衣室の鍵、しっかり閉めたから"],
        "notes": ["濡れた肌に貼りつくスクール水着の放課後♡", "競泳クラブ秘密特訓集"],
        "badges": ["夜間プール", "特訓記録"],
    },
    {
        "id": "nun", "name": "修道院 / 忏悔室",
        "props": "carved wooden confessional lattice, stained-glass rose halo, rosary beads, flickering tall wax candles, gold chalice, sheer veil lace",
        "sfx": ["しん…", "ドキドキ", "ごくり"],
        "scene_en": "candlelit gothic chapel confessional bathed in warm stained-glass beams",
        "outfit_en": "sheer lace-trimmed black-and-white nun habit with golden rosary and translucent veil",
        "titles": ["懺悔室の禁断シスター", "聖堂で交わす秘密の告白"],
        "subtitles": ["FORBIDDEN CONFESSIONAL", "MIDNIGHT CHAPEL VOW"],
        "bubbles": ["あなたの罪…私が全部赦してあげる♡", "神様の目の前なのに…いけない子ですね"],
        "notes": ["蝋燭の灯りに揺れる禁断の懺悔時間♡", "背徳シスター特装エディション"],
        "badges": ["秘密懺悔", "禁断聖堂"],
    },
    {
        "id": "lovehotel", "name": "情人旅馆 / 霓虹套房",
        "props": "heart-shaped headboard glow, frosted glass shower door, scattered satin pillows, bedside mood dimmer, chilled champagne flutes",
        "sfx": ["んっ…", "とろっ", "どきゅん"],
        "scene_en": "velvet magenta-and-indigo love hotel suite with heart neon accent lights and tousled sheets",
        "outfit_en": "sheer satin slip lingerie with lace garter belt and unfastened silk robe",
        "titles": ["ネオン suite の背徳一夜", "朝まで帰さない秘密ホテル"],
        "subtitles": ["NEON LOVE SUITE", "ALL NIGHT RENDEZVOUS"],
        "bubbles": ["もう終電ないから…朝まで一緒だよ♡", "部屋の明かり、もっと暗くして…"],
        "notes": ["赤いネオンに染まるふたりきりの濃密な夜♡", "スイートルーム完全収録版"],
        "badges": ["朝まで一緒", "スイート限定"],
    },
    {
        "id": "succubus", "name": "魅魔 / 淫纹契约",
        "props": "glowing magenta womb crest markings, obsidian bat wings, heart-tipped tail wrap, floating dark runes, velvet choker bell",
        "sfx": ["ずきゅん", "とろーん", "ぴくっ"],
        "scene_en": "crimson-and-violet demon boudoir filled with floating arcane embers and soft pink mist",
        "outfit_en": "revealing obsidian succubus corset with glowing magenta crest markings, bat wings, heart-tipped tail",
        "titles": ["淫紋サキュバスの甘い罠", "夢魔に捧げる真夜中の精気"],
        "subtitles": ["SUCCUBUS NIGHT PACT", "CRIMSON DREAM TRAP"],
        "bubbles": ["今夜の夢は…逃げられないよ♡", "この紋章が光ったら、もう私のもの♪"],
        "notes": ["甘い囁きと誘惑で堕とされる夢魔の夜♡", "淫紋契約オールカラー特別編"],
        "badges": ["魅魔契約", "淫紋発動"],
    },
    {
        "id": "bondage", "name": "密室拘束 / 丝带调教",
        "props": "glossy crimson satin ribbons, leather collar with D-ring, blindfold mask, brass padlock, mirror frame reflections, scattered rose petals",
        "sfx": ["きゅっ", "びくぅ", "はぁはぁ"],
        "scene_en": "velvet candlelit boudoir with dark rose petals and satin canopy curtains",
        "outfit_en": "glossy crimson satin ribbon restraints tied artistically over black lace lingerie and velvet choker",
        "titles": ["紅いリボンの秘密遊戯", "密室拘束スウィートバインド"],
        "subtitles": ["CRIMSON RIBBON BIND", "SECRET SILK RESTRAINT"],
        "bubbles": ["ほどくのは…まだダメだよっ♡", "視界を隠されたら、余計に感じちゃう…"],
        "notes": ["解けないリボンに絡め取られる甘美な密室♡", "調教フェティッシュ特装盤"],
        "badges": ["秘密遊戯", "リボン拘束"],
    },
    {
        "id": "tentacle", "name": "异界触手 / 秘境圣坛",
        "props": "translucent bioluminescent tentacles, ancient stone altar vines, glowing slime droplets, cracked magical crystal shards, mist wisps",
        "sfx": ["ぬるっ", "にゅるっ", "あぁっ"],
        "scene_en": "bioluminescent subterranean crystal sanctuary bathed in cyan-violet mist",
        "outfit_en": "torn enchanted adventurer tunic entangled in glistening translucent vine-like tentacles",
        "titles": ["異界聖壇の絡みつく罠", "青白い触手と秘境の巫女"],
        "subtitles": ["ALTAR TENTACLE TRAP", "ABYSSAL CRYSTAL SANCTUM"],
        "bubbles": ["やだっ…ぬるぬる巻き付いてくる…！", "魔法が効かないなんて…あぁっ♡"],
        "notes": ["聖壇の奥で絡め取られる禁断の異界記録♡", "発光触手スペシャル特集号"],
        "badges": ["異界秘境", "触手捕獲"],
    },
    {
        "id": "gym", "name": "健身房 / 瑜伽私教",
        "props": "rolled yoga mat, water shaker bottle, wall-to-wall studio mirror, sweat towel, wireless earbuds, glistening workout skin droplets",
        "sfx": ["すーっ", "はぁっ", "ぴたっ"],
        "scene_en": "sunlit boutique fitness studio with wall mirrors and hardwood yoga floor",
        "outfit_en": "form-fitting cropped sports bra and high-stretch yoga leggings glistening with light sweat",
        "titles": ["秘密スタジオの密着ストレッチ", "トレーナーと二人きりの個人レッスン"],
        "subtitles": ["PRIVATE YOGA LESSON", "AFTER HOURS STUDIO"],
        "bubbles": ["トレーナーさん…そこ触るの反則♡", "閉店後の個人レッスン、厳しくしてね？"],
        "notes": ["汗ばむ素肌で密着する夜の個人レッスン♡", "ボディライン特化フルカラー版"],
        "badges": ["個人レッスン", "密着指導"],
    },
    {
        "id": "library", "name": "旧书馆 / 禁止角落",
        "props": "towering mahogany bookshelves, brass reading lamp, vintage hardcover books, ladder rungs, sunlit dust motes, hush index finger",
        "sfx": ["しーっ", "ぱさっ", "ドキドキ"],
        "scene_en": "secluded mahogany archive corner illuminated by warm brass desk lamps and window sunbeams",
        "outfit_en": "cozy knitted cardigan slipped off shoulders over pleated plaid skirt and thin-rimmed reading glasses",
        "titles": ["旧書庫の禁じられた囁き", "司書さんと秘密の閲覧室"],
        "subtitles": ["FORBIDDEN ARCHIVE", "QUIET LIBRARY SECRET"],
        "bubbles": ["しーっ…本棚の陰だから声出しちゃダメ♡", "この禁書、キミだけに読んであげる"],
        "notes": ["静まり返った書庫で交わす秘密の合図♡", "図書委員ヒミツ日誌特別編"],
        "badges": ["閲覧禁止", "図書室編"],
    },
    {
        "id": "cyber", "name": "赛博霓虹 / 义体诊所",
        "props": "holographic UI telemetry arcs, neon rain-streaked glass, glowing cyan/magenta cables, chrome visor, futuristic barcode decals",
        "sfx": ["ビビッ", "きらっ", "じりじり"],
        "scene_en": "neon cybernetic clinic lab overlooking rain-streaked futuristic metropolis lights",
        "outfit_en": "sleek translucent holographic bodysuit with neon glowing seams and chrome tech collar",
        "titles": ["電脳ネオン義体メンテナンス", "深夜ラボの秘密チューニング"],
        "subtitles": ["CYBER CLINIC OVERRIDE", "NEON BODY MAINTENANCE"],
        "bubbles": ["感度パッチ…上げすぎちゃったかも♡", "エラー出ちゃうから、優しくメンテしてっ"],
        "notes": ["ネオンの雨に濡れる電脳夜市の秘密記録♡", "近未来サイバー特装コレクション"],
        "badges": ["電脳調整", "機密パッチ"],
    },
    {
        "id": "gothic", "name": "哥特古堡 / 吸血鬼夜宴",
        "props": "silver filigree candelabra, crimson velvet drapes, gothic arched stained glass, spilled ruby wine glass, antique pocket watch, black lace",
        "sfx": ["ぞくっ", "じゅる", "しずか"],
        "scene_en": "moonlit gothic manor salon with crimson velvet drapes and flickering silver candelabras",
        "outfit_en": "ornate crimson-and-black gothic lace corset dress with off-shoulder velvet sleeves and choker",
        "titles": ["紅月城の吸血姫ディナー", "真夜中のゴシック夜宴"],
        "subtitles": ["CRIMSON VAMPIRE FEAST", "MIDNIGHT GOTHIC MANOR"],
        "bubbles": ["今夜の血は…特別に甘そうだね♡", "首筋、逃がさないから覚悟して？"],
        "notes": ["紅い月の下で捧げる永遠の甘い契り♡", "ゴシックロマンス豪華特装版"],
        "badges": ["紅月夜宴", "吸血姫編"],
    },
    {
        "id": "idol_backstage", "name": "偶像后台 / 化妆间",
        "props": "bulb-framed vanity mirror, scattered lipstick and lipgloss, sparkling stage costume hanger, backstage pass lanyard, ribbon hairpins",
        "sfx": ["きらきら", "どきっ", "きゃっ"],
        "scene_en": "warm star-studded backstage dressing room glowing with vanity mirror bulbs and satin curtains",
        "outfit_en": "sparkling idol stage bustier and ruffled miniskirt unfastened halfway before the encore",
        "titles": ["ステージ裏の秘密アンコール", "アイドル控室プライベート"],
        "subtitles": ["BACKSTAGE ENCORE", "SECRET IDOL DRESSING ROOM"],
        "bubbles": ["次の出番まであと五分…内緒だよ♡", "プロデューサーさんだけの特別ライブっ"],
        "notes": ["ファンの前では見せない楽屋裏の素顔♡", "アイドル極秘バックステージ号"],
        "badges": ["楽屋限定", "裏アンコール"],
    },
    {
        "id": "bunny_casino", "name": "兔女郎 / VIP 牌桌",
        "props": "green felt card table, glossy poker chips, highball cocktail glass, satin bunny ears, cufflinks, spotlight chandelier sparkle",
        "sfx": ["ちゃりん", "きらっ", "うふふ"],
        "scene_en": "exclusive VIP casino lounge with emerald felt card tables and warm golden chandelier gleam",
        "outfit_en": "glossy black satin bunny-girl corset leotard with white bunny tail, cuffs, sheer fishnet tights",
        "titles": ["VIPルームのバニー勝負", "深夜カジノのオールイン誘惑"],
        "subtitles": ["VIP BUNNY LOUNGE", "ALL IN MIDNIGHT BET"],
        "bubbles": ["勝ったら…今夜の賞品は私ですよ♡", "ポーカーフェイスが崩れてますね♪"],
        "notes": ["チップより熱いVIPルームの秘密勝負♡", "バニーディーラー特装コレクション"],
        "badges": ["VIP専用", "深夜大勝負"],
    },
    {
        "id": "qipao", "name": "中华风 / 夜上海旗袍馆",
        "props": "red silk paper lanterns, carved sandalwood folding fan, celadon tea set, embroidered peony silk curtain, ornate hairpin",
        "sfx": ["しゃらん", "ふわり", "うっとり"],
        "scene_en": "ornate vintage crimson lantern tea parlor framed by carved lattice screens and silk drapes",
        "outfit_en": "high-slit embroidered silk qipao dress with unbuttoned mandarin collar and ornate hairpins",
        "titles": ["夜上海チャイナドレスの秘室", "紅灯籠に揺れる蘭の誘惑"],
        "subtitles": ["MIDNIGHT SILK PARLOR", "CRIMSON QIPAO SECRET"],
        "bubbles": ["お茶が冷める前に…お傍へどうぞ♡", "スリットの奥まで気になりますか？"],
        "notes": ["紅い提灯に照らされる妖艶な夜のチャイナ館♡", "東洋浪漫スペシャル特装号"],
        "badges": ["夜宴限定", "旗袍特装"],
    },
    {
        "id": "rainy_room", "name": "梅雨窗边 / 合租卧室",
        "props": "raindrop-streaked windowpane, damp laundry towel, shared bedside lamp, tangled bedsheet folds, steamy mug, soft overcast blue light",
        "sfx": ["しとしと", "ぎゅっ", "ぽつり"],
        "scene_en": "quiet rainy-afternoon shared apartment bedroom lit by overcast window light and warm bedside lamp",
        "outfit_en": "oversized damp knit sweater slipped off one shoulder paired with soft cotton lounge shorts",
        "titles": ["梅雨入りアパートの二人部屋", "雨音に溶ける午後の微熱"],
        "subtitles": ["RAINY AFTERNOON ROOM", "SHARED APARTMENT HEAT"],
        "bubbles": ["雨やまないね…このままベッド居よう♡", "濡れた服、拭いてくれる？"],
        "notes": ["しとしと降る雨の午後、距離がゼロになる瞬間♡", "インドア恋人日記スペシャル"],
        "badges": ["梅雨限定", "同棲日記"],
    },
    {
        "id": "kitchen", "name": "清晨厨房 / 裸体围裙",
        "props": "frilly white kitchen apron strings, sunlit marble counter, ceramic coffee pot, whisk and cream bowl, spilled milk droplets",
        "sfx": ["とろっ", "ぽたっ", "えへへ"],
        "scene_en": "sunlit morning domestic kitchen counter bathed in golden breakfast sunlight",
        "outfit_en": "frilly pure-white kitchen apron tied loosely over bare shoulders with morning messy hair",
        "titles": ["朝ごはんより先に私？", "モーニングエプロンの甘愛タイム"],
        "subtitles": ["MORNING NAKED APRON", "SWEET BREAKFAST KISS"],
        "bubbles": ["おはよう♡ ごはんより私にする？", "クリーム、ほっぺについちゃった♪"],
        "notes": ["朝の光が差し込む甘いキッチン新婚気分♡", "裸エプロン特集モーニング版"],
        "badges": ["朝限定", "新婚気分"],
    },
    {
        "id": "atelier", "name": "画室 / 私人人体模特",
        "props": "wooden easel, oil paint palette and brushes, draped silk studio sheet, tall skylight beam, stacked framed canvases",
        "sfx": ["さっ", "ドキドキ", "じっ…"],
        "scene_en": "sun-drenched artist loft studio with wooden easels, tall skylight beams, and draped white sheets",
        "outfit_en": "loosely draped sheer white artist sheet slipping off one shoulder in warm studio skylight",
        "titles": ["秘密アトリエの専属モデル", "キャンバスの向こうの熱視線"],
        "subtitles": ["PRIVATE STUDIO MUSE", "SKYLIGHT MODEL SESSION"],
        "bubbles": ["ねぇ…もっと近くでデッサンする？", "その目線、描くより熱くない？♡"],
        "notes": ["絵筆よりも熱い視線交わる秘密の画室♡", "専属ミューズ特装アートブック"],
        "badges": ["アトリエ編", "専属モデル"],
    },
    {
        "id": "stage_bath", "name": "泡泡浴 / 玻璃花洒",
        "props": "iridescent soap bubbles, steamy glass shower enclosure, cascading warm droplets, bath sponge, pastel tiled wall sheen",
        "sfx": ["あわあわ", "じゅわっ", "とろん"],
        "scene_en": "steamy pastel tiled luxury bathroom with iridescent soap bubbles and glass shower mist",
        "outfit_en": "iridescent white soap foam and warm water droplets clinging softly to glistening bare skin",
        "titles": ["あわあわ秘密のシャワールーム", "ガラス越しのとろける泡タイム"],
        "subtitles": ["BUBBLE SHOWER TIME", "STEAMY GLASS BATH"],
        "bubbles": ["泡だらけになっちゃった…洗って♡", "ガラスが曇って誰にも見えないよ♪"],
        "notes": ["甘い香りの泡に包まれる秘密のバスタイム♡", "フル泡スペシャル撮りおろし"],
        "badges": ["泡タイム", "浴室密着"],
    },
]

BRAINSTORM_MATRIX = {
    "worlds": [
        {"tier": "sfw", "cn": "现代都市雨夜便利店檐下", "en": "under the glowing awning of a quiet urban convenience store in rain"},
        {"tier": "sfw", "cn": "放学后夕阳斜照的空教室", "en": "inside an empty sunlit classroom after school during late afternoon"},
        {"tier": "sfw", "cn": "清晨靠窗的通勤电车车厢", "en": "inside a quiet morning commuter train carriage beside the wide window"},
        {"tier": "sfw", "cn": "花香弥漫的玻璃温室花房", "en": "inside a sunlit glasshouse conservatory filled with blooming botanicals"},
        {"tier": "sfw", "cn": "和风神社灯笼亮起的石阶廊檐", "en": "along the wooden veranda and stone steps of a traditional shrine lined with lanterns"},
        {"tier": "sfw", "cn": "复古欧式庄园的拱形长廊茶室", "en": "in an arched sunlit gallery tearoom of a vintage European manor"},
        {"tier": "sfw", "cn": "挂满霓虹的摄影棚试衣镜前", "en": "in front of a tall dressing mirror inside a cozy studio lit by soft neon"},
        {"tier": "ecchi", "cn": "拉上百叶窗的午后更衣室全身镜前", "en": "in front of a full-length mirror inside a sunlit afternoon fitting room with drawn venetian blinds"},
        {"tier": "ecchi", "cn": "微风吹动白纱帘的清晨凌乱卧室", "en": "on an unmade morning bed beside sheer white curtains swaying in the breeze"},
        {"tier": "ecchi", "cn": "水汽氤氲的木质露天私汤廊檐", "en": "beside a steaming cypress private hot-spring bath framed by wet cedar boards"},
        {"tier": "ecchi", "cn": "下班后空无一人的玻璃幕墙办公室", "en": "inside an empty glass-walled high-rise office at dusk beside a wide desk"},
        {"tier": "nsfw", "subs": ["solo", "venue", "couple"], "cn": "暖红与冷青霓虹交错的私密套房床榻", "en": "across rumpled satin sheets inside a private suite washed in soft crimson and cool cyan neon"},
        {"tier": "nsfw", "subs": ["solo", "bondage", "couple"], "cn": "只剩一盏落地灯的深夜卧室镜墙旁", "en": "beside a tall wall mirror in a dimly lit late-night bedroom illuminated by a single warm floor lamp"},
        {"tier": "nsfw", "subs": ["solo", "venue", "fantasy"], "cn": "雾气弥漫、水面泛着灯光的温泉浴池边", "en": "at the tiled rim of a misty indoor hot-spring bath reflecting warm amber lanterns"},
        {"tier": "nsfw", "subs": ["venue", "bondage", "fetish"], "cn": "拉上白帘的午后学校保健室病床", "en": "on a crisp white-sheeted infirmary bed enclosed by drawn privacy curtains in warm afternoon sun"},
        {"tier": "nsfw", "subs": ["venue", "fetish", "couple"], "cn": "深夜空无一人的末班电车厢座椅", "en": "along empty plush seats inside a quiet late-night commuter train carriage bathed in overhead fluorescents"},
        {"tier": "nsfw", "subs": ["solo", "venue"], "cn": "水珠顺着透明玻璃门滑落的淋浴间内", "en": "inside a steamy glass-walled shower stall with water droplets running down the clear pane"},
        {"tier": "nsfw", "subs": ["venue", "bondage", "fetish"], "cn": "铺着暗纹榻榻米与木格障子门的和室", "en": "on woven tatami mats inside a traditional Japanese room enclosed by warm wood shoji screens"},
        {"tier": "nsfw", "subs": ["venue", "couple"], "cn": "俯瞰都市霓虹夜色的高层露天阳台栏杆旁", "en": "against the dark railing of a high-rise balcony overlooking blurred city neon lights at midnight"},
        {"tier": "nsfw", "subs": ["venue", "bondage", "fetish"], "cn": "环形补光灯微微亮起的深夜直播间软椅", "en": "on a plush studio chair inside a dim late-night streaming room lit by a soft circular ring light"},
        {"tier": "nsfw", "subs": ["venue", "fetish"], "cn": "空无一人的健身房更衣室木制长凳", "en": "on a narrow wooden locker-room bench flanked by tall metal lockers under cool overhead light"},
        {"tier": "nsfw", "subs": ["venue", "fetish"], "cn": "百叶窗半掩的深夜诊室白色检查台", "en": "on a white leather examination table inside a quiet clinic office with half-closed blinds"},
        {"tier": "nsfw", "subs": ["venue", "couple"], "cn": "停在深夜霓虹雨街边的私家车后座", "en": "across the leather backseat of a parked sedan at night with rain streaks and blurred neon outside the window"},
        {"tier": "nsfw", "subs": ["venue", "fetish"], "cn": "下班后昏暗的办公室红木大班桌面上", "en": "atop a polished mahogany executive desk inside a dim after-hours high-rise office overlooking city lights"},
        {"tier": "nsfw", "subs": ["venue", "fetish", "couple"], "cn": "烛光摇曳的复古教堂木质忏悔室与长椅", "en": "inside a quiet candlelit stone chapel beside carved wooden pews and stained-glass shadows"},
        {"tier": "nsfw", "subs": ["venue", "solo", "couple"], "cn": "夜晚波光粼粼的无人露天私人泳池浅水区", "en": "at the illuminated shallow steps of a secluded outdoor swimming pool under cool moonlight"},
        {"tier": "nsfw", "subs": ["venue", "fantasy", "bondage"], "cn": "泛着紫蓝荧光的奇幻地下神殿魔法阵中央", "en": "at the center of a glowing violet-blue arcane summoning circle carved into dark stone temple tiles"},
        {"tier": "nsfw", "subs": ["venue", "fetish"], "cn": "拉开布帘的商场狭小试衣间三面镜前", "en": "inside a compact boutique fitting room framed by bright vanity bulbs and three-way mirrors"},
        {"tier": "nsfw", "subs": ["venue", "couple"], "cn": "深夜关灯后只剩屏幕微光的空电影院后排座椅", "en": "across plush velvet seats in the back row of a dark empty cinema lit by soft screen glow"},
    ],
    "identities": [
        {"tier": "sfw", "cn": "娇小猫耳少女（双色挑染）", "en": "slender adult woman in her twenties with subtle cat ears and dual-tone hair tips"},
        {"tier": "sfw", "cn": "长耳精灵占星师", "en": "graceful long-eared adult elf astrologer in flowing layered robes"},
        {"tier": "sfw", "cn": "系着白色围裙的甜品师", "en": "youthful adult pastry chef woman wearing a crisp white apron dusted with flour"},
        {"tier": "sfw", "cn": "穿着蓬松女仆装试衣的现代女孩", "en": "modern adult woman in her twenties trying on a ruffled maid dress in front of a mirror"},
        {"tier": "sfw", "cn": "红白巫女服神社神官", "en": "composed adult shrine maiden wearing traditional white kosode and vermilion hakama"},
        {"tier": "sfw", "cn": "小恶魔翅膀与尖尾的俏皮女性", "en": "playful petite adult demon woman with small dark bat wings and heart-tipped tail"},
        {"tier": "ecchi", "cn": "白衬衫湿透贴肤的微醺 OL（成年女性）", "en": "adult office woman in her twenties wearing a rain-dampened semi-sheer white blouse already unbuttoned at the collar, black pencil skirt and garter stockings"},
        {"tier": "ecchi", "cn": "刚出浴只裹着松散白浴巾的丰满美人", "en": "curvy adult woman in her twenties freshly out of the bath, loose white bath towel slipping off one shoulder showing wet collarbones and cleavage"},
        {"tier": "ecchi", "cn": "黑丝兔女郎试衣造型（露背高叉）", "en": "slender adult woman in her twenties wearing a glossy black bunny-girl bodysuit with sheer black pantyhose and white cuffs"},
        {"tier": "ecchi", "cn": "仅穿宽大男友风白衬衫的慵懒居家美女", "en": "adult woman in her twenties wearing only an oversized unbuttoned white dress shirt with hem already pushed up to mid-thigh, bare legs"},
        {"tier": "nsfw", "subs": ["solo", "venue"], "cn": "全裸披着半褪透视薄纱睡袍的丰满成年女性", "en": "All characters are adult women in their twenties, voluptuous build, large natural breasts with visible pink nipples, completely nude beneath an open sheer lace negligee draped off her elbows"},
        {"tier": "nsfw", "subs": ["solo"], "cn": "娇小纤细、只挂着吊带白丝的成年女性", "en": "All characters are adult women in their twenties, petite slender build, small perky breasts with erect nipples, bare-skinned except for sheer white thigh-high stockings and garter belt"},
        {"tier": "nsfw", "subs": ["solo", "venue", "fetish"], "cn": "黑丝开档、衬衫与裙摆半褪的冷艳职场 OL（成年女性）", "en": "All characters are adult women in their twenties, cool-toned office beauty wearing glasses, unbuttoned white blouse wide open exposing bare breasts, pleated skirt lifted above waist, crotchless black pantyhose and heels"},
        {"tier": "nsfw", "subs": ["solo", "venue", "fetish"], "cn": "解开女仆装/巫女服上襟、胸腹全裸的魅惑女性", "en": "All characters are adult women in their twenties, maid headband and ruffled collar remaining while her bodice is already unlaced wide open, bare breasts, bare waist, and exposed lower body"},
        {"tier": "nsfw", "subs": ["bondage"], "cn": "戴着皮质项圈与金属锁扣、浑身被红绳交错勒紧的成年女性", "en": "All characters are adult women in their twenties, slender hourglass figure, wearing a black leather collar with silver O-ring, crimson shibari rope harness tightly crisscrossing her bare breasts and waist leaving faint indentations in her skin"},
        {"tier": "nsfw", "subs": ["bondage", "solo"], "cn": "蒙着黑色蕾丝眼罩、仅穿黑色绑带内衣的银发御姐", "en": "All characters are adult women in their twenties, tall alluring woman with long silver hair, blindfolded by sheer black lace, strappy open-cup lingerie exposing bare breasts and bare hips"},
        {"tier": "nsfw", "subs": ["venue", "solo", "fetish"], "cn": "敞开白大褂、里面只穿蕾丝吊袜带和半褪内裤的女医生", "en": "All characters are adult women in their twenties, mature alluring clinic doctor wearing an open white lab coat over bare skin, exposed breasts, lace garter belt and sheer stockings"},
        {"tier": "nsfw", "subs": ["venue", "solo", "fetish"], "cn": "脱下半边运动拉链外套、胸口汗湿反光的成年健身系美女", "en": "All characters are adult women in their twenties, toned athletic figure with glistening sweat sheen, zipped track jacket hanging open off bare shoulders exposing bare breasts and firm midriff, tight shorts pulled down past one thigh"},
        {"tier": "nsfw", "subs": ["fetish", "venue"], "cn": "穿黑色高开叉修女服（胸口与下摆已大开）的圣洁反差修女", "en": "All characters are adult women in their twenties, serene nun wearing a black-and-white veil and habit whose front bodice is already parted wide open exposing her bare breasts, high-cut skirt lifted to reveal sheer black thigh-high stockings and bare pussy"},
        {"tier": "nsfw", "subs": ["fetish", "bondage"], "cn": "穿反光紧身黑漆皮乳胶衣（胸胯开洞拉链拉开）的高挑御姐", "en": "All characters are adult women in their twenties, tall curvy woman wearing a glossy skin-tight black latex catsuit with front zipper already pulled down wide and crotch opening unzipped, bare breasts and bare skin gleaming against shiny black latex"},
        {"tier": "nsfw", "subs": ["fetish", "solo"], "cn": "穿超高叉黑丝旗袍（盘扣解开、旗袍下摆撩到腰际）的东方美人", "en": "All characters are adult women in their twenties, graceful woman wearing an embroidered silk cheongsam with collar frogs already undone exposing bare breasts and high side slits revealing crotchless fishnet stockings"},
        {"tier": "nsfw", "subs": ["fetish", "venue"], "cn": "湿透半透明白色死库水/竞泳连体泳衣（肩带滑落、胸口半露）", "en": "All characters are adult women in their twenties, wearing a water-soaked translucent white competition swimsuit with shoulder straps already slipped off her arms, wet fabric clinging tightly over erect nipples and bare hips"},
        {"tier": "nsfw", "subs": ["fantasy", "solo", "bondage"], "cn": "生着漆黑蝠翼、心形细尾与小腹发光粉紫淫纹的成年魅魔", "en": "All characters are adult women in their twenties, alluring adult succubus with curved dark horns, sleek bat wings, heart-tipped tail, and a glowing magenta womb tattoo above her bare pussy, nude save for thigh-high lace stockings"},
        {"tier": "nsfw", "subs": ["fantasy", "solo"], "cn": "银白长耳、仅穿破碎轻纱半身裙的森之成年精灵", "en": "All characters are adult women in their twenties, pointed-ear adult high elf with long silver-blonde hair, bare breasts with glowing skin and gossamer sheer wrap already slipped around her waist"},
        {"tier": "nsfw", "subs": ["fantasy", "venue"], "cn": "摇曳多条蓬松狐尾、红色和服宽大松垮滑落双肩的成年狐娘", "en": "All characters are adult women in their twenties, adult kitsune woman with fluffy fox ears and multiple sweeping tails, crimson kimono already slipped off both shoulders exposing her bare breasts and slender waist"},
        {"tier": "nsfw", "subs": ["couple"], "cn": "双人成年女性组合（高挑黑发御姐 × 娇小粉发美人，互不串色）", "en": "All characters are adult women in their twenties, two distinct consenting adult women together: one tall black-haired woman in sheer black lace and, in sharp contrast, one petite pastel-pink-haired woman in white silk stockings"},
        {"tier": "nsfw", "subs": ["couple", "venue"], "cn": "第一人称视角（POV）：面朝观者的魅惑成年女性（单人近距离互动）", "en": "All characters are adult women in their twenties, intimate first-person POV facing an unseen partner directly behind the camera, adult woman with flushed face, bare breasts and parted lips"},
    ],
    "actions": [
        {"tier": "sfw", "cn": "提着裙摆转过半身回头浅笑，发梢被侧风扬起", "en": "turning back over one shoulder while lifting her skirt hem, hair strands swept sideways by the breeze"},
        {"tier": "sfw", "cn": "趴在窗台双肘托腮，脚尖离地轻晃，眼神带着慵懒好奇", "en": "leaning elbows on the sunlit sill with chin resting in both palms, feet lifted slightly off the floor, glancing curiously toward the viewer"},
        {"tier": "sfw", "cn": "站在花丛旁伸出一只手去接飘落的花瓣，另一手自然扶住袖口", "en": "reaching one open hand forward to catch falling petals while her other hand gathers her sleeve cuff"},
        {"tier": "sfw", "cn": "端着冒热气的茶盏凑近镜头，另一手俏皮地竖起食指比出嘘声", "en": "holding a steaming ceramic teacup close with one hand while raising her other index finger near her lips in a playful hush gesture"},
        {"tier": "ecchi", "cn": "单手把宽松衣领下拉露出锁骨与肩带，眼神迷离回头斜睨镜头", "en": "already pulling one shoulder of her loose collar aside to bare her collarbone and bra strap, looking back over her shoulder with flushed cheeks and a teasing half-smile"},
        {"tier": "ecchi", "cn": "跪坐床边微倾上身，裙摆已掀起露出大腿根部与蕾丝袜边", "en": "kneeling on the mattress leaning slightly forward with skirt hem already lifted to reveal her upper thighs and lace stocking tops, one hand resting on the sheet"},
        {"tier": "ecchi", "cn": "背靠镜面或玻璃微仰起头，双指轻含在微张的湿润唇边", "en": "leaning her back softly against the glass with head tilted slightly up, two fingertips brushing her parted glossy lips and breath misting nearby"},
        {"tier": "nsfw", "subs": ["solo"], "cn": "双腿大张仰躺或斜倚，一只手轻扶腰侧另一手贴在大腿内侧，脸颊潮红喘息", "en": "reclining back with thighs spread wide open exposing her bare pussy glistening with moisture, one hand pressing against her inner thigh and the other gripping the sheet, flushed cheeks, half-lidded eyes and parted lips"},
        {"tier": "nsfw", "subs": ["solo", "venue"], "cn": "M字开腿跨坐跪姿、上身前倾挤压乳沟，双手撑在前方支撑身体", "en": "kneeling in an M-shaped spread-leg straddle leaning forward so her bare breasts hang heavily toward the viewer, both palms pressed flat onto the cushion ahead for support, flustered teasing gaze"},
        {"tier": "nsfw", "subs": ["solo", "venue"], "cn": "背向镜头俯身翘臀、回头魅惑眼神直视观者，双膝跪在软垫上", "en": "on all fours arching her lower back with her bare ass and exposed pussy lifted toward the viewer, glancing back over one shoulder with dilated pupils and a wicked wink"},
        {"tier": "nsfw", "subs": ["solo", "venue"], "cn": "贴近玻璃窗或淋浴玻璃高抬一腿形成对角拉伸，胸口微喘、汗珠滑落锁骨", "en": "standing pressed against the glass pane with one bare leg lifted high against it, glistening sweat beads and water droplets tracing her collarbones and bare breasts, looking intensely at the viewer"},
        {"tier": "nsfw", "subs": ["solo", "fetish"], "cn": "仰卧伸出一只高跟丝袜玉足贴近前景镜头，另一腿微曲露出腿间春光", "en": "reclining on her back extending one stockinged high-heel foot close toward the foreground lens while the other leg bends wide open revealing her bare thighs and glistening pussy, teasing smirk"},
        {"tier": "nsfw", "subs": ["solo", "fetish"], "cn": "俯身双乳压紧贴在透明玻璃面上微微变形，双手掌心按在玻璃两侧，吐舌挑逗", "en": "leaning forward pressing her bare breasts flat against a clear glass pane so they squash gently against the surface, both open palms pressed against the glass beside her shoulders, playful tongue-out smirk"},
        {"tier": "nsfw", "subs": ["bondage"], "cn": "双手被丝带或细绳反剪束缚在背后，跪坐挺胸微仰头喘息", "en": "kneeling upright with both wrists bound behind her back by satin ribbons, chest arched forward presenting her rope-framed bare breasts, head tilted back in breathless arousal with flushed cheeks"},
        {"tier": "nsfw", "subs": ["bondage"], "cn": "侧躺单手握住振动道具压在股间，另一手抓紧枕角，脚趾因快感蜷缩", "en": "lying on her side with her right hand holding a sleek glass toy pressed firmly between her spread thighs—palm turned inward toward her body, thumb along the near shaft and fingertips curled on the far side—left hand clutching the pillow, toes curled in pleasure"},
        {"tier": "nsfw", "subs": ["bondage", "venue"], "cn": "双膝跪地戴着项圈被牵引带拉向镜前，嘴角挂着挑逗笑意抬头仰望镜头", "en": "kneeling low on the floor wearing a collar with a taut leather leash trailing forward out of frame, looking upward into the lens with a submissive yet teasing half-smile, bare shoulders glistening"},
        {"tier": "nsfw", "subs": ["bondage", "solo"], "cn": "双腕被高悬吊起呈站立拉直姿态，发丝垂落胸前，嘴角溢出微弱银丝与喘息", "en": "standing on tiptoes with both wrists suspended overhead by soft crimson silk cords, torso arched forward exposing rope-bound bare breasts and trembling thighs, flushed face with half-lidded eyes and thin saliva strand at parted lips"},
        {"tier": "nsfw", "subs": ["fantasy", "bondage"], "cn": "多条半透明魔幻触手缠绕双腿与腰际托起悬空，胸口潮红、嘴角微张娇喘", "en": "lifted cleanly off the floor in mid-air wrapped by glossy translucent fantasy tentacles coiling gently around her waist, thighs, and wrists while exposing her bare breasts and pussy, flushed breathless expression"},
        {"tier": "nsfw", "subs": ["fantasy"], "cn": "魅魔尾尖轻缠自己大腿内侧、双翼展开遮住半边背景，仰头媚眼如丝", "en": "sitting with legs parted while her sleek heart-tipped tail coils playfully around her own inner thigh, dark wings spread wide behind her shoulders, gazing seductively with glowing eyes"},
        {"tier": "nsfw", "subs": ["couple"], "cn": "双女主百合：黑发女子从背后环抱粉发女子的腰与胸，双颊贴近耳畔轻吻", "en": "intimate yuri embrace where the taller woman stands behind hugging the petite woman's bare waist and cradling her bare breasts with both hands, lips brushing her flushed ear while both look breathlessly parted"},
        {"tier": "nsfw", "subs": ["couple"], "cn": "第一人称 POV 骑乘位：她跨坐在下方观者腰际，双手撑在胸口前倾摇曳，表情迷离", "en": "first-person POV looking up at her straddling across the viewer's lap in cowgirl position, both palms resting on the viewer's chest for balance, bare breasts bouncing forward and hips lowered, flushed ahegao-adjacent ecstatic gaze"},
        {"tier": "nsfw", "subs": ["couple", "fetish"], "cn": "第一人称 POV 仰视视角：她跪在正前方仰望镜头，双手合拢轻托起双乳献给观者", "en": "first-person POV looking slightly downward at her kneeling closely between the viewer's knees, both hands cupping and pressing her bare breasts together upward while her parted lips and wet tongue gaze up affectionately"},
        {"tier": "nsfw", "subs": ["couple", "venue"], "cn": "站在全身镜前背对镜面，伴侣的手臂从侧后方扶住她的腰胯，她捂嘴强忍声息", "en": "standing pressed against a tall mirror with a partner's hands gripping her bare hips from behind, one of her own hands covering her flushed mouth to stifle a gasp while her other hand braces flat against the mirror glass"},
        {"tier": "nsfw", "subs": ["couple"], "hetero": True, "cn": "一男一女骑乘亲密交互：她跨坐在他大腿上方前倾拥吻、双手抵在他肩头喘息，他扶住她纤腰仰望", "en": "1girl, 1boy, hetero couple, intimate cowgirl embrace as she straddles across the seated man's lap leaning forward with bare breasts pressed near his chest and hands braced on his shoulders, while the man grips her bare waist tightly looking up in flushed arousal"},
        {"tier": "nsfw", "subs": ["couple", "venue"], "hetero": True, "cn": "一男一女从背后紧贴交互：男子站在她身后单臂环腰、另一手轻抬她下巴回头索吻，双人肌肤紧密相贴", "en": "1girl, 1boy, hetero couple pressed skin-to-skin from behind as the man stands closely behind her wrapping one arm tightly around her bare waist and tilting her chin back with his other hand for a breathless wet kiss, her back arched softly against his chest"},
    ],
    "cameras": [
        {"cn": "叙事三分景深（胸口平视、两米外、左侧三分线，右侧留空墙/远景）", "en": "eye-level medium shot two metres away, subject positioned on the left third while the right third holds open uncrowded space, out-of-focus foreground doorway edge framing the corner"},
        {"cn": "戏剧仰拍张力（贴近腰膝高度低仰拍、前景虚化元素遮挡左下角）", "en": "low-angle shot from waist height looking slightly upward, subject occupying the right third, out-of-focus foreground prop softly blurring the lower-left corner"},
        {"cn": "亲密氛围特写（1.2米近景、极浅景深从睫毛到锁骨/胸口锐利、肩后渐虚）", "en": "close-up upper-body shot from just over an arm's reach away, sharp focus from eyelashes to collarbone and chest while background melts into soft blur"},
        {"cn": "略俯 15° 窥视构图（前上方略俯视、前景门框/窗帘边缘虚化框景）", "en": "slightly high-angle shot tipped fifteen degrees downward, framed through an out-of-focus foreground curtain or rail"},
    ],
    "lightings": [
        {"tier": "sfw", "cn": "黄金时刻低角度逆光（暖金轮廓光勾亮发丝，阴影落在暗面）", "en": "late-afternoon golden hour backlighting from the left window, warm amber rim light tracing her hair strands while the fill side falls three stops darker"},
        {"tier": "sfw", "cn": "树荫斑驳日光（明快日光穿叶洒在肩颊，暗处保持透亮冷青调）", "en": "crisp daylight dappled through overhead leaves onto her cheek and shoulder, shadows staying cool blue-grey with clear tonal separation"},
        {"tier": "ecchi", "cn": "百叶窗条纹光影（午后暖阳穿过百叶窗切在身体与肌肤上）", "en": "warm afternoon sunlight sliced through venetian blinds casting crisp stripes of light and shade across her bare skin and fabric folds"},
        {"tier": "ecchi", "cn": "雨夜冷暖双色碰撞（窗外冷青霓虹反光 + 室内侧方暖黄台灯）", "en": "cool cyan rain-slicked reflections from outside contrasting with warm tungsten lamp light falling from the right, keeping deep neutral shadow along the middle"},
        {"tier": "nsfw", "subs": ["solo", "bondage", "venue", "couple", "fetish", "fantasy"], "cn": "私密暖红床头灯 + 皮肤湿润高光（暗部压深，高光落在锁骨与胸腿油润光泽）", "en": "warm low bedside amber-crimson lamp from the side skimming across sweat-sheened bare skin, specular highlights catching her collarbones, breasts, and inner thighs while background falls into deep shadow"},
        {"tier": "nsfw", "subs": ["solo", "venue", "fetish", "couple"], "cn": "浴室内冷蓝与暖黄水汽散射（柔和漫反射包裹肌肤纹理与水珠反光）", "en": "soft diffused warm lantern glow mixed with cool bluish steam light catching wet droplets along her flushed skin and curves"},
        {"tier": "nsfw", "subs": ["bondage", "venue", "fetish"], "cn": "高对比单侧剧场射灯（硬阴影切出身体线条与绳缚勒痕，背景压入深暗）", "en": "high-contrast directional side key light carving crisp shadow contours along her curves, latex sheen, and rope indentations while the surrounding room drops three stops into deep shadow"},
        {"tier": "nsfw", "subs": ["fantasy", "bondage", "couple"], "cn": "魔幻紫红底光 + 皮肤油润反光（法阵/淫纹散出荧光映亮腹部与大腿内侧）", "en": "bioluminescent violet-magenta underlighting radiating from arcane markings and glowing fluids across her lower belly, inner thighs, and glistening skin"},
    ],
}


def _skill_dir() -> Path:
    if BOT_SKILL_DIR.is_dir():
        return BOT_SKILL_DIR
    return MIRROR_SKILL_DIR


def _python_exe() -> str:
    # 优先用当前进程或系统里装了 PIL + numpy 的 python
    for cand in [sys.executable, shutil.which("python") or ""]:
        if not cand or not Path(cand).is_file():
            continue
        if Path(cand).name.lower().startswith("python") and "windowsapps" not in cand.lower():
            return cand
    return sys.executable


def _slugify(name: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\s]+', "_", (name or "").strip())
    s = s.strip("._")
    return s[:64]


def _file_key(value, *, character=False, writable=False):
    if not isinstance(value,str) or not value or len(value)>128:
        raise ValueError("缺少有效文件标识")
    if re.search(r'[\\/:*?"<>|\x00-\x1f]',value) or value != value.strip() or value.startswith('.') or (not character and value.startswith('_')) or value.endswith('.'):
        raise ValueError("文件标识含保留字符")
    if re.match(r'^(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)',value,re.I):
        raise ValueError("文件名被系统保留")
    key = value.casefold()
    if character and key in {"readme","_template"}:
        raise ValueError("不能操作内置角色文件")
    if writable and not character and key in {k.casefold() for k in COVER_LAYOUT_META}:
        raise ValueError("不能修改内置布局")
    return value


def _safe_file(root, rel):
    path = root / rel
    if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
        raise ValueError("文件位于允许目录之外")
    return path


def _mirror_failure(rel):
    _log.warning("构图工坊镜像同步失败 %s", rel, exc_info=True)
    errors = _mirror_errors.get()
    if errors is not None:
        errors.append(str(rel))



def _mirror_write(rel_path: Path, content: str) -> None:
    try:
        if not MIRROR_SKILL_DIR.is_dir() or MIRROR_SKILL_DIR.resolve() == _skill_dir().resolve():
            return
        dst = _safe_file(MIRROR_SKILL_DIR, rel_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        _atomic(dst, content, encoding="utf-8")
    except (OSError, ValueError):
        _mirror_failure(rel_path)


def _mirror_delete(rel_path: Path) -> None:
    try:
        if not MIRROR_SKILL_DIR.is_dir() or MIRROR_SKILL_DIR.resolve() == _skill_dir().resolve():
            return
        dst = _safe_file(MIRROR_SKILL_DIR, rel_path)
        if dst.is_file():
            dst.unlink()
    except (OSError, ValueError):
        _mirror_failure(rel_path)


def _parse_character_md(text: str, slug: str) -> dict[str, Any]:
    def _meta(label: str) -> str:
        m = re.search(rf"-\s*\*\*{re.escape(label)}\*\*[：:]\s*(.*)", text)
        if not m:
            return ""
        val = m.group(1).strip()
        if val.startswith("`") and val.endswith("`"):
            val = val[1:-1]
        return val

    def _code_after(heading_pat: str) -> str:
        m = re.search(rf"{heading_pat}[\s\S]*?```[^\n]*\n([\s\S]*?)```", text)
        return m.group(1).strip() if m else ""

    title_m = re.search(r"^#\s*角色卡[：:]\s*(.+)$", text, re.M)
    name = title_m.group(1).strip() if title_m else slug
    return {
        "slug": slug,
        "name": name,
        "char_id": _meta("角色标识"),
        "ref_image": _meta("参考立绘"),
        "age_tier": _meta("年龄与骨相档位"),
        "lora": _meta("专属 LoRA（可选）"),
        "identity": _code_after(r"##\s*1\.\s*核心外貌锚点"),
        "outfit_default": _code_after(r"###\s*Default"),
        "outfit_casual": _code_after(r"###\s*Casual"),
        "outfit_cover": _code_after(r"###\s*Cover"),
        "hard_rules": _meta("不可改变的硬特征"),
        "anti_leak": _meta("防先验污染"),
        "pitfalls": _meta("易错提醒"),
        "raw": text,
    }


def _render_character_md(d: dict[str, Any]) -> str:
    name = (d.get("name") or d.get("slug") or "未命名角色").strip()
    char_id = (d.get("char_id") or name).strip()
    ref_image = (d.get("ref_image") or "无").strip()
    age_tier = (d.get("age_tier") or "20s adult woman, slender build").strip()
    lora = (d.get("lora") or "无").strip()
    identity = (d.get("identity") or "").strip()
    o_def = (d.get("outfit_default") or "").strip()
    o_cas = (d.get("outfit_casual") or "").strip()
    o_cov = (d.get("outfit_cover") or "").strip()
    hard_rules = (d.get("hard_rules") or "无").strip()
    anti_leak = (d.get("anti_leak") or "无光环、无多余兽耳（正文不提这些词）").strip()
    pitfalls = (d.get("pitfalls") or "无").strip()

    return f"""# 角色卡：{name}

- **角色标识**：`{char_id}`
- **参考立绘**：`{ref_image}`
- **年龄与骨相档位**：`{age_tier}`
- **专属 LoRA（可选）**：`{lora}`

---

## 1. 核心外貌锚点（Canonical Identity Block，跨图一字不改）

> 用途：直接贴入任何场景的 `character` 描述中，保证跨图五官、发型、发色、体型一致。

```text
{identity}
```

---

## 2. 服装变体（Outfit Variants）

### Default（立绘默认常服）
```text
{o_def}
```

### Casual（日常便服）
```text
{o_cas}
```

### Cover / Alt（封面 / 特殊造型）
```text
{o_cov}
```

---

## 3. 防走形纪律与禁止项

- **不可改变的硬特征**：`{hard_rules}`
- **防先验污染**：`{anti_leak}`
- **易错提醒**：`{pitfalls}`
"""


def _refresh_character_readme(base_dir: Path) -> None:
    chars_dir = base_dir / "references" / "characters"
    readme = _safe_file(base_dir, "references/characters/README.md")
    if not readme.is_file():
        return
    txt = readme.read_text(encoding="utf-8")
    rows = [
        "| _（示例模板）_ | [_template.md](./_template.md) | 空白模板 | 复制此文件新建角色 |"
    ]
    for p in sorted(chars_dir.glob("*.md")):
        if p.name.casefold() in ("readme.md", "_template.md") or p.is_symlink():
            continue
        info = _parse_character_md(p.read_text(encoding="utf-8"), p.stem)
        summary = (info["hard_rules"] or info["age_tier"] or "原创角色").replace("|", "/")[:48]
        lora = (info["lora"] or "纯文字锚点").replace("|", "/")[:32]
        rows.append(f"| {info['name']} | [{p.name}](./{p.name}) | {summary} | {lora} |")
    marker = "## 三、已建角色索引"
    idx = txt.find(marker)
    if idx >= 0:
        header = txt[: idx + len(marker)] + "\n\n| 角色名 | 文件 | 骨相/标志特征 | 备注 |\n| :--- | :--- | :--- | :--- |\n"
        suffix = txt[idx + len(marker):].lstrip("\r\n")
        suffix = re.sub(r"^(?:[ \t]*\|[^\n]*\n?)+", "", suffix)
        new_txt = header + "\n".join(rows) + "\n" + suffix
        _atomic(readme, new_txt, encoding="utf-8")
        _mirror_write(Path("references/characters/README.md"), new_txt)


_CHAR_IMG_CACHE: dict[tuple[str, int, int], str] = {}
_CHAR_IMG_EXTS = (".webp", ".png", ".jpg", ".jpeg")


def _char_images_dir(base_dir: Path) -> Path:
    return _safe_file(base_dir, "references/characters/_images")


def _find_char_image(base_dir: Path, slug: str) -> Path | None:
    if not slug:
        return None
    img_dir = _char_images_dir(base_dir)
    if not img_dir.is_dir():
        return None
    for ext in _CHAR_IMG_EXTS:
        cand = img_dir / f"{slug}{ext}"
        if cand.is_file() and not cand.is_symlink():
            return cand
    return None


def _encode_char_thumb(img_path: Path | None, max_side: int = 240) -> str:
    if not img_path or not img_path.is_file():
        return ""
    try:
        st = img_path.stat()
        ckey = (str(img_path), int(st.st_mtime_ns), int(max_side))
        cached = _CHAR_IMG_CACHE.get(ckey)
        if cached is not None:
            return cached
        import io
        from PIL import Image, ImageOps

        with Image.open(img_path) as im0:
            if im0.width * im0.height > 32_000_000:
                return ""
            im = ImageOps.exif_transpose(im0)
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            im.thumbnail((max_side, max_side), Image.LANCZOS)
            buf = io.BytesIO()
            try:
                im.save(buf, format="WEBP", quality=86 if max_side <= 300 else 90)
                mime = "image/webp"
            except Exception:
                buf = io.BytesIO()
                im.convert("RGB").save(buf, format="JPEG", quality=88)
                mime = "image/jpeg"
            data_url = f"data:{mime};base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        if len(_CHAR_IMG_CACHE) > 256:
            _CHAR_IMG_CACHE.clear()
        _CHAR_IMG_CACHE[ckey] = data_url
        return data_url
    except Exception:
        return ""


def _save_char_image_file(base_dir: Path, slug: str, image_b64: str) -> tuple[Path, str]:
    import io
    from PIL import Image, ImageOps

    raw_part = image_b64.split(",", 1)[1] if "," in image_b64 else image_b64
    raw_bytes = _decode_image(raw_part)
    with Image.open(io.BytesIO(raw_bytes)) as im0:
        im = ImageOps.exif_transpose(im0)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGB")
        if max(im.size) > 1600:
            im.thumbnail((1600, 1600), Image.LANCZOS)
        buf = io.BytesIO()
        ext = ".webp"
        try:
            im.save(buf, format="WEBP", quality=90)
        except Exception:
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="JPEG", quality=90)
            ext = ".jpg"
        out_bytes = buf.getvalue()

    img_dir = _char_images_dir(base_dir)
    img_dir.mkdir(parents=True, exist_ok=True)
    target = _safe_file(base_dir, img_dir.relative_to(base_dir) / f"{slug}{ext}")
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(out_bytes)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    # 新图落盘成功后才能清理旧格式，写入失败时保留原图。
    for old_ext in _CHAR_IMG_EXTS:
        old = img_dir / f"{slug}{old_ext}"
        if old_ext != ext and old.is_file() and not old.is_symlink():
            old.unlink()
    _CHAR_IMG_CACHE.clear()
    return target, f"references/characters/_images/{slug}{ext}"


def _delete_char_image_files(base_dir: Path, slug: str) -> None:
    img_dir = _char_images_dir(base_dir)
    if not img_dir.is_dir():
        return
    for ext in _CHAR_IMG_EXTS:
        cand = img_dir / f"{slug}{ext}"
        if cand.is_file() and not cand.is_symlink():
            cand.unlink()
    _CHAR_IMG_CACHE.clear()


def _set_portrait_meta(text: str, value: str) -> str:
    """立绘接口只改该行，保留手写章节和未建模的元数据。"""
    line = f"- **参考立绘**：`{value or '无'}`"
    updated, count = re.subn(r"(?m)^[ \t]*-[ \t]*\*\*参考立绘\*\*[：:].*$", lambda _: line, text, count=1)
    if count:
        return updated
    head, _, tail = text.partition("\n")
    return head + "\n" + line + "\n" + tail


def _list_characters(base_dir: Path) -> list[dict[str, Any]]:
    chars_dir = base_dir / "references" / "characters"
    if not chars_dir.is_dir():
        return []
    out = []
    for p in sorted(chars_dir.glob("*.md")):
        if p.name.casefold() in ("readme.md", "_template.md") or p.is_symlink():
            continue
        info = _parse_character_md(p.read_text(encoding="utf-8"), p.stem)
        img_path = _find_char_image(base_dir, info["slug"])
        out.append({
            "slug": info["slug"],
            "name": info["name"],
            "age_tier": info["age_tier"],
            "identity": info["identity"],
            "outfit_default": info["outfit_default"],
            "hard_rules": info["hard_rules"],
            "has_image": bool(img_path),
            "avatar_url": _encode_char_thumb(img_path, max_side=420) if img_path else "",
        })
    return out


def _infer_genre_profile(gid: str, title: str, body: str) -> tuple[int, str, bool, bool]:
    text_all = f"{title}\n{body}"
    subj_rows = re.findall(r"^\|[^\n]*(?:主体|人物|角色)[^\n]*$", body, re.M)
    en_m = re.search(r"###\s*英文出图骨架[^\n]*\n+([^\n#][\s\S]*?)(?=\n###\s|\Z)", body)
    feat_m = re.search(r"###\s*识别特征[^\n]*\n+([\s\S]*?)(?=\n###\s|\Z)", body)
    layers_m = re.search(r"###\s*视觉骨架[^\n]*\n+([\s\S]*?)(?=\n###\s|\Z)", body)

    # 1. 画幅横竖判断：优先读样本真实宽高（如 样本：1536 1024 或 1536×1024），避免因正文中出现“立绘”把横图误判成竖图
    is_portrait: bool | None = None
    m_size = re.search(r"(?:样本[：:\s]*|\()(\d{3,4})\s*[x×\s,]\s*(\d{3,4})\b", text_all)
    if m_size:
        sw, sh = int(m_size.group(1)), int(m_size.group(2))
        if sw > 0 and sh > 0:
            if sh > sw * 1.12:
                is_portrait = True
            elif sw > sh * 1.12:
                is_portrait = False
    if is_portrait is None:
        is_portrait = bool(re.search(r"2:3|9:16|3:4|竖幅|portrait|tarot|塔罗|magazine cover|杂志封面", text_all, re.I))

    # 2. 是否锁定海报/框景结构（移除“英文出图骨架”避免每张自建卡都被强制套海报边框，同时检查显式标记）
    m_lock = re.search(r"(?:版式锁框|构图锁框|lock_stage)[：:*\s]*(是|否|true|false)", body, re.I)
    if m_lock:
        lock_stage = m_lock.group(1).lower() in ("是", "true")
    else:
        positive_zone = "\n".join([
            title,
            feat_m.group(1) if feat_m else "",
            layers_m.group(1) if layers_m else "",
            en_m.group(1) if en_m else "",
        ])
        lock_stage = bool(re.search(r"海报|塔罗|拱框|彩窗|拼贴|分镜|多格|宫格|杂志封面|漫画封面|card\s*frame|poster|tarot|magazine\s*cover|editorial\s*cover|collage|comic\s*strip|multi-panel|inset\s*panel|split\s*panel|grid\s*panel|4koma", positive_zone, re.I))

    # 3. 人数识别：空景只看 title 和 主体层 行，避免“无人物遮挡”误判为 0 人
    focus_text = "\n".join([title, *subj_rows, en_m.group(1) if en_m else "", feat_m.group(1) if feat_m else ""])
    zero_zone = "\n".join([title, *subj_rows])

    subject_count: int | None = None
    m_explicit = re.search(r"(?:主体人数|人数模式|人数)[：:*\s]*([0-6])\s*人?", body)
    if m_explicit:
        subject_count = int(m_explicit.group(1))
    elif gid == "G-03" and re.search(r"塔罗|tarot|dual-character", focus_text, re.I):
        subject_count = 2
    elif re.search(r"(?:^|[\s，,、：(（【|])(?:无人(?:空景|场景|建筑)?|无人物(?!遮挡|重叠|打架|干扰)|0人|empty\s+scenery|no\s+humans?\b(?![\w\s]{0,12}(?:occlu|overlap|cover)))", zero_zone, re.I) and not re.search(r"[1-6]人|双人|两位|单人|solo|1girl|2girls", zero_zone, re.I):
        subject_count = 0
    else:
        cn_num = {"一": 1, "单": 1, "二": 2, "两": 2, "双": 2, "三": 3, "四": 4, "五": 5, "六": 5}
        count_pats = [
            (5, r"(?:五人|五位|5人|5位|5girls|five\s+(?:anime\s+)?(?:women|girls|characters))"),
            (4, r"(?:四人|四位|4人|4位|4girls|quartet|four\s+(?:anime\s+)?(?:women|girls|characters)|四人小队)"),
            (3, r"(?:三人|三位|3人|3位|3girls|trio\b|three\s+(?:anime\s+)?(?:women|girls|characters))"),
            (2, r"(?:双人|两位|二人|一男一女|少年与少女|2人|2位|2girls|duo\b|two\s+(?:anime\s+)?(?:women|girls|characters)|1girl\s*,\s*1boy|情侣|男女主角)"),
        ]
        for n_val, pat in count_pats:
            if re.search(pat, focus_text, re.I):
                subject_count = n_val
                break
        if subject_count is None:
            m_any = re.search(r"([二两三四五2-5])\s*(?:个|位|名)?\s*(?:动漫)?(?:女性|女子|少女|角色|人物)", focus_text)
            if m_any:
                tok = m_any.group(1)
                subject_count = cn_num.get(tok, int(tok) if tok.isdigit() else 2)
            elif re.search(r"多[位个名]?(?:角色|人物)|多人|群像|group\s+(?:portrait|shot)|multiple\s+girls", focus_text, re.I):
                subject_count = 3
            else:
                subject_count = 1

    subject_count = max(0, min(5, int(subject_count)))
    gender_mode = "mixed" if (subject_count >= 2 and re.search(r"男女|一男一女|一男与一女|少年与少女|青年男女|情侣|1boy|boy\s+and\s+girl|man\s+and\s+woman|male\s+and\s+female|hetero|异性双人", focus_text, re.I)) else "female"
    return (subject_count, gender_mode, is_portrait, lock_stage)


def _genre_to_prompt_en(gid: str, title: str, body: str) -> tuple[str, list[str], bool, bool, int, str]:
    pal = list(dict.fromkeys(re.findall(r"#[0-9A-Fa-f]{6}", body)))[:5]
    text_all = f"{title}\n{body}"
    subject_count, gender_mode, is_portrait, lock_stage = _infer_genre_profile(gid, title, body)

    m_en = re.search(r"###\s*英文出图骨架[^\n]*\n+([^\n#][\s\S]*?)(?=\n###\s|\Z)", body)
    if m_en:
        custom_en = " ".join(ln.strip("-* ").strip() for ln in m_en.group(1).splitlines() if ln.strip())
        if custom_en:
            return (custom_en, pal, is_portrait, lock_stage, subject_count, gender_mode)

    if gid == "G-01":
        return (
            "graphic poster mixed with sculpted illustration, two non-fusing spatial layers with flat non-perspective geometric solid color blocks and thin unreadable grid lines cleanly separated around a tall narrow-silhouette subject, cool paper-white canvas never reaching pure white, dull steel-blue #3462AB accent and one thin crimson rim, deepest tone slate blue never black",
            pal or ["#3462AB"],
            False,
            True,
            1,
            "female",
        )
    if gid == "G-02":
        return (
            "vertical 2:3 anime cel-shaded magazine cover collage style, 1girl, solo character consistent across multiple views: large main character illustration on the right side paired with 3-4 thin-bordered inset panels stacked along the left strip ALL depicting the exact same single character (identical hair color, hairstyle, eyes and clothing, zero alternate characters), crisp high-key layered backdrop with pastel graphic accents reserved strictly for stickers, badges and typography (#DCA0C2 pink stamps, #72E4C5 mint trim, #CDCCDF lavender-grey shadows, never altering hair or outfit colors), sticker-bordered typography tucked strictly along corners leaving the main face completely clear",
            pal or ["#DCA0C2", "#72E4C5", "#CDCCDF"],
            True,
            True,
            1,
            "female",
        )
    if gid == "G-03":
        return (
            "vertical 2:3 Art Nouveau tarot-card dual-character anime poster featuring 2girls standing close side by side shoulder-to-shoulder in symmetrical knees-up framing, on a deep matte dark forest-emerald backdrop (#152521) with darkened corners (#3B4832), symmetrical embossed antique-gold Art Nouveau arch border (#6F6943) framing a central concentric stained-glass halo window (#819D73, #9EB397) behind both figures, ornamental botanical vines, peacock feathers and white lilies (#D4C8A9) arranged symmetrically along the arch border, flat editorial poster composition (flat=0.6) with crisp cel-shaded painterly blend, embossed gold header typography in upper margin and vertical white Japanese title along right margin leaving bottom margin clear below both characters, high-saturation dark emerald shadows and low-saturation warm-cream highlights with near-white under 1% and zero pure white wash",
            pal or ["#152521", "#3B4832", "#6F6943", "#819D73", "#D4C8A9"],
            True,
            True,
            2,
            "female",
        )

    sub_m = re.search(r"[（(]([A-Za-z0-9\s×x+\-/,&.]+)[）)]", title)
    cues: list[str] = [sub_m.group(1).strip() if sub_m else "stylized editorial illustration"]
    rule_map = [
        ("塔罗", "tarot-card ornamental poster layout"),
        ("新艺术", "Art Nouveau decorative arch linework"),
        ("拱框", "symmetrical embossed metallic arch frame"),
        ("彩窗", "central concentric stained-glass halo window behind subject"),
        ("墨绿", "deep matte dark forest-emerald backdrop with darkened corners"),
        ("古金", "antique-gold metallic filigree and borders"),
        ("花藤", "ornamental floral vines and blossoms along the frame"),
        ("孔雀羽", "peacock feathers framing left and right margins"),
        ("拼贴", "multi-layer editorial magazine collage"),
        ("分镜", "clean thin-bordered inset comic panels"),
        ("平涂", "flat editorial graphic cel-shading with crisp edges, no shallow depth blur"),
        ("禁.*纯白|近白<1%", "low-saturation warm highlights, no pure white wash"),
    ]
    for pat, en_frag in rule_map:
        if re.search(pat, text_all):
            cues.append(en_frag)
    mean_m = re.search(r"mean[`=:\s]+([0-9.]+)", body, re.I)
    if mean_m:
        try:
            mv = float(mean_m.group(1))
            if mv >= 0.58:
                cues.append("high-key luminous tonal balance")
            elif mv <= 0.34:
                cues.append("rich high-saturation dark shadows")
        except Exception:
            pass
    if pal:
        cues.append("strict signature color palette " + ", ".join(pal))
    return (", ".join(cues), pal, is_portrait, lock_stage, subject_count, gender_mode)


def _parse_genres(base_dir: Path) -> list[dict[str, Any]]:
    gp = _safe_file(base_dir, "references/genres.md")
    if not gp.is_file():
        return []
    txt = gp.read_text(encoding="utf-8")
    matches = list(re.finditer(r"^##\s+(G-\d+)\s+(.+)$", txt, re.M))
    cards = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(txt)
        body = txt[start:end].strip()
        # stop before "---\n\n## 单张参考图" or "## 个人题材卡沉淀"
        cut = re.search(r"\n---\s*\n+##\s+(?:单张参考图不立卡|个人题材卡沉淀)", body)
        if cut:
            body = body[: cut.start()].strip()
        ev_m = re.search(r"\*\*证据等级[：:]\s*([^*]+)\*\*", body)
        gid = m.group(1)
        title = m.group(2).strip()
        prompt_en, pal, is_portrait, lock_stage, subject_count, gender_mode = _genre_to_prompt_en(gid, title, body)
        cards.append({
            "id": gid,
            "title": title,
            "evidence": ev_m.group(1).strip() if ev_m else "",
            "palette": pal,
            "prompt_en": prompt_en,
            "portrait": is_portrait,
            "lock_stage": lock_stage,
            "duo": subject_count == 2,
            "subject_count": subject_count,
            "gender_mode": gender_mode,
            "body": body,
        })
    return cards


def _check_layout(draft):
    if not isinstance(draft,dict):
        raise ValueError("缺少布局草稿")
    for key in ("width","height"):
        if type(draft.get(key)) is not int or not 16 <= draft[key] <= 4096:
            raise ValueError("画布宽高须在 16 到 4096 之间")
    if "summary" in draft and not isinstance(draft["summary"],dict):
        raise ValueError("布局摘要格式无效")
    items = draft.get("items")
    if not isinstance(items,list) or not 1 <= len(items) <= 256:
        raise ValueError("布局须包含 1 到 256 个元素")
    for item in items:
        box = item.get("bbox") if isinstance(item,dict) else None
        if not isinstance(box,list) or len(box)!=4 or any(type(n) not in (int,float) or not -16384 <= n <= 16384 for n in box):
            raise ValueError("无效的布局坐标")
    if len(json.dumps(draft,ensure_ascii=False).encode()) > 2*1024**2:
        raise ValueError("布局草稿超过 2 MB")



def _run_py_script(base_dir: Path, script_name: str, args: list[str], timeout: int = 30) -> tuple[int, str]:
    py = _python_exe()
    script_path = base_dir / "scripts" / script_name
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if not script_path.is_file():
        raise ValueError(f"缺少技能脚本 {script_name}")
    if not _script_slots.acquire(timeout=5):
        raise ValueError("脚本繁忙，请稍后重试")
    try:
        proc = subprocess.run(
            [py, str(script_path), *args], cwd=str(base_dir), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
            env=env, creationflags=flags,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{script_name} 运行超时") from exc
    finally:
        _script_slots.release()
    combined = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
    return proc.returncode, combined.strip()


def _parse_probe_output(raw: str) -> dict[str, Any]:
    res: dict[str, Any] = {"raw": raw, "metrics": {}, "grid": [], "hex": []}
    lines = raw.splitlines()
    mode = None
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if s == "grid 6x6:":
            mode = "grid"
            continue
        if s == "hex 16x11:":
            mode = "hex"
            continue
        if mode == "grid" and s.startswith("["):
            try:
                res["grid"].append(json.loads(s))
                continue
            except Exception:
                mode = None
        if mode == "hex" and re.match(r"^[0-9a-fA-F]{6}(\s+[0-9a-fA-F]{6})+$", s):
            res["hex"].append(["#" + h.upper() for h in s.split()])
            continue
        mode = None
        if s.startswith("size "):
            res["metrics"]["size"] = s[5:].strip()
        else:
            for k, v in re.findall(r"([a-zA-Z0-9_]+)\s+([0-9.]+)", s):
                try:
                    res["metrics"][k] = float(v)
                except ValueError:
                    pass
    return res


def _workflow_models(nodes, links):
    """Find active base loaders upstream of the samplers.

    Args:
        nodes: ComfyUI editor nodes, including bypassed nodes.
        links: Editor links, indexed by the link ID in each input.

    Returns:
        Model descriptors for the active branches, without LoRA or CLIP weights.
    """
    sources = {x[0]: x[1] for x in links if isinstance(x, list) and len(x) >= 2}
    by_id = {n["id"]: n for n in nodes if "id" in n}
    fields = {"ckpt_name": "ckpt", "unet_name": "unet", "gguf_name": "unet"}
    found = {}
    pending = []
    for n in nodes:
        if n.get("mode") in (2, 4):
            continue
        t = str(n.get("type", "")).lower()
        inputs = n.get("inputs") or []
        if "sampler" in t:
            pending.extend(
                sources[i["link"]]
                for i in inputs
                if i.get("name") in ("model", "guider") and i.get("link") in sources
            )
        if (
            "load" not in t
            or "lora" in t
            or t.startswith(("clip", "vae", "controlnet"))
        ):
            continue
        outputs = n.get("outputs") or []
        if outputs and not any(out.get("type") == "MODEL" for out in outputs):
            continue
        field = next((i["name"] for i in inputs if i.get("name") in fields), None)
        if not field:
            if t.startswith("checkpointloader"):
                field = "ckpt_name"
            elif (
                t.startswith(("unetloader", "diffusionmodelloader"))
                or t == "loadergguf"
            ):
                field = "unet_name"
            else:
                continue
        values = n.get("widgets_values") or []
        widgets = [i for i in inputs if i.get("widget")]
        index = next(
            (k for k, i in enumerate(widgets) if i.get("name") == field),
            1 if t == "checkpointloader" else 0,
        )
        linked = next((i.get("link") for i in inputs if i.get("name") == field), None)
        if linked is not None:
            src = by_id.get(sources.get(linked), {})
            if src.get("type") != "PrimitiveNode":
                continue
            values, index = src.get("widgets_values") or [], 0
        if isinstance(values, dict):
            name = values.get(field)
        else:
            name = (
                values[index]
                if isinstance(values, list) and index < len(values)
                else None
            )
        if isinstance(name, str) and name.strip():
            found[n.get("id")] = {
                "name": name.strip(),
                "kind": fields[field],
                "id": str(n.get("id")),
            }

    # Follow model and guider inputs through LoRAs, patches and reroutes.
    seen = set()
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        n = by_id.get(key, {})
        if n.get("mode") == 2 or key in found:
            continue
        for i in n.get("inputs") or []:
            if i.get("link") in sources and (
                i.get("type") in ("MODEL", "GUIDER", "*")
                or i.get("name") in ("model", "guider")
                or n.get("type") == "Reroute"
            ):
                pending.append(sources[i["link"]])
    active = [model for key, model in found.items() if key in seen]
    return active or list(found.values())


def _workflow_resolution(nodes, links):
    """Preview only unambiguous latent sizes. Leave image-dependent sizes to ComfyUI."""
    latents = [n for n in nodes if n.get("mode") not in (2, 4) and n.get("type") in
               ("EmptyLatentImage", "EmptyFlux2LatentImage", "EmptySD3LatentImage")]
    by_id = {n.get("id"): n for n in nodes}
    edges = {x[0]: (x[1], x[2]) for x in links if isinstance(x, list) and len(x) >= 3}
    # Older panel servers already pass GetImageSize links through unchanged.
    image_links = {lid for lid, (src, _) in edges.items() if by_id.get(src, {}).get("type") == "GetImageSize"}
    if latents and all(
        any(i.get("name") == "height" and i.get("link") in image_links for i in n.get("inputs") or [])
        for n in latents
    ):
        return {"imageResolution": True}
    if len(latents) != 1:
        return {}

    def dimension(axis, index):
        latent = latents[0]
        link = next((i.get("link") for i in latent.get("inputs") or [] if i.get("name") == axis), None)
        if link is None:
            vals = latent.get("widgets_values") or []
            return vals.get(axis) if isinstance(vals, dict) else vals[index]
        origin, slot = edges[link]
        src = by_id[origin]
        if src.get("mode") in (2, 4) or any(i.get("link") is not None for i in src.get("inputs") or []):
            return None
        values = src.get("widgets_values") or []
        if src.get("type") == "PrimitiveNode":
            return values[0]
        if src.get("type") != "ResolutionSelector" or slot not in (0, 1):
            return None
        # Same MP convention and rounding as ComfyUI's nodes_resolution.py.
        ratio, mp, multiple = values[:3]
        a, b = map(int, ratio.split()[0].split(":"))
        scale = math.sqrt(float(mp) * 1024**2 / (a * b))
        return round((a, b)[slot] * scale / int(multiple)) * int(multiple)

    try:
        w, h = dimension("width", 0), dimension("height", 1)
        if all(type(v) is int and v > 0 for v in (w, h)):
            return {"resolution": {"w": w, "h": h}}
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, ArithmeticError):
        pass
    return {}


def _krea_dual_zero_negative(nodes, links):
    """Only fold text for a shared Krea2 prompt with a zeroed negative branch."""
    active = {n["id"]: n for n in nodes if "id" in n and n.get("mode") not in (2, 4)}
    samplers = [n for n in active.values() if n.get("type") == "KSamplerAdvanced"]
    if len(samplers) != 2:
        return False
    sources = {x[0]: x[1] for x in links if isinstance(x, list) and len(x) >= 2}

    def upstream(node, field):
        link = next((i.get("link") for i in node.get("inputs") or [] if i.get("name") == field), None)
        return active.get(sources.get(link), {})

    pos = upstream(samplers[0], "positive")
    neg = upstream(samplers[0], "negative")
    clip = upstream(pos, "clip")
    stack = upstream(samplers[0], "model")
    return (
        stack.get("type") == "WWYLoraStack"
        and upstream(samplers[1], "model") is stack
        and pos.get("type") == "CLIPTextEncode"
        and neg.get("type") == "ConditioningZeroOut"
        and upstream(neg, "conditioning") is pos
        and upstream(samplers[1], "positive") is pos
        and upstream(samplers[1], "negative") is neg
        and clip.get("type") == "CLIPLoader"
        and "krea2" in (clip.get("widgets_values") or [])
    )


def _extract_wf_meta(wf_obj: dict[str, Any]) -> dict[str, Any]:
    nodes = wf_obj.get("nodes") if isinstance(wf_obj, dict) else None
    if not isinstance(nodes, list):
        return {}
    nodes = [n for n in nodes if isinstance(n, dict)]
    meta = {"models": _workflow_models(nodes, wf_obj.get("links") or [])}
    meta["kreaDualZeroNegative"] = _krea_dual_zero_negative(nodes, wf_obj.get("links") or [])
    meta.update(_workflow_resolution(nodes, wf_obj.get("links") or []))
    ordered = sorted(nodes, key=lambda n: n.get("mode") in (2, 4))
    for n in ordered:
        t = str(n.get("type") or "")
        wv = n.get("widgets_values")
        if not isinstance(wv, list):
            continue
        if t == "KSampler" and len(wv) >= 5:
            idx = 2 if isinstance(wv[1], str) else 1
            if idx + 3 < len(wv):
                try:
                    steps = int(float(wv[idx]))
                    cfg = float(wv[idx + 1])
                    sampler = str(wv[idx + 2] or "")
                    scheduler = str(wv[idx + 3] or "")
                    if 0 < steps <= 200 and math.isfinite(cfg):
                        return {
                            **meta,
                            "steps": steps,
                            "cfg": cfg,
                            "sampler": sampler,
                            "scheduler": scheduler,
                        }
                except (TypeError, ValueError, OverflowError):
                    pass
        elif t == "KSamplerAdvanced" and len(wv) >= 7:
            try:
                index = 3 if isinstance(wv[2], str) else 2
                steps = int(float(wv[index]))
                cfg = float(wv[index + 1])
                sampler, scheduler = map(str, wv[index + 2 : index + 4])
                if 0 < steps <= 200 and math.isfinite(cfg):
                    return {
                        **meta,
                        "steps": steps,
                        "cfg": cfg,
                        "sampler": sampler,
                        "scheduler": scheduler,
                    }
            except (TypeError, ValueError, OverflowError):
                pass
        elif "Sampler" in t and "Config" not in t and len(wv) >= 4:
            idx = 2 if isinstance(wv[1], str) else 1
            if idx + 1 < len(wv):
                try:
                    steps = int(float(wv[idx]))
                    cfg = float(wv[idx + 1])
                    if 0 < steps <= 200 and math.isfinite(cfg):
                        return {**meta, "steps": steps, "cfg": cfg}
                except (TypeError, ValueError, OverflowError):
                    pass
    return meta


def _load_wf_meta(name: str) -> dict[str, Any]:
    safe = re.sub(r"[\\/]+", "", (name or "").strip())
    if (
        not safe
        or not safe.lower().endswith(".json")
        or ".." in name
        or safe != name
        or ":" in name
    ):
        return {}
    # Match the generation service's remote-first lookup for same-name files.
    remote = False
    try:
        with _open_local(_lora_menu_base() + "/api/comfy-target", timeout=2.5) as r:
            tgt = json.loads(r.read(16 * 1024**2 + 1).decode("utf-8", "replace"))
            comfy = str(tgt.get("comfy") or "").rstrip("/")
            if (
                _trusted_comfy(comfy)
                and "127.0.0.1:8188" not in comfy
                and "localhost:8188" not in comfy
            ):
                remote = True
                u = (
                    comfy
                    + "/userdata/"
                    + urllib.parse.quote("workflows/" + safe, safe="")
                )
                with _open_local(u, timeout=4.0) as wr:
                    meta = _extract_wf_meta(
                        json.loads(wr.read(16 * 1024**2 + 1).decode("utf-8-sig"))
                    )
                    return {**meta, "remote": True}
    except (OSError, ValueError, http.client.HTTPException):
        _log.debug("Remote workflow lookup failed, using local file", exc_info=True)
    try:
        wf_dir_5179 = str(_fetch_5179_json("/api/workflows", timeout=2.5).get("dir") or "").strip()
    except Exception:
        wf_dir_5179 = ""
    root_raw = (_runtime_root or os.getenv("LORA_MENU_COMFY_ROOT", "")).strip()
    wf_dir_raw = wf_dir_5179 or os.getenv("LORA_MENU_WORKFLOW_DIR", "").strip()
    wf_dir = Path(wf_dir_raw) if wf_dir_raw else (Path(root_raw) / "user" / "default" / "workflows" if root_raw else None)
    local_p = _safe_file(wf_dir, safe) if wf_dir else None
    if local_p and local_p.is_file() and local_p.stat().st_size <= 16 * 1024**2:
        meta = _extract_wf_meta(json.loads(local_p.read_text(encoding="utf-8-sig")))
        for model in meta.get("models", []):
            # The studio catalog may omit GGUF files and the legacy unet directory.
            name = model["name"].replace("\\", "/")
            folders = (
                ("checkpoints",)
                if model["kind"] == "ckpt"
                else ("diffusion_models", "unet")
            )
            if (
                not remote
                and not name.startswith("/")
                and ":" not in name
                and ".." not in name.split("/")
            ):
                model["installed"] = any(
                    (root / "models" / folder / name).is_file() for folder in folders
                )
        return {**meta, "remote": remote}
    return {}


_runtime_base = ""
_runtime_root = ""


def configure_runtime(base, comfy_root):
    global _runtime_base, _runtime_root
    config = str(base or "").rstrip("/"), str(comfy_root or "").strip()
    if config != (_runtime_base, _runtime_root):
        with _cache_lock:
            _runtime_base, _runtime_root = config
            _LOCAL_CACHE.clear()


def _lora_menu_base() -> str:
    return _runtime_base or (os.environ.get("LORA_MENU_URL") or "http://127.0.0.1:5179").rstrip("/")


def _danbooru_db_path() -> Path | None:
    env_p = os.getenv("LORA_MENU_DANBOORU_DB", "").strip()
    cands = [
        Path(env_p) if env_p else None,
        PLUGIN_DIR / "danbooru.db",
        PLUGIN_DIR.parent / "astrbot_plugin_danbooru_search" / "danbooru.db",
    ]
    for p in cands:
        if p is not None and p.is_file():
            return p
    return None


_UNDERAGE_BLOCK_RE = re.compile(
    r"(?:^|[\W_])(loli|shota|toddler|child|children|kindergarten|preschool|elementary|"
    r"middle_school|young_girl|little_girl|underage|minor|kodomo|lolicon|shotacon)(?:$|[\W_])|"
    r"(?:萝莉|幼女|小学生|正太|儿童|未成年|幼稚园)",
    re.I,
)
_NSFW_PROMPT_NOISE_RE = re.compile(
    r"(?:^|[\W_])(explicit|questionable|nsfw|nude|completely_nude|naked|pussy|penis|vagina|"
    r"nipples|areolae|sex|fellatio|oral|cum|semen|creampie|masturbation|vibrator|dildo|bondage|"
    r"shibari|lactation|paizuri|anal|futanari|tentacles|panties_aside|spread_legs|underwear_only)(?:$|[\W_])|"
    r"(?:有男性|自慰|玩具|束缚|公共|裸|私处|臀部|性爱|口交|射精|高潮|内衣|痴女|调教)",
    re.I,
)
_BOILERPLATE_TAG_RE = re.compile(
    r"^(?:1girl|1boy|solo|masterpiece|best quality|highres|absurdres|very aesthetic|newest|"
    r"score_\d+(?:_up)?|explicit|questionable|sensitive|safe|nsfw|"
    r"East Asian(?: woman)?|Japanese Korean Chinese mixed features|beautiful Asian face|fair skin|dark eyes|delicate features)$",
    re.I,
)
_OUTFIT_CLASH_RE = re.compile(
    r"\b(uniform|school_uniform|serafuku|sailor_collar|dress|skirt|shirt|blouse|jacket|coat|"
    r"suit|blazer|cardigan|sweater|hoodie|kimono|hakama|maid|apron|bikini|swimsuit|lingerie|"
    r"bra|panties|underwear|stockings|pantyhose|thighhighs|socks|shoes|boots|heels|hat|cap|helmet)\b",
    re.I,
)

_LOCAL_CACHE: dict[str, Any] = {"ts": 0.0}
_MATERIAL_PACK_DIR = PLUGIN_DIR / "assets" / "material-pack"
_MAT_LOCK = threading.RLock()
_MAT_CACHE: dict[str, Any] = {"ready": False}
_LEGACY_SCENE_CATS = {"有男性", "室内", "户外", "其他", "自慰玩具", "束缚", "公共场合", "传统服饰", "玩具"}
_CHAR_SERIES_CACHE: dict[str, Any] = {"db": "", "series": [], "total": 0}


def _norm_tags_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str):
        return [x.strip() for x in raw.replace("，", ",").split(",") if x.strip()]
    return []


def _is_legacy_scene_prompt(item: dict[str, Any]) -> bool:
    return str(item.get("c") or "").strip() in _LEGACY_SCENE_CATS


def _material_stamp():
    stamp = []
    for kind in ("outfits", "scenes", "poses", "compositions"):
        try:
            st = (_MATERIAL_PACK_DIR / "data" / (kind + ".json")).stat()
            stamp.append((st.st_mtime_ns, st.st_size))
        except OSError:
            stamp.append(None)
    return tuple(stamp)


def _load_material_pack(force: bool = False) -> dict[str, Any]:
    global _MAT_CACHE
    with _MAT_LOCK:
        stamp = _material_stamp()
        if not force and stamp == _MAT_CACHE.get("_stamp") and (
            _MAT_CACHE.get("ready") or time.monotonic() < _MAT_CACHE.get("_retry", 0)
        ):
            return _MAT_CACHE
        data_dir = _MATERIAL_PACK_DIR / "data"
        out: dict[str, Any] = {
            "ready": True,
            "outfits": [],
            "scenes": [],
            "poses": [],
            "compositions": [],
            "cats": {},
            "stats": {},
        }
        for kind, fname in (
            ("outfits", "outfits.json"),
            ("scenes", "scenes.json"),
            ("poses", "poses.json"),
            ("compositions", "compositions.json"),
        ):
            p = data_dir / fname
            items: list[dict[str, Any]] = []
            if p.is_file():
                try:
                    raw = json.loads(p.read_text(encoding="utf-8-sig"))
                    if not isinstance(raw, list):
                        raise ValueError("素材索引必须是数组")
                    for it in raw:
                        if not isinstance(it, dict):
                            continue
                        tags = _norm_tags_list(it.get("tags"))
                        cat_label = str(
                            it.get("group_zh") or it.get("cat_zh") or it.get("cat") or it.get("group") or "其他"
                        ).strip()
                        img_rel = str(it.get("image") or "").replace("\\", "/").strip()
                        if img_rel and not img_rel.startswith("images/"):
                            img_rel = ""
                        items.append({
                            "id": str(it.get("id") or ""),
                            "kind": kind,
                            "title": str(it.get("title") or it.get("name_en") or it.get("subtitle") or "").strip(),
                            "subtitle": str(it.get("subtitle") or it.get("name_en") or "").strip(),
                            "cat": cat_label,
                            "theme": str(it.get("theme") or "").strip(),
                            "group": str(it.get("group") or "").strip(),
                            "level": int(it.get("level") or 0) if str(it.get("level") or "").isdigit() else 0,
                            "source": str(it.get("source") or "").strip(),
                            "lib": str(it.get("lib") or "").strip(),
                            "desc": str(it.get("desc") or it.get("note") or "").strip(),
                            "tags": tags,
                            "prompt": str(it.get("prompt") or it.get("tags_raw") or ", ".join(tags)).strip(),
                            "image": img_rel,
                        })
                except Exception:
                    _log.exception("读取素材包失败：%s", p)
                    out["ready"] = False
                    items = _MAT_CACHE.get(kind, [])
            else:
                out["ready"] = False
                items = _MAT_CACHE.get(kind, [])
            cat_counts: dict[str, int] = {}
            img_count = 0
            for it in items:
                c = it["cat"] or "其他"
                cat_counts[c] = cat_counts.get(c, 0) + 1
                if it["image"]:
                    img_count += 1
            out[kind] = items
            out["cats"][kind] = [
                {"name": k, "count": v}
                for k, v in sorted(cat_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            ]
            out["stats"][f"mp_{kind}"] = len(items)
            out["stats"][f"mp_{kind}_img"] = img_count
        out["_stamp"] = stamp
        out["_retry"] = time.monotonic() + 5
        _MAT_CACHE = out
        return out


def _get_char_series_meta(db_path: Path) -> tuple[int, list[dict[str, Any]]]:
    db_s = str(db_path)
    if _CHAR_SERIES_CACHE.get("db") == db_s and _CHAR_SERIES_CACHE.get("series"):
        return int(_CHAR_SERIES_CACHE.get("total") or 0), _CHAR_SERIES_CACHE["series"]
    with contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
        cur = conn.cursor()
        tot = int(cur.execute("SELECT COUNT(*) FROM characters WHERE core_tags IS NOT NULL AND core_tags != ''").fetchone()[0])
        rows = cur.execute(
            "SELECT COALESCE(NULLIF(TRIM(series),''),'其他'), COUNT(*) c "
            "FROM characters WHERE core_tags IS NOT NULL AND core_tags != '' "
            "GROUP BY COALESCE(NULLIF(TRIM(series),''),'其他') ORDER BY c DESC LIMIT 80"
        ).fetchall()
    slist = [{"name": str(r[0]), "count": int(r[1])} for r in rows]
    _CHAR_SERIES_CACHE.update({"db": db_s, "series": slist, "total": tot})
    return tot, slist


def _infer_char_gender(core_tags: str) -> str:
    ct = (core_tags or "").lower()
    has_g = "1girl" in ct or "2girls" in ct or "multiple girls" in ct
    has_b = "1boy" in ct or "2boys" in ct or "multiple boys" in ct
    if has_g and not has_b:
        return "female"
    if has_b and not has_g:
        return "male"
    return "other"


def _draw_mp_outfit(mp: dict[str, Any], tier: str, sub: str, gender: str = "female") -> dict[str, Any] | None:
    items = mp.get("outfits") or []
    if not items:
        return None
    if (gender or "").lower() == "male":
        pool = [
            x for x in items
            if x["level"] <= 1 and not re.search(
                r"bikini|swimsuit|lingerie|bra|panties|skirt|dress|stocking|sailor|maid|bunny|camisole|halter|corset|choker|lace|heels|blouse|pantyhose|thighhighs|比基尼|泳衣|裙|女仆|兔女郎|内衣|蕾丝|高跟|丝袜|千藤|NSFW",
                f"{x['cat']} {x['title']} {' '.join(x['tags'])}",
                re.I,
            )
        ]
    elif tier == "sfw":
        pool = [x for x in items if x["level"] <= 1 and x["cat"] != "NSFW服装"]
    elif tier == "ecchi":
        pool = [x for x in items if x["level"] <= 2]
    elif tier == "nsfw":
        pref = [x for x in items if x["level"] >= 2 or x["cat"] == "NSFW服装"]
        pool = pref or items
    else:
        pool = items
    if not pool:
        return None
    for _ in range(25):
        item = random.choice(pool)
        blob = f"{item['title']} {item['cat']} {' '.join(item['tags'])}"
        if not item["tags"] or _UNDERAGE_BLOCK_RE.search(blob):
            continue
        kw = ", ".join(item["tags"][:14])
        if not kw:
            continue
        en = f"wearing {kw}"
        cn = f"[新包·{item['cat']}] {item['title']}"
        if tier == "nsfw" and sub not in ("fetish", "bondage") and (gender or "").lower() != "male":
            if random.random() < 0.28:
                return {
                    "id": "nude",
                    "cat": "全裸",
                    "style": "",
                    "adult": True,
                    "name": "无衣装",
                    "tags": [],
                    "en": "completely nude, bare breasts with exposed nipples, bare pussy",
                    "cn": "[全裸] 无衣装",
                }
            en = f"wearing only {kw}, partially undressed, bare breasts with exposed nipples"
            cn = f"[半裸·{item['cat']}] {item['title']}"
        return {
            "id": item["id"],
            "cat": item["cat"],
            "style": item["source"],
            "adult": item["level"] >= 2 or item["cat"] == "NSFW服装",
            "name": item["title"],
            "tags": item["tags"][:14],
            "image": item["image"],
            "en": en,
            "cn": cn,
        }
    return None


def _draw_mp_pose(mp: dict[str, Any], tier: str, sub: str, poster_mode: bool = False, subject_count: int = 1) -> dict[str, Any] | None:
    items = mp.get("poses") or []
    if not items:
        return None
    if subject_count >= 2 or sub == "couple":
        pool = [x for x in items if "双人" in x["cat"] or "互动" in x["cat"]] or items
    else:
        pool = [x for x in items if "双人" not in x["cat"]] or items
    if tier == "sfw":
        safe = [x for x in pool if not re.search(r"sex|nsfw|pussy|penis|kissing neck|lick|fondl|grope|spread legs|orgasm|ahegao|亲吻脖子|爱抚|舔|跨坐|张开腿|裸", f"{x['title']} {' '.join(x['tags'])}", re.I)]
        if safe:
            pool = safe
    if poster_mode:
        upright = [x for x in pool if not re.search(r"卧|趴|躺|蹲|双人|后入|骑乘", f"{x['cat']} {x['title']}", re.I)]
        if upright:
            pool = upright
    for _ in range(20):
        item = random.choice(pool)
        blob = f"{item['title']} {item['cat']} {' '.join(item['tags'])}"
        if not item["tags"] or _UNDERAGE_BLOCK_RE.search(blob):
            continue
        return {
            "id": item["id"],
            "code": "",
            "cat": item["cat"],
            "system": "新包姿势",
            "name": item["title"],
            "angle": "自然",
            "angleId": "diag",
            "image": item["image"],
            "en": ", ".join(item["tags"][:6]),
            "cn": f"[新包·{item['cat']}] {item['title']}",
        }
    return None


def _draw_mp_scene(mp: dict[str, Any], tier: str, sub: str) -> dict[str, Any] | None:
    items = mp.get("scenes") or []
    if not items:
        return None
    if tier == "sfw":
        pool = [x for x in items if x["level"] == 0 and x["group"] != "nsfw" and "NSFW" not in x["cat"]]
    elif tier == "ecchi":
        pool = [x for x in items if x["level"] <= 2 and "BDSM" not in x["theme"]]
    elif tier == "nsfw":
        pref = [x for x in items if x["level"] >= 2 or x["group"] == "nsfw" or "NSFW" in x["cat"]]
        pool = pref or items
    else:
        pool = items
    if not pool:
        return None
    for _ in range(25):
        item = random.choice(pool)
        blob = f"{item['title']} {item['desc']} {' '.join(item['tags'])}"
        if not item["tags"] or _UNDERAGE_BLOCK_RE.search(blob):
            continue
        en = ", ".join(item["tags"][:14])
        if not en:
            continue
        return {
            "en": en,
            "cn": f"[新包场景·{item['cat']}] {item['title']}",
            "id": item["id"],
            "image": item["image"],
            "source": item["source"],
        }
    return None


def _draw_mp_composition(mp: dict[str, Any], tier: str) -> dict[str, Any] | None:
    items = mp.get("compositions") or []
    if not items:
        return None
    # 优先用简洁的「视角构图」（渡鸦的构图鉴），偶尔搭配「构图风格」
    angles = [x for x in items if x["cat"] == "视角构图"]
    styles = [x for x in items if x["cat"] == "构图风格"]
    pool = angles if (angles and (not styles or random.random() < 0.72)) else (styles or items)
    for _ in range(20):
        item = random.choice(pool)
        en = str(item.get("prompt") or ", ".join(item["tags"][:10])).strip()
        if not en or _UNDERAGE_BLOCK_RE.search(f"{item['title']} {en}"):
            continue
        # 避免「构图风格」超长整段覆盖其他槽位
        if len(en) > 220:
            en = ", ".join(item["tags"][:8])
        lib_tag = item["lib"] or item["cat"]
        return {
            "en": en,
            "cn": f"[新包构图·{lib_tag}] {item['title']}",
            "id": item["id"],
            "image": item["image"],
            "source": item["source"],
        }
    return None


def _fetch_5179_json(rel_url: str, timeout: float = 4.5) -> dict[str, Any]:
    req_url = _lora_menu_base() + rel_url
    try:
        with _open_local(req_url, timeout=timeout) as r:
            return json.loads(r.read(16*1024**2+1).decode("utf-8", "replace"))
    except Exception:
        return {}


def _load_local_libs(force=False):
    with _cache_lock:
        return _load_locked(force)

def _load_locked(force: bool = False) -> dict[str, Any]:
    now = time.time()
    if not force and _MAT_CACHE.get("ready") and _LOCAL_CACHE.get("_stamp") == _material_stamp() and bool(_danbooru_db_path()) == _LOCAL_CACHE.get("has_db") and _LOCAL_CACHE.get("ready") and (now - float(_LOCAL_CACHE.get("ts") or 0)) < 600:
        return _LOCAL_CACHE

    dan_chars_count = 0
    dan_tags_count = 0
    db_path = _danbooru_db_path()
    db_ready = True
    if db_path:
        try:
            with contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
                cur = conn.cursor()
                dan_chars_count = int(cur.execute("SELECT COUNT(*) FROM characters WHERE core_tags IS NOT NULL AND core_tags != ''").fetchone()[0])
                dan_tags_count = int(cur.execute("SELECT COUNT(*) FROM tags").fetchone()[0])

        except Exception:
            db_ready = False

    costumes_adult: list[dict[str, Any]] = []
    costumes_sfw: list[dict[str, Any]] = []
    costumes_total = 0
    complete = True
    for ad_flag, bucket in (("1", costumes_adult), ("0", costumes_sfw)):
        offset = 0
        for _ in range(6):
            d = _fetch_5179_json(f"/api/costumes?style=all&adult={ad_flag}&limit=600&offset={offset}")
            complete = complete and isinstance(d.get("items"),list)
            items = d.get("items") or []
            if not items:
                break
            bucket.extend(items)
            tot = int(d.get("total") or 0)
            offset += len(items)
            if offset >= tot:
                break
    costumes_total = len(costumes_adult) + len(costumes_sfw)

    poses_data = _fetch_5179_json("/api/poses?limit=600")
    poses_items = poses_data.get("items") or []
    poses_systems = {s.get("id"): s for s in (poses_data.get("systems") or []) if s.get("id")}
    pose_views_count = sum(len(x.get("views") or []) for x in poses_items)

    pg_data = _fetch_5179_json("/api/tags/pgcat")
    pgcats = pg_data.get("cats") or []
    pg_tags_count = sum(len(c.get("tags") or []) for c in pgcats)

    prompts_data = _fetch_5179_json("/api/prompts", timeout=6.0)
    prompt_items = prompts_data.get("items") or []
    prompt_total = int(prompts_data.get("total") or len(prompt_items))
    legacy_scenes_count = sum(1 for x in prompt_items if _is_legacy_scene_prompt(x))
    mp = _load_material_pack()
    mp_stats = dict(mp.get("stats") or {})

    result = {
        "ready": True,
        "ts": now,
        "stats": {
            "danbooru_chars": dan_chars_count,
            "danbooru_tags": dan_tags_count,
            "costumes": costumes_total,
            "costumes_adult": len(costumes_adult),
            "costumes_sfw": len(costumes_sfw),
            "poses": len(poses_items),
            "pose_views": pose_views_count,
            "pg_tags": pg_tags_count,
            "prompts": prompt_total,
            "legacy_scenes": legacy_scenes_count,
            **mp_stats,
        },
        "costumes_adult": costumes_adult,
        "costumes_sfw": costumes_sfw,
        "poses": poses_items,
        "poses_systems": poses_systems,
        "pgcats": pgcats,
        "prompt_items": prompt_items,
    }
    if mp.get("ready") and db_ready and complete and all(isinstance(obj.get(key),list) for obj,key in [(poses_data,"items"),(pg_data,"cats"),(prompts_data,"items")]):
        _LOCAL_CACHE.update(result)
        _LOCAL_CACHE["has_db"] = bool(db_path)
        _LOCAL_CACHE["_stamp"] = mp["_stamp"]
    if _LOCAL_CACHE.get("ready"):
        return {**_LOCAL_CACHE, "stats": {**_LOCAL_CACHE["stats"], **mp_stats}}
    return result


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _norm_danbooru_q(text: Any) -> str:
    s = str(text or "").strip().lower().replace("_", " ")
    s = re.sub(r"[:：|｜、/／]", " ", s)
    return re.sub(r"[\s\u3000]+", " ", s).strip()


def _format_danbooru_char(
    cur: sqlite3.Cursor | None,
    rid: int,
    name: str,
    tag: str,
    name_cn: str,
    series: str,
    raw_core_tags: list[str] | str,
    post_count: int,
    tier: str,
    strip_outfit: bool,
    gender_hint: str = "",
    source: str = "local",
    matched: str = "",
) -> dict[str, Any]:
    if isinstance(raw_core_tags, str):
        raw_tags = [t.strip() for t in re.split(r"[,，]", raw_core_tags) if t.strip()]
    else:
        raw_tags = [str(t).strip() for t in (raw_core_tags or []) if str(t).strip()]

    raw_blob = " ".join(raw_tags).lower()
    skip_g = {"1girl", "1boy", "solo", "male focus", "multiple boys", "multiple girls"}
    kept_tags: list[str] = []
    for t in raw_tags:
        tl = t.lower().replace("_", " ")
        if tl in skip_g:
            continue
        if strip_outfit and _OUTFIT_CLASH_RE.search(tl.replace(" ", "_")):
            continue
        if t not in kept_tags:
            kept_tags.append(t)
    if not kept_tags:
        kept_tags = [t for t in raw_tags if t.lower().replace("_", " ") not in skip_g][:6]
    kept_tags = kept_tags[:10]

    cn_map: dict[str, str] = {}
    lookup_keys = [t.lower().replace(" ", "_") for t in kept_tags]
    if cur is not None and lookup_keys:
        try:
            ph = ",".join("?" for _ in lookup_keys)
            for t_key, t_cn in cur.execute(f"SELECT tag, cn FROM tags WHERE tag IN ({ph})", lookup_keys).fetchall():
                if t_key and t_cn:
                    cn_map[t_key] = t_cn
        except Exception:
            pass

    core_cn = [cn_map.get(t.lower().replace(" ", "_"), t) for t in kept_tags]
    is_male = (gender_hint == "male") or (
        gender_hint != "female"
        and bool(re.search(r"\b(?:1boy|male focus)\b", raw_blob))
        and not bool(re.search(r"\b1girl\b", raw_blob))
    )
    actual_gender = "male" if is_male else "female"
    is_adult = tier in ("nsfw", "ecchi")
    if actual_gender == "male":
        adult_prefix = "1boy, solo, adult man in his twenties, " if is_adult else "adult man, "
    else:
        adult_prefix = "1girl, solo, adult woman in her twenties, " if is_adult else "adult woman, "

    disp_name = str(name_cn or name).strip()
    ser_part = f" ({series})" if (series and series.lower() != "original" and series.lower() not in name.lower()) else ""
    en_str = adult_prefix + f"{name}{ser_part}"
    if kept_tags:
        en_str += ", " + ", ".join(kept_tags)
    return {
        "id": rid,
        "tag": tag,
        "name": name,
        "name_cn": disp_name,
        "series": series or "",
        "gender": actual_gender,
        "post_count": int(post_count or 0),
        "tags_en": kept_tags,
        "tags_cn": core_cn,
        "source": source,
        "matched": matched,
        "en": en_str,
        "cn": f"{disp_name}" + (f" ({series})" if series else "") + (f" · {' / '.join(core_cn[:5])}" if core_cn else ""),
    }


def _draw_danbooru_character(tier: str, sub: str, strip_outfit: bool, gender: str = "female", min_post: int = 500) -> dict[str, Any] | None:
    db_path = _danbooru_db_path()
    if not db_path:
        return None
    g_req = (gender or "female").lower()
    mp = max(100, min(5000, int(min_post or 500)))
    try:
        with contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
            cur = conn.cursor()
            if g_req == "male":
                rows = cur.execute(
                    """
                    SELECT id, name, tag, name_cn, series, core_tags, extra_tags, aliases, post_count
                    FROM characters
                    WHERE core_tags IS NOT NULL AND core_tags != ''
                      AND name_cn IS NOT NULL AND name_cn != ''
                      AND post_count >= ?
                      AND core_tags LIKE '%1boy%' AND core_tags NOT LIKE '%1girl%'
                    ORDER BY RANDOM()
                    LIMIT 40
                    """,
                    (min(300, mp),),
                ).fetchall()
            else:
                rows = []
            if not rows:
                rows = cur.execute(
                    """
                    SELECT id, name, tag, name_cn, series, core_tags, extra_tags, aliases, post_count
                    FROM characters
                    WHERE core_tags IS NOT NULL AND core_tags != ''
                      AND name_cn IS NOT NULL AND name_cn != ''
                      AND post_count >= ?
                    ORDER BY RANDOM()
                    LIMIT 90
                    """,
                    (mp,),
                ).fetchall()
            picked = None
            fallback_picked = None
            for r in rows:
                blob = " ".join(str(x or "") for x in r[:8])
                if _UNDERAGE_BLOCK_RE.search(blob):
                    continue
                core_s = str(r[5] or "")
                is_male_row = bool(re.search(r"\b(?:1boy|male focus)\b", core_s, re.I)) and not bool(re.search(r"\b1girl\b", core_s, re.I))
                is_female_row = bool(re.search(r"\b1girl\b", core_s, re.I)) and not bool(re.search(r"\b(?:1boy|male focus)\b", core_s, re.I))
                if g_req == "male":
                    if is_male_row:
                        picked = r
                        break
                    if fallback_picked is None and not is_female_row and re.search(r"\bmale\b", core_s, re.I):
                        fallback_picked = r
                elif g_req == "female":
                    if is_male_row:
                        continue
                    if is_female_row:
                        picked = r
                        break
                    if fallback_picked is None:
                        fallback_picked = r
                else:
                    picked = r
                    break
            if not picked:
                picked = fallback_picked
            if not picked:

                return None
    
            rid, name, tag, name_cn, series, core_tags, _extra_tags, _aliases, post_count = picked
            res = _format_danbooru_char(cur, rid, name, tag, name_cn or name, series or "", core_tags or "", post_count or 0, tier, strip_outfit, gender_hint=(g_req if g_req in ("male", "female") else ""))

        return res
    except Exception:
        return None


def _search_local_danbooru_chars(query: str, limit: int = 10, tier: str = "all", strip_outfit: bool = True) -> list[dict[str, Any]]:
    db_path = _danbooru_db_path()
    q = _norm_danbooru_q(query)
    if not db_path or not q:
        return []
    qt = q.replace(" ", "_")
    qn = _escape_like(q)
    try:
        with contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            scores: dict[int, tuple[int, str]] = {}
    
            def bump(cid: int, sc: int, how: str) -> None:
                old = scores.get(cid)
                if old is None or sc > old[0]:
                    scores[cid] = (sc, how)
    
            for r in cur.execute("SELECT id FROM characters WHERE tag=? OR name=?", (qt, q)):
                bump(int(r["id"]), 1000, "精确")
            for r in cur.execute("SELECT char_id FROM char_alias WHERE alias_norm=?", (q,)):
                bump(int(r["char_id"]), 900, "别名")
            like_p = f"{qn}%"
            for r in cur.execute("SELECT id FROM characters WHERE name LIKE ? ESCAPE '\\' LIMIT 150", (like_p,)):
                bump(int(r["id"]), 700, "前缀")
            for r in cur.execute("SELECT DISTINCT char_id FROM char_alias WHERE alias_norm LIKE ? ESCAPE '\\' LIMIT 150", (like_p,)):
                bump(int(r["char_id"]), 600, "别名前缀")
            if len(q) >= 2:
                sub_p = f"%{qn}%"
                for r in cur.execute("SELECT id FROM characters WHERE name LIKE ? ESCAPE '\\' LIMIT 150", (sub_p,)):
                    bump(int(r["id"]), 400, "包含")
                for r in cur.execute("SELECT DISTINCT char_id FROM char_alias WHERE alias_norm LIKE ? ESCAPE '\\' LIMIT 150", (sub_p,)):
                    bump(int(r["char_id"]), 300, "别名包含")
    
            if not scores:

                return []
            ids = sorted(scores, key=lambda i: (-scores[i][0], i))[: max(limit * 4, 40)]
            ph = ",".join("?" * len(ids))
            raw_rows = list(cur.execute(f"SELECT id, name, tag, name_cn, series, core_tags, extra_tags, aliases, post_count FROM characters WHERE id IN ({ph})", ids).fetchall())
            scored_rows = []
            for r in raw_rows:
                blob = " ".join(str(r[k] or "") for k in ("name", "tag", "name_cn", "core_tags"))
                if _UNDERAGE_BLOCK_RE.search(blob):
                    continue
                sc, how = scores[int(r["id"])]
                if r["name_cn"]:
                    sc += 5
                scored_rows.append((sc, int(r["post_count"] or 0), -len(str(r["name"] or "")), how, r))
            scored_rows.sort(key=lambda x: (-x[0], -x[1], x[2]))
    
            out: list[dict[str, Any]] = []
            plain_cur = conn.cursor()
            for _sc, _pc, _ln, how, r in scored_rows[:limit]:
                core_s = r["core_tags"] or r["extra_tags"] or ""
                out.append(_format_danbooru_char(
                    plain_cur,
                    int(r["id"]),
                    str(r["name"] or ""),
                    str(r["tag"] or ""),
                    str(r["name_cn"] or r["name"] or ""),
                    str(r["series"] or ""),
                    core_s,
                    int(r["post_count"] or 0),
                    tier,
                    strip_outfit,
                    source="local",
                    matched=how,
                ))

        return out
    except Exception:
        return []


def _build_net_opener() -> urllib.request.OpenerDirector:
    proxies = urllib.request.getproxies()
    if proxies.get("http") or proxies.get("https"):
        return urllib.request.build_opener(_NoRedirect())
    for port in (7897, 7890, 10809, 10808, 7891):
        sock = socket.socket()
        sock.settimeout(0.25)
        try:
            sock.connect(("127.0.0.1", port))
            proxy_url = f"http://127.0.0.1:{port}"
            return urllib.request.build_opener(_NoRedirect(),urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
        except Exception:
            pass
        finally:
            sock.close()
    return urllib.request.build_opener(_NoRedirect())


_APPEARANCE_TAG_RE = re.compile(
    r"(?:hair|eyes|ears|tail|wings|horn|halo|ahoge|bangs|braid|ponytail|twintail|"
    r"bun|sidelocks|breasts|skin|freckles|mole|fang|tattoo|mark|heterochromia|blunt|wavy|curly|long|short)",
    re.I,
)
_NOISE_GENERAL_TAGS = {
    "1girl", "1boy", "solo", "2girls", "multiple_girls", "male_focus", "looking_at_viewer",
    "simple_background", "white_background", "transparent_background", "smile", "blush",
    "open_mouth", "closed_eyes", "upper_body", "portrait", "full_body", "cowboy_shot",
    "absurdres", "highres", "lowres", "commentary_request", "translated", "comic", "monochrome",
}


def _net_search_danbooru_sync(query: str, extra_queries: list[str], limit: int, tier: str, strip_outfit: bool) -> tuple[list[dict[str, Any]], list[str], str]:
    opener = _build_net_opener()
    headers = {"User-Agent": "PromptCraft/1.0 (character-lookup)"}
    cands: list[str] = []
    cn_hints: dict[str, str] = {}

    def add_cand(s: str, cn_label: str = "") -> None:
        tok = re.sub(r"[^a-z0-9_()]+", "_", s.strip().lower()).strip("_")
        if tok and tok not in cands:
            cands.append(tok)
            if cn_label:
                cn_hints[tok] = cn_label

    for eq in extra_queries:
        add_cand(eq)

    has_cjk = bool(re.search(r"[\u4e00-\u9fff\u3040-\u30ff]", query))
    if not has_cjk:
        add_cand(query)
    else:
        # 1) Bangumi 查中文/日文名 -> 罗马字
        try:
            req = urllib.request.Request(
                "https://api.bgm.tv/v0/search/characters",
                data=json.dumps({"keyword": query}).encode("utf-8"),
                headers={**headers, "Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req, timeout=5.5) as r:
                bgm = json.loads(r.read(16*1024**2+1).decode("utf-8", "replace"))
            for item in (bgm.get("data") or [])[:4]:
                cn_name = str(item.get("name") or query).strip()
                romaji = ""
                for box in (item.get("infobox") or []):
                    if isinstance(box, dict) and box.get("key") == "简体中文名" and box.get("value"):
                        cn_name = str(box["value"]).strip()
                    if isinstance(box, dict) and isinstance(box.get("value"), list):
                        for sub in box["value"]:
                            if isinstance(sub, dict) and str(sub.get("k") or "") in ("罗马字", "英文名", "Romaji") and sub.get("v"):
                                romaji = str(sub["v"]).strip()
                if romaji:
                    parts = [p for p in re.split(r"\s+", romaji.lower()) if p]
                    add_cand("_".join(parts), cn_name)
                    if len(parts) == 2:
                        add_cand(f"{parts[1]}_{parts[0]}", cn_name)
        except Exception:
            pass
        # 也尝试直接把查询丢给 Danbooru autocomplete（它支持部分日/中别名）
        if query.strip() not in cands:
            cands.append(query.strip())

    # 2) 查询 Danbooru autocomplete (category=4 为官方角色)
    found_tags: list[dict[str, Any]] = []
    seen_tags: set[str] = set()
    for cq in cands[:4]:
        try:
            u = "https://danbooru.donmai.us/autocomplete.json?" + urllib.parse.urlencode({
                "search[query]": cq,
                "search[type]": "tag_query",
                "limit": 12,
            })
            req = urllib.request.Request(u, headers=headers)
            with opener.open(req, timeout=6.0) as r:
                arr = json.loads(r.read(16*1024**2+1).decode("utf-8", "replace"))
            if isinstance(arr, list):
                for item in arr:
                    if not isinstance(item, dict) or int(item.get("category") or 0) != 4:
                        continue
                    tval = str(item.get("value") or item.get("label") or "").strip()
                    if not tval or tval in seen_tags:
                        continue
                    if _UNDERAGE_BLOCK_RE.search(tval):
                        continue
                    seen_tags.add(tval)
                    found_tags.append({
                        "tag": tval,
                        "post_count": int(item.get("post_count") or 0),
                        "cn_hint": cn_hints.get(cq, query if has_cjk else ""),
                    })
        except Exception as e:
            return ([], cands, f"联网请求失败：{e}") if not found_tags else (found_tags, cands, "")

    found_tags.sort(key=lambda x: -int(x["post_count"]))
    top_tags = found_tags[: max(1, min(limit, 5))]
    if not top_tags:
        return ([], cands, "")

    # 3) 并发抓前 5 名角色的 posts.json，提取高频发色/瞳色/耳朵等外貌核心标签与作品名
    def _hydrate(item: dict[str, Any]) -> dict[str, Any] | None:
        tname = item["tag"]
        posts: list[dict[str, Any]] = []
        for q_tags in (f"{tname} solo order:favcount", tname):
            try:
                u = "https://danbooru.donmai.us/posts.json?" + urllib.parse.urlencode({"tags": q_tags, "limit": 4})
                req = urllib.request.Request(u, headers=headers)
                with opener.open(req, timeout=6.0) as r:
                    res = json.loads(r.read(16*1024**2+1).decode("utf-8", "replace"))
                if isinstance(res, list) and res:
                    posts = res
                    break
            except Exception:
                pass
        series_str = ""
        gen_counts: dict[str, int] = {}
        male_votes = 0
        female_votes = 0
        for p in posts:
            if not series_str and p.get("tag_string_copyright"):
                series_str = str(p["tag_string_copyright"]).split()[0].replace("_", " ")
            gtags = str(p.get("tag_string_general") or "").split()
            if "1boy" in gtags and "1girl" not in gtags:
                male_votes += 1
            elif "1girl" in gtags:
                female_votes += 1
            for gt in gtags:
                if gt in _NOISE_GENERAL_TAGS:
                    continue
                gen_counts[gt] = gen_counts.get(gt, 0) + 1

        min_freq = 2 if len(posts) >= 2 else 1
        ranked = sorted(
            [(cnt, 1 if _APPEARANCE_TAG_RE.search(gt) else 0, gt) for gt, cnt in gen_counts.items() if cnt >= min_freq],
            key=lambda x: (-x[1], -x[0], x[2]),
        )
        core_tags = [gt.replace("_", " ") for _c, _app, gt in ranked[:12]]
        gender_hint = "male" if male_votes > female_votes else "female"
        disp_name = tname.replace("_", " ")
        cn_lbl = item.get("cn_hint") or disp_name
        db_path = _danbooru_db_path()
        cur = None
        conn = None
        try:
            if db_path:
                try:
                    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                    cur = conn.cursor()
                except Exception:
                    cur = None
            out_char = _format_danbooru_char(
                cur, 0, disp_name, tname, cn_lbl, series_str, core_tags, item["post_count"],
                tier, strip_outfit, gender_hint=gender_hint, source="online", matched="🌐 联网"
            )
        finally:
            if conn:
                conn.close()

        return out_char

    hydrated: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        for res in ex.map(_hydrate, top_tags):
            if res:
                hydrated.append(res)
    return (hydrated, cands, "")


def _search_local_artists(query: str, limit: int = 12) -> list[dict[str, Any]]:
    q_raw = str(query or "").strip()
    q_norm = _norm_danbooru_q(q_raw)
    if not q_raw:
        return []
    lib = _load_local_libs()
    pgcats = lib.get("pgcats") or []
    art_tags = (next((c for c in pgcats if c.get("id") == "artist"), None) or {}).get("tags") or []
    scored: list[tuple[int, dict[str, Any]]] = []
    by_tag: dict[str, dict[str, Any]] = {}
    q_low = q_raw.lower()
    q_us = q_norm.replace(" ", "_")

    for tg in art_tags:
        t_en = str(tg.get("t") or "").strip()
        t_zh = str(tg.get("zh") or t_en).strip()
        tl = t_en.lower()
        zl = t_zh.lower()
        sc = 0
        if tl == q_low or tl == q_norm or zl == q_low:
            sc = 120
        elif tl.startswith(q_low) or tl.startswith(q_norm) or zl.startswith(q_low):
            sc = 95
        elif q_low in tl or q_norm in tl or q_low in zl:
            sc = 75
        if sc > 0 and not _UNDERAGE_BLOCK_RE.search(t_en + " " + t_zh):
            row = {
                "t": t_en, "tag": t_en, "zh": t_zh, "en": t_en,
                "cn": f"[画师] {t_zh}", "post_count": 9999,
                "source": "local", "matched": "精选画师库",
            }
            by_tag[tl] = row
            scored.append((sc + 500, row))

    db_path = _danbooru_db_path()
    if db_path and (q_us or q_low):
        try:
            with contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
                cur = conn.cursor()
                pat_us = f"%{_escape_like(q_us or q_low)}%"
                pat_cn = f"%{_escape_like(q_low)}%"
                rows = cur.execute(
                    """
                    SELECT tag, cn, post_count
                    FROM tags
                    WHERE category = 1
                      AND (tag LIKE ? ESCAPE '\\' OR cn_norm LIKE ? ESCAPE '\\' OR aliases LIKE ? ESCAPE '\\')
                    ORDER BY CASE WHEN tag = ? THEN 0 WHEN tag LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END, post_count DESC
                    LIMIT 20
                    """,
                    (pat_us, pat_cn, pat_cn, q_us or q_low, f"{_escape_like(q_us or q_low)}%"),
                ).fetchall()

            for r_tag, r_cn, r_pc in rows:
                t_val = str(r_tag or "").strip()
                if not t_val or _UNDERAGE_BLOCK_RE.search(t_val + " " + str(r_cn or "")):
                    continue
                t_en = t_val.replace("_", " ")
                tl = t_en.lower()
                if tl in by_tag or t_val.lower() in by_tag:
                    continue
                zh_val = str(r_cn or "").strip() or t_en
                row = {
                    "t": t_en, "tag": t_val, "zh": zh_val, "en": t_en,
                    "cn": f"[画师] {zh_val}", "post_count": int(r_pc or 0),
                    "source": "local", "matched": "Danbooru画师",
                }
                by_tag[tl] = row
                scored.append((int(r_pc or 0) // 100 + (60 if t_val.lower().startswith(q_us or q_low) else 20), row))
        except Exception:
            pass

    scored.sort(key=lambda x: -x[0])
    return [r for _, r in scored[:limit]]


def _net_search_artists_sync(query: str, extra_queries: list[str], limit: int = 8) -> tuple[list[dict[str, Any]], str]:
    proxy_url = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy") or "http://127.0.0.1:7897"
    try:
        opener = urllib.request.build_opener(_NoRedirect(),urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    except Exception:
        opener = urllib.request.build_opener(_NoRedirect())
    headers = {"User-Agent": "AstrBotPromptCraft/1.0 (+artist-search)", "Accept": "application/json"}
    cands: list[str] = []
    for raw in [*extra_queries, query]:
        s = str(raw or "").strip()
        if s and s not in cands:
            cands.append(s)

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for cq in cands[:4]:
        try:
            u = "https://danbooru.donmai.us/autocomplete.json?" + urllib.parse.urlencode({
                "search[query]": cq.replace(" ", "_"),
                "search[type]": "tag_query",
                "limit": 15,
            })
            req = urllib.request.Request(u, headers=headers)
            with opener.open(req, timeout=6.0) as r:
                arr = json.loads(r.read(16*1024**2+1).decode("utf-8", "replace"))
            if isinstance(arr, list):
                for it in arr:
                    if not isinstance(it, dict) or int(it.get("category") or 0) != 1:
                        continue
                    tval = str(it.get("value") or it.get("label") or "").strip()
                    if not tval or tval.lower() in seen or _UNDERAGE_BLOCK_RE.search(tval):
                        continue
                    seen.add(tval.lower())
                    t_en = tval.replace("_", " ")
                    items.append({
                        "t": t_en, "tag": tval, "zh": query if re.search(r"[\u4e00-\u9fff]", query) else t_en,
                        "en": t_en, "cn": f"[画师] {t_en}",
                        "post_count": int(it.get("post_count") or 0),
                        "source": "online", "matched": "🌐联网",
                    })
        except Exception as e:
            return ([], f"联网请求失败：{e}") if not items else (items[:limit], "")
    items.sort(key=lambda x: -int(x.get("post_count") or 0))
    return items[:limit], ""


async def _handle_artist_search(raw_query: str, context: Any) -> tuple[int, str, bytes]:
    import asyncio
    qs = urllib.parse.parse_qs(raw_query)
    q = (qs.get("q") or [""])[0].strip()
    online_mode = (qs.get("online") or ["auto"])[0].lower()
    if not q:
        return 400, "application/json; charset=utf-8", json.dumps({"ok": False, "error": "请输入画师名或英文 Tag"}, ensure_ascii=False).encode("utf-8")

    local_items = await asyncio.to_thread(_search_local_artists, q, 10)
    should_net = (online_mode == "1") or (online_mode == "auto" and not local_items)
    online_items: list[dict[str, Any]] = []
    net_err = ""
    if should_net:
        extra: list[str] = []
        prefer_id = (qs.get("provider_id") or [""])[0].strip()
        if re.search(r"[\u4e00-\u9fff]", q) and context is not None:
            try:
                t_provs, _ = _sorted_text_providers(context, prefer_id)
                for prov in t_provs[:2]:
                    try:
                        resp = await asyncio.wait_for(
                            prov.text_chat(
                                prompt=f"把画师名称「{q}」转换成最常见、最准确的 Danbooru 英文画师 tag（如 新海诚 -> makoto_shinkai，岸田梅尔 -> kishida_mel，望月けい -> mochizuki_kei）。只输出 JSON 字符串数组（1~3个，全小写下划线），不要多余文字。",
                                session_id=uuid.uuid4().hex,
                            ),
                            timeout=12.0,
                        )
                        txt = (getattr(resp, "completion_text", None) or "").strip()
                        arr = _model_json(txt, list)
                        if arr:
                            extra = [str(x).strip() for x in arr if str(x).strip()][:3]
                            break
                    except Exception:
                        continue
            except Exception:
                pass
        for eq in extra:
            for loc in await asyncio.to_thread(_search_local_artists, eq, 6):
                if all(loc["tag"].lower() != x["tag"].lower() for x in local_items):
                    local_items.append(loc)
        online_items, net_err = await asyncio.to_thread(_net_search_artists_sync, q, extra, 8)

    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    first = online_items if online_mode == "1" else local_items
    second = local_items if online_mode == "1" else online_items
    for it in [*first, *second]:
        k = str(it.get("tag") or it.get("t") or "").lower()
        if not k or k in seen:
            continue
        seen.add(k)
        merged.append(it)
    return 200, "application/json; charset=utf-8", json.dumps({
        "ok": True,
        "items": merged[:12],
        "local_count": len(local_items),
        "online_count": len(online_items),
        "online_tried": should_net,
        "error": net_err if (not merged and net_err) else "",
    }, ensure_ascii=False).encode("utf-8")


async def _handle_char_search(raw_query: str, context: Any) -> tuple[int, str, bytes]:
    import asyncio
    qs = urllib.parse.parse_qs(raw_query)
    q = (qs.get("q") or [""])[0].strip()
    online_mode = (qs.get("online") or ["auto"])[0].lower()
    tier = (qs.get("tier") or ["all"])[0].lower()
    strip_outfit = (qs.get("strip_outfit") or ["1"])[0] not in ("0", "false")
    if not q:
        return 400, "application/json; charset=utf-8", json.dumps({"ok": False, "error": "请输入角色名或 Tag"}, ensure_ascii=False).encode("utf-8")

    local_items = await asyncio.to_thread(_search_local_danbooru_chars, q, 8, tier, strip_outfit)
    should_net = (online_mode == "1") or (online_mode == "auto" and not local_items)
    online_items: list[dict[str, Any]] = []
    net_err = ""
    extra_cands: list[str] = []

    if should_net:
        online_items, _cands, net_err = await asyncio.to_thread(_net_search_danbooru_sync, q, [], 6, tier, strip_outfit)
        # 若中文经 Bangumi 仍未搜到且配了大模型，让 AstrBot 模型把中文角色名翻成官方英文 Danbooru tag 再搜
        if not online_items and re.search(r"[\u4e00-\u9fff]", q) and context is not None:
            prefer_id = (qs.get("provider_id") or [""])[0].strip()
            try:
                t_provs, _ = _sorted_text_providers(context, prefer_id)
                for prov in t_provs[:2]:
                    try:
                        resp = await asyncio.wait_for(
                            prov.text_chat(
                                prompt=f"把二次元角色中文名「{q}」转换成最准确、最常见的 Danbooru 英文角色 tag（例如 芙莉莲 -> frieren，千早爱音 -> chihaya_anon，芙宁娜 -> furina_(genshin_impact)）。只输出 JSON 字符串数组（1~3个，全小写下划线），不要多余文字。",
                                session_id=uuid.uuid4().hex,
                            ),
                            timeout=12.0,
                        )
                        txt = (getattr(resp, "completion_text", None) or "").strip()
                        arr = _model_json(txt, list)
                        if arr:
                            extra_cands = [str(x).strip() for x in arr if str(x).strip()][:3]
                            break
                    except Exception:
                        continue
            except Exception:
                pass
            if extra_cands:
                online_items, _cands, net_err = await asyncio.to_thread(_net_search_danbooru_sync, q, extra_cands, 6, tier, strip_outfit)

    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    first_list = online_items if online_mode == "1" else local_items
    second_list = local_items if online_mode == "1" else online_items
    for it in [*first_list, *second_list]:
        tk = str(it.get("tag") or it.get("name") or "").lower()
        if not tk or tk in seen:
            continue
        seen.add(tk)
        merged.append(it)

    return 200, "application/json; charset=utf-8", json.dumps({
        "ok": True,
        "items": merged[:12],
        "local_count": len(local_items),
        "online_count": len(online_items),
        "online_tried": should_net,
        "error": net_err if (not merged and net_err) else "",
    }, ensure_ascii=False).encode("utf-8")


_POSE_TERM_MAP = [
    ("骑乘位", "cowgirl straddling pose, leaning over viewer"),
    ("正常位", "lying on her back with legs parted toward viewer"),
    ("传教士", "reclining face-up with thighs open"),
    ("后入位", "on all fours with back arched, hips lifted toward viewer"),
    ("背向", "facing away and looking back over her shoulder"),
    ("跪立", "kneeling gracefully with spine arched"),
    ("四肢着地", "on hands and knees, torso angled dynamically"),
    ("侧卧", "reclining gracefully on one side with one leg bent"),
    ("趴卧", "lying stomach-down propped lightly on elbows"),
    ("单膝", "one knee raised playfully while leaning back"),
    ("后仰", "leaning back supported on hands"),
    ("坐姿", "seated with relaxed natural posture"),
    ("侧坐", "seated sideways with legs tucked to one side"),
    ("站姿", "standing poised with shifted weight"),
    ("立位", "standing close with upright posture"),
    ("蹲姿", "squatting low with knees bent"),
    ("前倾", "leaning forward toward the camera"),
    ("扭身", "twisting torso dynamically to glance back"),
    ("挤胸", "leaning forward pressing arms inward to accentuate cleavage"),
    ("贴脸", "close upper-body framing near the lens"),
    ("双人", "two adult figures in intimate close proximity"),
    ("可爱", "playful expressive tilt of head and hands"),
    ("性感", "alluring confident posture accentuating body curves"),
    ("大胆", "bold open posture facing the viewer"),
]
_VIEW_ANGLE_MAP = {
    "front": "front-facing camera angle",
    "diag": "three-quarter diagonal camera angle",
    "side": "side profile camera angle",
    "high": "high-angle camera looking down",
    "low": "low-angle camera looking up",
}


def _draw_costume(lib: dict[str, Any], tier: str, sub: str, gender: str = "female") -> dict[str, Any] | None:
    mp = _load_material_pack()
    if mp.get("outfits") and random.random() < 0.45:
        mp_hit = _draw_mp_outfit(mp, tier, sub, gender)
        if mp_hit:
            return mp_hit
    if (gender or "").lower() == "male":
        all_sfw = lib.get("costumes_sfw") or []
        neutral_pool = [
            x for x in all_sfw
            if not re.search(r"bikini|swimsuit|lingerie|bra|panties|skirt|dress|stocking|sailor|maid|bunny|camisole|halter|corset|choker|lace|heels|pumps|blouse|sandals|ribbon|mini.?bag|handbag|比基尼|泳衣|半身裙|连衣裙|长筒袜|女仆|兔女郎|胸衣|内衣|吊带|蕾丝|高跟|单鞋|女鞋|丝带|衬衫裙", f"{x.get('cat','')} {x.get('name','')} {x.get('kw','')}", re.I)
        ]
        pool = neutral_pool or all_sfw
    elif tier == "sfw":
        pool = lib.get("costumes_sfw") or []
    elif tier == "nsfw":
        ad = lib.get("costumes_adult") or []
        if sub == "fetish":
            pref = [x for x in ad if any(k in (x.get("cat") or "") for k in ("内衣", "性感", "泳装", "派对"))]
            pool = pref or ad or (lib.get("costumes_sfw") or [])
        else:
            # 成人向默认剔除开衫/外套/百褶裙/连衣裙等包覆性强的服装，保留露肤/内衣/比基尼系
            bare_pref = [
                x for x in ad
                if not re.search(r"\b(?:cardigan|jacket|coat|sweater|pleated_skirt|pleated skirt|robe|apron|shirt|dress|shorts|jeans|trousers)\b|开衫|罩衫|夹克|风衣|百褶裙|围裙|长裤", f"{x.get('name','')} {x.get('kw','')} {x.get('kwOrig','')}", re.I)
            ]
            pool = bare_pref or ad or (lib.get("costumes_sfw") or [])
    elif tier == "ecchi":
        ad = lib.get("costumes_adult") or []
        sf = [x for x in (lib.get("costumes_sfw") or []) if any(k in (x.get("cat") or "") for k in ("内衣", "泳装", "性感", "派对"))]
        pool = ad + sf or (lib.get("costumes_sfw") or [])
    else:
        pool = (lib.get("costumes_adult") or []) + (lib.get("costumes_sfw") or [])

    if not pool:
        return None
    if (gender or "").lower() != "male" and tier == "nsfw" and sub in ("fetish", "bondage", "solo"):
        pref = [x for x in pool if any(k in (x.get("cat") or "") for k in ("内衣", "性感", "泳装", "派对"))]
        if pref:
            pool = pref

    for _ in range(25):
        item = random.choice(pool)
        blob = f"{item.get('name', '')} {item.get('kw', '')} {' '.join(item.get('tags') or [])}"
        if _UNDERAGE_BLOCK_RE.search(blob):
            continue
        kw = (item.get("kw") or item.get("kwOrig") or "").strip()
        if not kw:
            continue
        en = f"wearing {kw}"
        cn = f"[{item.get('cat', '衣装')}] {item.get('name', '')}"
        if tier == "nsfw" and sub not in ("fetish", "bondage") and (gender or "").lower() != "male":
            # 成人向默认走半裸/全裸，避免“抽到的衣装把整个人包住”
            if random.random() < 0.35:
                return {
                    "id": "nude",
                    "cat": "全裸",
                    "style": "",
                    "adult": True,
                    "name": "无衣装",
                    "tags": [],
                    "en": "completely nude, bare breasts with exposed nipples, bare pussy",
                    "cn": "[全裸] 无衣装",
                }
            en = f"wearing only {kw}, bra pulled down, bare breasts with exposed nipples, partially undressed"
            cn = f"[半裸] {item.get('name', '')}"
        return {
            "id": item.get("id", ""),
            "cat": item.get("cat", ""),
            "style": item.get("style", ""),
            "adult": bool(item.get("adult")),
            "name": item.get("name", ""),
            "tags": item.get("tags") or [],
            "en": en,
            "cn": cn,
        }
    return None


def _draw_pose(lib: dict[str, Any], tier: str, sub: str, poster_mode: bool = False, subject_count: int = 1, gender_mode: str = "female") -> dict[str, Any] | None:
    mp = _load_material_pack()
    if mp.get("poses") and random.random() < 0.50:
        mp_hit = _draw_mp_pose(mp, tier, sub, poster_mode=poster_mode, subject_count=subject_count)
        if mp_hit:
            return mp_hit
    poses = lib.get("poses") or []
    if not poses:
        return None
    if tier == "sfw":
        pool = [p for p in poses if p.get("systemId") in ("full", "bust")]
    elif tier == "ecchi":
        pool = [p for p in poses if p.get("systemId") in ("sexy", "bust", "full")]
    elif tier == "nsfw":
        # 严格从成人姿势池（sexy/pair）抽取，不再混入 SFW 站姿 full/bust
        if sub == "couple" or subject_count >= 2:
            pool = [p for p in poses if p.get("systemId") == "pair"] or [p for p in poses if p.get("systemId") == "sexy"]
        else:
            pool = [p for p in poses if p.get("systemId") == "sexy"] or [p for p in poses if p.get("systemId") == "pair"]
    else:
        pool = poses

    pool = pool or poses
    if subject_count >= 2 and gender_mode in ("mixed", "male"):
        non_yuri = [p for p in pool if not re.search(r"百合|双女|姐妹|yuri", f"{p.get('cat', '')} {p.get('name', '')}", re.I)]
        if non_yuri:
            pool = non_yuri
    if poster_mode:
        # 塔罗/海报/杂志封面对称框内过滤容易掰歪构图的地面躺/趴/后入/M字蹲姿势
        clash_re = re.compile(r"躺|趴|仰卧|侧卧|俯卧|四肢|后入|骑乘|蹲|M字|足交|倒立|劈叉")
        upright = [
            p for p in pool
            if not clash_re.search(f"{p.get('cat', '')} {p.get('name', '')} {p.get('system', '')}")
        ]
        if upright:
            pool = upright

    item = random.choice(pool)
    views = item.get("views") or []
    if poster_mode and views:
        front_views = [v for v in views if v.get("angleId") in ("front", "diag")]
        view = random.choice(front_views or views)
    else:
        view = random.choice(views) if views else {}
    angle_id = view.get("angleId") or ("front" if poster_mode else "diag")
    angle_cn = view.get("angle") or ("正面" if poster_mode else "斜侧")

    raw_cn = f"{item.get('cat', '')} {item.get('name', '')} {item.get('system', '')}"
    phrases: list[str] = []
    for k, en_v in _POSE_TERM_MAP:
        if k in raw_cn and en_v not in phrases:
            phrases.append(en_v)
    if not phrases:
        phrases.append("standing gracefully side by side" if poster_mode and subject_count >= 2 else ("poised symmetrical upper-body posture" if poster_mode else "dynamic expressive body posture"))
    ang_en = "" if poster_mode else _VIEW_ANGLE_MAP.get(angle_id, "three-quarter diagonal camera angle")
    en_out = ", ".join(phrases[:2]) + (f", {ang_en}" if ang_en else "")

    return {
        "id": item.get("id", ""),
        "code": item.get("code", ""),
        "cat": item.get("cat", ""),
        "system": item.get("system", ""),
        "name": item.get("name", ""),
        "angle": angle_cn,
        "angleId": angle_id,
        "en": en_out,
        "cn": f"[{item.get('cat', '姿势')}/{angle_cn}视角] {item.get('name', '')}",
    }


def _draw_pg_tags(lib: dict[str, Any], tier: str, sub: str, subject_count: int = 1, gender_mode: str = "female", male_count: int = 0, female_count: int = 1, has_pose: bool = False, has_costume: bool = False) -> list[dict[str, str]]:
    pgcats = lib.get("pgcats") or []
    by_id = {c.get("id"): c for c in pgcats if c.get("id")}
    allow_male_tags = (gender_mode in ("mixed", "male")) or (sub == "couple")
    if tier == "sfw":
        wanted_ids = ["pose", "expression", "environment", "props", "weather", "lighting"]
    elif tier == "ecchi":
        wanted_ids = ["pose", "expression", "nsfw_cloth", "nsfw_expr", "environment"]
    elif tier == "nsfw":
        sub_map = {
            "solo": ["nsfw_nude", "nsfw_pose", "nsfw_expr", "nsfw_fluid"],
            "bondage": ["nsfw_kink", "nsfw_expr", "nsfw_pose", "nsfw_fluid"],
            "venue": ["nsfw_scene", "environment", "nsfw_cloth", "nsfw_expr"],
            "couple": ["nsfw_sex", "nsfw_multi", "nsfw_pose", "nsfw_fluid"],
            "fetish": ["nsfw_cloth", "nsfw_body", "nsfw_kink", "nsfw_expr"],
            "fantasy": ["nsfw_monster", "nsfw_kink", "nsfw_expr", "nsfw_fluid"],
        }
        if subject_count <= 1:
            default_nsfw = ["nsfw_nude", "nsfw_pose", "nsfw_expr", "nsfw_fluid", "nsfw_body", "nsfw_kink"]
        elif gender_mode == "mixed":
            default_nsfw = ["nsfw_sex", "nsfw_multi", "nsfw_pose", "nsfw_fluid", "nsfw_expr"]
        else:
            default_nsfw = ["nsfw_sex", "nsfw_nude", "nsfw_pose", "nsfw_fluid", "nsfw_kink", "nsfw_expr"]
        wanted_ids = list(sub_map.get(sub) or default_nsfw)
    else:
        wanted_ids = ["pose", "expression", "environment", "nsfw_cloth", "nsfw_expr", "props"]

    if subject_count <= 1:
        wanted_ids = [cid for cid in wanted_ids if cid not in ("nsfw_multi", "nsfw_sex")]
        if not wanted_ids:
            wanted_ids = ["nsfw_nude", "nsfw_pose", "nsfw_expr", "nsfw_fluid"]

    picked: list[dict[str, str]] = []
    if tier != "nsfw":
        random.shuffle(wanted_ids)
    else:
        # NSFW 保底按权重顺位：先性行为/裸露/体位，再随机补足，防止只抽到温柔边角词
        head = wanted_ids[:2]
        tail = wanted_ids[2:]
        random.shuffle(tail)
        wanted_ids = head + tail
    max_tags = 4 if tier == "nsfw" else 3
    for cid in wanted_ids:
        cat_obj = by_id.get(cid)
        if not cat_obj:
            continue
        tags = cat_obj.get("tags") or []
        for _ in range(15):
            if not tags:
                break
            tg = random.choice(tags)
            t_en = str(tg.get("t") or "").strip()
            t_zh = str(tg.get("zh") or "").strip()
            blob = t_en + " " + t_zh
            if not t_en or _UNDERAGE_BLOCK_RE.search(blob):
                continue
            # 语义词包剔除与镜头景别/场景/单人冲突的碎片词（如 half body / outdoors / partner），防止打架崩坏
            if re.search(r"\b(?:half\s*body|upper\s*body|lower\s*body|full\s*body|cowboy\s*shot|close-?up|portrait|from\s+(?:behind|above|below|side)|outdoors|indoors|simple\s+background|white\s+background)\b", t_en, re.I):
                continue
            # 严格按题材卡人数、性别、姿势与衣装状态过滤，避免词包与主体/姿势/服装打架
            if has_pose and re.search(r"\b(?:curled up|lying|on back|on stomach|all fours|standing|kneeling|sitting|seated|squatting|leaning forward|bent over|arched back|face down)\b|躺|趴|跪|坐|蹲|站|弯腰", blob, re.I):
                continue
            if has_costume and re.search(r"\b(?:completely nude|naked|nude|no bra|no panties|topless|bottomless)\b|全裸|无内衣|没穿", blob, re.I):
                continue
            if subject_count <= 1:
                if re.search(r"\b(?:threesome|foursome|fivesome|orgy|gangbang|pile|variety of girls|mmf|ffm|fmf|dp|double penetration|spitroast|full nelson|piledriver|daisy chain|sixty-nine|69|cunnilingus|fellatio|paizuri|irrumatio|footjob|handjob|titjob|vaginal|anal|sex|mutual|boy on boy|girl on girl|group(?:\s+sex)?|2girls|3girls|4girls|2boys|yuri|yaoi|bara|furry|multiple|hetero|couple|pair|partner|other)\b|双人|多人|两男|两女|三P|三人|百合|老汉推车|性交|口交|足交|乳交|手淫他人|体位", blob, re.I):
                    continue
                if gender_mode != "male" and re.search(r"\b(?:1boy|penis)\b|男性", blob, re.I):
                    continue
                if gender_mode == "male" and re.search(r"\b(?:1girl|breasts|pussy|vaginal)\b|乳|阴蒂|女性", blob, re.I):
                    continue
            elif subject_count == 2:
                if re.search(r"\b(?:threesome|foursome|fivesome|mmf|ffm|fmf|orgy|gangbang|pile|variety of girls|crowd|group(?:\s+sex)?|3girls|4girls|3boys|multiple|harem|dp|double penetration)\b|三人|四人|多人|两男一女|两女一男|后宫|人群", blob, re.I):
                    continue
            elif subject_count == 3 and gender_mode == "mixed":
                if female_count == 2 and male_count == 1 and re.search(r"\bmmf\b|两男一女", blob, re.I):
                    continue
                if female_count == 1 and male_count == 2 and re.search(r"\bffm\b|两女一男", blob, re.I):
                    continue
            if gender_mode == "mixed" and subject_count >= 2:
                if re.search(r"\b(?:yuri|yaoi|bara|furry|2girls|2boys|boy on boy|girl on girl|harem|dickgirl|futanari|shemale)\b|百合|男同|兽人|后宫|扶她", blob, re.I):
                    continue
            elif gender_mode == "male":
                if re.search(r"\b(?:1girl|2girls|yuri|breasts|pussy|vaginal|furry)\b|百合|乳|女性", blob, re.I):
                    continue
            elif tier == "nsfw" and not allow_male_tags and re.search(r"\b(?:1boy|penis|yaoi|bara|furry)\b|男性", blob, re.I):
                continue
            if any(x["t"] == t_en for x in picked):
                continue
            picked.append({"t": t_en, "zh": t_zh or t_en, "cat": cat_obj.get("name", cid)})
            break
        if len(picked) >= max_tags:
            break
    return picked


def _draw_local_prompt(lib: dict[str, Any], tier: str, sub: str, subject_count: int = 1, gender_mode: str = "female", has_pose: bool = False, has_costume: bool = False) -> dict[str, Any] | None:
    items = lib.get("prompt_items") or []
    if not items:
        return None
    want_hetero = (gender_mode == "mixed" and subject_count >= 2)
    want_male = (gender_mode == "male")
    if tier in ("sfw", "ecchi"):
        pool = [
            x for x in items
            if not _UNDERAGE_BLOCK_RE.search(f"{x.get('n', '')} {x.get('c', '')}")
            and not _NSFW_PROMPT_NOISE_RE.search(f"{x.get('n', '')} {x.get('c', '')}")
        ]
    elif tier == "nsfw":
        sub_kw = {
            "bondage": ("束缚", "自慰玩具"),
            "couple": ("有男性", "百合", "双人"),
            "venue": ("公共", "户外", "室内"),
            "solo": ("自慰玩具", "裸", "私处", "高潮"),
            "fetish": ("黑丝", "旗袍", "内衣", "泳装", "修女", "制服"),
            "fantasy": ("东方", "Fate", "原神", "碧蓝", "魔"),
        }.get(sub, ())
        nsfw_item_re = re.compile(r"裸|私处|高潮|性爱|自慰|束缚|口交|后入|骑乘|内衣|情趣|痴女|调教|色情|nsfw|explicit|nude", re.I)
        if want_hetero:
            pref = [
                x for x in items
                if not _UNDERAGE_BLOCK_RE.search(f"{x.get('n', '')} {x.get('c', '')}")
                and not re.search(r"furry|兽人|男同|yaoi|bara|百合|yuri", f"{x.get('c', '')} {x.get('n', '')}", re.I)
                and ("有男性" in str(x.get("c") or "") or "有男性" in str(x.get("n") or "") or re.search(r"性爱|口交|后入|骑乘", f"{x.get('c', '')} {x.get('n', '')}"))
            ]
        elif want_male:
            pref = [
                x for x in items
                if not _UNDERAGE_BLOCK_RE.search(f"{x.get('n', '')} {x.get('c', '')}")
                and not re.search(r"furry|兽人|百合|yuri", f"{x.get('c', '')} {x.get('n', '')}", re.I)
                and "有男性" in f"{x.get('c', '')} {x.get('n', '')}"
            ]
        else:
            pref = [
                x for x in items
                if not _UNDERAGE_BLOCK_RE.search(f"{x.get('n', '')} {x.get('c', '')}")
                and (sub == "couple" or ("有男性" not in str(x.get("c") or "") and "有男性" not in str(x.get("n") or "")))
                and not re.search(r"furry|兽人|男同|yaoi|bara", f"{x.get('c', '')} {x.get('n', '')}", re.I)
                and (subject_count >= 2 or not re.search(r"百合|双人|多人|群像", f"{x.get('c', '')} {x.get('n', '')}"))
                and (nsfw_item_re.search(f"{x.get('c', '')} {x.get('n', '')}") or (sub_kw and any(k in f"{x.get('c', '')} {x.get('n', '')}" for k in sub_kw)))
            ]
        if not pref:
            pref = [
                x for x in items
                if not _UNDERAGE_BLOCK_RE.search(f"{x.get('n', '')} {x.get('c', '')}")
                and (want_hetero or want_male or sub == "couple" or ("有男性" not in str(x.get("c") or "") and "有男性" not in str(x.get("n") or "")))
            ]
        pool = pref or items
    else:
        pool = [
            x for x in items
            if (want_hetero or want_male or subject_count >= 2 or not re.search(r"有男性|百合|双人|多人", f"{x.get('c', '')} {x.get('n', '')}"))
            and (not want_hetero or not re.search(r"百合|yuri|男同", f"{x.get('c', '')} {x.get('n', '')}", re.I))
        ] or items

    if not pool:
        pool = items

    _CHAR_SERIES_SEG_RE = re.compile(
        r"\([^)]+\)|\b(?:1girl|1boy|2girls|2boys|3girls|multiple|solo|male_focus|furry|dog_boy|cat_boy|mature_male|muscular_male|yuri|hetero|threesome|foursome|orgy|gangbang|group_sex|"
        r"pokemon|genshin|blue_archive|hololive|touhou|fate|azur_lane|arknights|vocaloid|kantai_collection|"
        r"upper_body|upper\s+body|lower_body|lower\s+body|cowboy_shot|cowboy\s+shot|portrait|full_body|full\s+body|close-?up|dutch_angle|from_above|from_below|from_behind|from_side)\b",
        re.I,
    )
    # 剔除参考词条里的外貌/发色/瞳色/兽耳/固定服饰特征，防止与锁定角色或题材卡跨格角色冲突
    _APPEARANCE_NOISE_RE = re.compile(
        r"\b(?:"
        r"(?:blonde|black|brown|white|silver|grey|gray|red|pink|blue|green|purple|orange|aqua|multicolored|two-tone|streaked|gradient)\s+hair|"
        r"(?:short|long|very_long|very\s+long|medium|absurdly_long|curly|wavy|messy|spiky|straight)\s+hair|"
        r"twintails|ponytail|side_ponytail|side\s+ponytail|bun|double_bun|braid|braids|twin_braids|hime_cut|hime\s+cut|ahoge|bangs|blunt_bangs|sidelocks|drill_hair|bob_cut|"
        r"(?:blue|red|green|brown|purple|yellow|golden|amber|pink|orange|aqua|grey|gray|black|heterochromia)\s+eyes|"
        r"hair_ornament|hair\s+ornament|hair_ribbon|hair\s+ribbon|hairclip|hair_flower|"
        r"(?:cat|dog|fox|wolf|rabbit|bunny|horse|animal|pointy|elf|demon)\s*(?:ears|tail|horns|wings)|"
        r"halo|horns|wings|tail|freckles|mole_under_eye|scar|dark_skin|tan|tanned|pale_skin|"
        r"school_uniform|school\s+uniform|sailor_uniform|sailor\s+uniform|serafuku|blazer|kimono|yukata|maid|shrine_maiden|miko|"
        r"dress|blouse|pants|shorts|thighhighs|pantyhose|stockings|kneehighs|socks|jacket|coat|cardigan|sweater|hoodie|apron|gloves|shoes|boots|hat|cap|glasses|long\s+sleeves|short\s+sleeves|sleeveless|"
        r"flat_chest|flat\s+chest|small_breasts|small\s+breasts|medium_breasts|medium\s+breasts|large_breasts|large\s+breasts|huge_breasts|gigantic_breasts|petite|loli"
        r")\b|^(?:[\w\-]+\s+)?(?:shirt|skirt|bra|panties|bikini|swimsuit)$",
        re.I,
    )
    _POSTURE_CLASH_RE = re.compile(r"\b(?:sitting|seated|lying|reclining|kneeling|standing|squatting|curled_up|curled up|on_back|on_stomach|all_fours|all fours)\b", re.I)
    _NUDE_CLASH_RE = re.compile(r"\b(?:nude|naked|completely_nude|completely nude|no_bra|no bra|no_panties|no panties|topless|bottomless)\b", re.I)
    for _ in range(25):
        cand = random.choice(pool)
        nm = cand.get("n") or ""
        if not nm or _UNDERAGE_BLOCK_RE.search(nm + " " + (cand.get("c") or "")):
            continue
        full = _fetch_5179_json("/api/prompt?name=" + urllib.parse.quote(nm), timeout=3.5)
        val = str(full.get("value") or "").strip()
        zh = str(full.get("zh") or "").strip()
        if not val or _UNDERAGE_BLOCK_RE.search(val + " " + zh):
            continue
        if tier in ("sfw", "ecchi") and _NSFW_PROMPT_NOISE_RE.search(val + " " + zh):
            continue
        if subject_count <= 1 and re.search(r"\b(?:2girls|3girls|1boy|2boys|threesome|orgy|gangbang|yuri|hetero|multiple\s+girls|partner(?:'s)?|someone(?:'s)?|another\s+person|couple|pair)\b|有男性|双人|多人", val + " " + zh, re.I):
            if not (want_male and re.search(r"\b1boy\b", val, re.I) and not re.search(r"\b(?:1girl|2girls|yuri|partner)\b", val, re.I)):
                continue
        if tier == "nsfw":
            if not want_hetero and not want_male and sub != "couple" and re.search(r"\b(?:1boy|male focus|furry male|dog boy|bara)\b|有男性", val + " " + zh, re.I):
                continue
            if want_hetero and re.search(r"\b(?:yuri|2girls|yaoi|bara|furry)\b|百合", val + " " + zh, re.I):
                continue
            if not _NSFW_PROMPT_NOISE_RE.search(val + " " + zh):
                continue

        segs = [s.strip() for s in re.split(r"[,;\n]", val) if len(s.strip()) >= 2]
        clean_segs: list[str] = []
        for s in segs:
            if _BOILERPLATE_TAG_RE.match(s) or _UNDERAGE_BLOCK_RE.search(s):
                continue
            # 剔除原词条里的无关角色名/版权名/男性兽人与发色瞳色等固定外貌特征，避免污染锁定角色一致性
            if _CHAR_SERIES_SEG_RE.search(s) or _APPEARANCE_NOISE_RE.search(s):
                continue
            if has_pose and _POSTURE_CLASH_RE.search(s):
                continue
            if has_costume and _NUDE_CLASH_RE.search(s):
                continue
            if want_male and re.search(r"\b(?:breasts|pussy|vaginal|cleavage)\b", s, re.I):
                continue
            if tier in ("sfw", "ecchi") and _NSFW_PROMPT_NOISE_RE.search(s):
                continue
            if re.search(r"^(?:outdoors|indoors|mirror|bedroom|bathroom|classroom|day|night|sunny|looking\s+at\s+viewer|breasts|ass|thighs)$", s, re.I):
                continue
            clean_segs.append(s)
            if len(clean_segs) >= 7:
                break
        if not clean_segs:
            continue
        return {
            "name": nm,
            "cat": cand.get("c") or full.get("cat") or "",
            "en": ", ".join(clean_segs),
            "zh": zh[:90] + ("…" if len(zh) > 90 else ""),
            "cn": f"[{cand.get('c') or '提示词库'}] {nm}",
        }
    return None


def _draw_world(lib: dict[str, Any], tier: str, sub: str) -> dict[str, Any] | None:
    mp = _load_material_pack()
    if mp.get("scenes") and random.random() < 0.65:
        mp_hit = _draw_mp_scene(mp, tier, sub)
        if mp_hit:
            return mp_hit
    pgcats = lib.get("pgcats") or []
    by_id = {c.get("id"): c for c in pgcats if c.get("id")}
    envs = (by_id.get("environment") or {}).get("tags") or []
    weathers = (by_id.get("weather") or {}).get("tags") or []
    nsfw_scenes = (by_id.get("nsfw_scene") or {}).get("tags") or []

    if tier == "nsfw" and nsfw_scenes and (sub == "venue" or random.random() < 0.55):
        pool = [t for t in nsfw_scenes if not _UNDERAGE_BLOCK_RE.search(str(t.get("t", "")) + " " + str(t.get("zh", "")))]
        if sub != "venue":
            quiet = [t for t in pool if not any(w in str(t.get("t", "")).lower() for w in ("public", "flashing", "exhibition"))]
            pool = quiet or pool
    elif tier == "ecchi" and nsfw_scenes and random.random() < 0.35:
        ecchi_safe = [
            t for t in nsfw_scenes
            if not any(w in str(t.get("t", "")).lower() for w in ("sex", "nudity", "flashing", "exhibition", "orgy", "glory"))
        ]
        pool = ecchi_safe or envs
    else:
        pool = envs

    if not pool:
        pool = envs or nsfw_scenes
    if not pool:
        return None

    env_item = random.choice(pool)
    env_en = str(env_item.get("t") or "").strip()
    env_zh = str(env_item.get("zh") or env_en).strip()

    wt_item = random.choice(weathers) if (weathers and random.random() < 0.6) else None
    is_non_place = bool(re.search(r"^(?:peeping|flashing|exhibition|voyeur|masturbation|public sex)$", env_en, re.I))
    en_parts = [f"{env_en} atmosphere" if is_non_place else f"set in {env_en}"]
    cn_parts = [env_zh]
    if wt_item:
        wt_en = str(wt_item.get("t") or "").strip()
        wt_zh = str(wt_item.get("zh") or wt_en).strip()
        if wt_en and wt_en != env_en:
            en_parts.append(wt_en)
            cn_parts.append(wt_zh)
    return {"en": ", ".join(en_parts), "cn": f"[本地场景] {' · '.join(cn_parts)}"}


def _draw_lighting(lib: dict[str, Any], tier: str) -> dict[str, Any] | None:
    mp = _load_material_pack()
    if mp.get("compositions") and random.random() < 0.55:
        mp_hit = _draw_mp_composition(mp, tier)
        if mp_hit:
            return mp_hit
    pgcats = lib.get("pgcats") or []
    by_id = {c.get("id"): c for c in pgcats if c.get("id")}
    lights = [
        t for t in ((by_id.get("lighting") or {}).get("tags") or [])
        if str(t.get("t") or "").strip()
    ]
    if not lights:
        return None
    picked: list[dict[str, Any]] = []
    for _ in range(12):
        tg = random.choice(lights)
        if any(x.get("t") == tg.get("t") for x in picked):
            continue
        picked.append(tg)
        if len(picked) >= 2:
            break
    en = ", ".join(str(x.get("t") or "").strip() for x in picked)
    cn = " · ".join(str(x.get("zh") or x.get("t") or "").strip() for x in picked)
    return {"en": en, "cn": f"[本地光影] {cn}"}


def _draw_artist(lib: dict[str, Any]) -> dict[str, str] | None:
    pgcats = lib.get("pgcats") or []
    cat_obj = next((c for c in pgcats if c.get("id") == "artist"), None)
    tags = (cat_obj or {}).get("tags") or []
    if not tags:
        return None
    for _ in range(15):
        tg = random.choice(tags)
        t_en = str(tg.get("t") or "").strip()
        t_zh = str(tg.get("zh") or t_en).strip()
        if t_en and not _UNDERAGE_BLOCK_RE.search(t_en + " " + t_zh):
            return {"t": t_en, "zh": t_zh, "en": t_en, "cn": f"[画师] {t_zh}"}
    return None


def _draw_dice_tags(lib: dict[str, Any], tier: str, subject_count: int = 1, gender_mode: str = "female", has_costume: bool = False) -> list[dict[str, str]]:
    pgcats = lib.get("pgcats") or []
    by_id = {c.get("id"): c for c in pgcats if c.get("id")}
    pool_ids = ["style", "composition", "camera", "weather", "lighting", "props", "expression", "accessory"]
    if tier == "nsfw":
        pool_ids.extend(["nsfw_expr", "nsfw_fluid", "nsfw_kink", "nsfw_cloth"])
    elif tier == "ecchi":
        pool_ids.extend(["nsfw_expr", "nsfw_cloth"])
    random.shuffle(pool_ids)
    picked: list[dict[str, str]] = []
    for cid in pool_ids:
        cat_obj = by_id.get(cid)
        if not cat_obj:
            continue
        tags = cat_obj.get("tags") or []
        for _ in range(12):
            if not tags:
                break
            tg = random.choice(tags)
            t_en = str(tg.get("t") or "").strip()
            t_zh = str(tg.get("zh") or t_en).strip()
            blob = t_en + " " + t_zh
            if not t_en or _UNDERAGE_BLOCK_RE.search(blob):
                continue
            if tier != "nsfw" and re.search(r"\b(?:nude|naked|pussy|penis|sex|cum|nsfw|explicit)\b", t_en, re.I):
                continue
            if re.search(r"\b(?:half\s*body|upper\s*body|lower\s*body|full\s*body|cowboy\s*shot|close-?up|portrait|outdoors|indoors|simple\s+background)\b", t_en, re.I):
                continue
            if has_costume and re.search(r"\b(?:completely nude|naked|nude|topless|bottomless)\b", t_en, re.I):
                continue
            if subject_count <= 1 and re.search(r"\b(?:2girls|2boys|yuri|yaoi|couple|pair|multiple|orgy|threesome|group)\b", blob, re.I):
                continue
            if gender_mode != "male" and re.search(r"\b(?:1boy|penis|yaoi)\b", blob, re.I):
                continue
            if gender_mode == "male" and re.search(r"\b(?:1girl|breasts|pussy|yuri)\b", blob, re.I):
                continue
            if any(x["t"].lower() == t_en.lower() for x in picked):
                continue
            picked.append({"t": t_en, "zh": t_zh or t_en, "cat": cat_obj.get("name", cid)})
            break
        if len(picked) >= 5:
            break
    return picked


def _draw_local_libs(tier: str, sub: str, use_char: bool, use_costume: bool, use_pose: bool, use_tags: bool, use_prompt: bool, use_genre: bool = False, genre_id: str = "", use_world: bool = True, use_light: bool = True, force_duo: bool = False, force_count: int | None = None, req_gender: str = "", force_poster: bool = False, use_artist: bool = False, dice_max: bool = False) -> dict[str, Any]:
    lib = _load_local_libs()
    genres = _parse_genres(_skill_dir())
    stats = dict(lib.get("stats") or {})
    stats["genres"] = len(genres)
    drawn: dict[str, Any] = {}
    if use_world:
        drawn["world"] = _draw_world(lib, tier, sub)
    if use_light:
        drawn["lighting"] = _draw_lighting(lib, tier)
    picked_genre = None
    if use_genre and genres:
        picked_genre = next((g for g in genres if g.get("id") == genre_id), None) if genre_id else None
        if not picked_genre:
            picked_genre = random.choice(genres)
        sc = int(picked_genre.get("subject_count", 1))
        drawn["genre"] = {
            "id": picked_genre["id"],
            "title": picked_genre["title"],
            "palette": picked_genre.get("palette") or [],
            "en": picked_genre.get("prompt_en") or "",
            "portrait": bool(picked_genre.get("portrait")),
            "lock_stage": bool(picked_genre.get("lock_stage")),
            "duo": sc == 2,
            "subject_count": sc,
            "gender_mode": picked_genre.get("gender_mode") or "female",
            "cn": f"{picked_genre['id']} · {picked_genre['title']}",
        }
    target_count = int(force_count) if force_count is not None else (2 if force_duo else int(picked_genre.get("subject_count", 1) if picked_genre else 1))
    target_count = max(0, min(5, target_count))
    gender_mode = (picked_genre.get("gender_mode") if picked_genre else None) or "female"
    slot_genders = [g.strip().lower() for g in (req_gender or "").split(",") if g.strip()] if "," in (req_gender or "") else []
    if slot_genders and target_count > 0:
        has_m = any(g == "male" for g in slot_genders[:target_count])
        has_f = any(g != "male" for g in slot_genders[:target_count])
        eff_gender_mode = "mixed" if (has_m and has_f) else ("male" if has_m else "female")
    else:
        eff_gender_mode = req_gender if req_gender in ("mixed", "male", "female") else gender_mode
    poster_mode = force_poster or bool(picked_genre and picked_genre.get("lock_stage"))

    def _slot_gender(idx: int) -> str:
        if slot_genders:
            return slot_genders[idx] if idx < len(slot_genders) else slot_genders[-1]
        if req_gender == "mixed":
            return "male" if idx % 2 == 1 else "female"
        if req_gender in ("male", "female", "any"):
            return req_gender
        if eff_gender_mode == "mixed" and target_count >= 2:
            return "male" if idx % 2 == 1 else "female"
        return "female"

    eff_slots = [_slot_gender(i) for i in range(target_count)]
    eff_male_cnt = sum(1 for g in eff_slots if g == "male")
    eff_female_cnt = max(0, target_count - eff_male_cnt)

    if use_char:
        chars_out: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        min_post_val = 120 if dice_max else 500
        for idx in range(target_count):
            sg = _slot_gender(idx)
            picked_c = None
            for _try in range(6):
                cand = _draw_danbooru_character(tier, sub, strip_outfit=use_costume, gender=sg, min_post=min_post_val)
                if cand and cand.get("name") not in seen_names:
                    picked_c = cand
                    seen_names.add(str(cand.get("name") or ""))
                    break
            if not picked_c:
                picked_c = _draw_danbooru_character(tier, sub, strip_outfit=use_costume, gender=sg, min_post=min_post_val)
            if picked_c:
                chars_out.append(picked_c)
        drawn["characters"] = chars_out
        drawn["character"] = chars_out[0] if chars_out else None
        if len(chars_out) >= 2:
            drawn["character2"] = chars_out[1]
    if use_costume:
        cos_out: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for idx in range(target_count):
            sg = _slot_gender(idx)
            picked_cos = None
            for _try in range(6):
                cand = _draw_costume(lib, tier, sub, gender=sg)
                if cand and cand.get("id") not in seen_ids:
                    picked_cos = cand
                    seen_ids.add(str(cand.get("id") or ""))
                    break
            if not picked_cos:
                picked_cos = _draw_costume(lib, tier, sub, gender=sg)
            if picked_cos:
                cos_out.append(picked_cos)
        drawn["costumes"] = cos_out
        drawn["costume"] = cos_out[0] if cos_out else None
        if len(cos_out) >= 2:
            drawn["costume2"] = cos_out[1]
    if use_pose:
        drawn["pose"] = _draw_pose(lib, tier, sub, poster_mode=poster_mode, subject_count=target_count, gender_mode=eff_gender_mode)
    if use_tags:
        drawn["pg_tags"] = _draw_pg_tags(lib, tier, sub, subject_count=target_count, gender_mode=eff_gender_mode, male_count=eff_male_cnt, female_count=eff_female_cnt, has_pose=use_pose, has_costume=use_costume)
    if use_prompt:
        drawn["prompt_ref"] = _draw_local_prompt(lib, tier, sub, subject_count=target_count, gender_mode=eff_gender_mode, has_pose=use_pose, has_costume=use_costume)
    if use_artist:
        drawn["artist"] = _draw_artist(lib)
    if dice_max:
        drawn["dice_tags"] = _draw_dice_tags(lib, tier, subject_count=target_count, gender_mode=eff_gender_mode, has_costume=use_costume)
    return {"ok": True, "stats": stats, "drawn": drawn}


def _ui_state_file() -> Path:
    return PLUGIN_DIR / "_ui_state.json"


def _read_ui_state(*, strict=False) -> dict[str, Any]:
    p = _ui_state_file()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if strict and not isinstance(data,dict):
            raise ValueError("格式错误")
        return data if isinstance(data, dict) else {}
    except Exception:
        if strict:
            raise ValueError("UI 状态读取失败，已阻止覆盖")
        return {}


def _save_ui_state(patch: dict[str, Any]) -> dict[str, Any]:
    cur = _read_ui_state(strict=True)
    if "page" in patch:
        pg = str(patch.get("page") or "").strip()
        if pg in ("lora", "cat", "models", "reverse", "preset", "char", "prompt", "tag", "cost", "pose", "scene", "comp", "gen", "manga", "craft", "lib", "roul", "whisper"):
            cur["page"] = pg
    if "craft_tab" in patch:
        ct = str(patch.get("craft_tab") or "").strip()
        if ct in ("cover", "brain", "chars", "probe", "gen"):
            cur["craft_tab"] = ct
    if "ai_provider" in patch:
        cur["ai_provider"] = str(patch.get("ai_provider") or "").strip()[:120]
    p = _ui_state_file()
    _atomic(p, json.dumps(cur, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cur


def _handle_sync(method: str, target: str, raw_body: bytes | None) -> tuple[int, str, bytes]:
    parsed = urllib.parse.urlsplit(target)
    path = parsed.path
    qs = urllib.parse.parse_qs(parsed.query)
    base_dir = _skill_dir()

    def _json(data: Any, status: int = 200) -> tuple[int, str, bytes]:
        return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8")

    def _body() -> dict[str, Any]:
        if not raw_body:
            return {}
        try:
            doc = _request_data.get() if _request_data.get() is not None else _validated_payload(raw_body)
            return doc if isinstance(doc, dict) else {}
        except Exception:
            return {}

    if method == "GET" and path == "/api/prompt-craft/mat-img":
        rel = (qs.get("p") or [""])[0].replace("\\", "/").strip().lstrip("/")
        if not re.fullmatch(r"images/(outfits|scenes|poses|compositions)/[A-Za-z0-9._-]+\.(webp|png|jpg|jpeg)", rel, re.I):
            return _json({"ok": False, "error": "非法图片路径"}, 400)
        img_root = (_MATERIAL_PACK_DIR / "images").resolve()
        fp = (_MATERIAL_PACK_DIR / rel).resolve()
        try:
            fp.relative_to(img_root)
        except ValueError:
            return _json({"ok": False, "error": "禁止越界访问"}, 403)
        if not fp.is_file():
            return _json({"ok": False, "error": "图片不存在"}, 404)
        ext = fp.suffix.lower()
        mime = "image/webp" if ext == ".webp" else ("image/png" if ext == ".png" else "image/jpeg")
        limit = 64 * 1024**2
        with fp.open("rb") as stream:
            image = stream.read(limit + 1)
        if len(image) > limit:
            return _json({"ok": False, "error": "响应过大"}, 413)
        return 200, mime, image

    if method == "GET" and path == "/api/prompt-craft/mat-list":
        kind = (qs.get("kind") or ["outfits"])[0].strip().lower()
        if kind not in ("outfits", "scenes", "poses", "compositions"):
            return _json({"ok": False, "error": "无效素材类型"}, 400)
        cat = (qs.get("cat") or [""])[0].strip()
        q = (qs.get("q") or [""])[0].strip().lower()
        has_img = (qs.get("has_img") or ["0"])[0] in ("1", "true")
        try:
            offset = max(0, int((qs.get("offset") or ["0"])[0]))
        except ValueError:
            offset = 0
        try:
            limit = max(1, min(300, int((qs.get("limit") or ["120"])[0])))
        except ValueError:
            limit = 120
        mp = _load_material_pack()
        items = mp.get(kind) or []
        if cat and cat != "全部":
            items = [x for x in items if x["cat"] == cat or x.get("theme") == cat or x.get("lib") == cat]
        if has_img:
            items = [x for x in items if x["image"]]
        if q:
            items = [
                x for x in items
                if q in x["title"].lower()
                or q in x["subtitle"].lower()
                or q in x["cat"].lower()
                or q in x["theme"].lower()
                or q in x["desc"].lower()
                or q in x["prompt"].lower()
                or any(q in t.lower() for t in x["tags"])
            ]
        total = len(items)
        page_items = items[offset : offset + limit]
        return _json({
            "ok": True,
            "kind": kind,
            "total": total,
            "offset": offset,
            "limit": limit,
            "cats": mp.get("cats", {}).get(kind, []),
            "stats": mp.get("stats", {}),
            "items": page_items,
        })

    if method == "GET" and path == "/api/prompt-craft/mat-chars":
        db_path = _danbooru_db_path()
        if not db_path:
            return _json({"ok": False, "error": "未找到 Danbooru 角色数据库（danbooru.db）"}, 404)
        series = (qs.get("series") or [""])[0].strip()
        gender = (qs.get("gender") or ["all"])[0].strip().lower()
        q = (qs.get("q") or [""])[0].strip().lower()
        try:
            offset = max(0, int((qs.get("offset") or ["0"])[0]))
        except ValueError:
            offset = 0
        try:
            limit = max(1, min(200, int((qs.get("limit") or ["90"])[0])))
        except ValueError:
            limit = 90
        try:
            all_total, series_list = _get_char_series_meta(db_path)
            wheres = ["core_tags IS NOT NULL AND core_tags != ''"]
            params: list[Any] = []
            if series and series != "全部":
                if series == "其他":
                    wheres.append("(series IS NULL OR TRIM(series) = '')")
                else:
                    wheres.append("TRIM(series) = ?")
                    params.append(series)
            if gender == "female":
                wheres.append("LOWER(core_tags) LIKE '%1girl%' AND LOWER(core_tags) NOT LIKE '%1boy%'")
            elif gender == "male":
                wheres.append("LOWER(core_tags) LIKE '%1boy%' AND LOWER(core_tags) NOT LIKE '%1girl%'")
            if q:
                pat = f"%{_escape_like(q.replace('_', ' '))}%"
                pat_raw = f"%{_escape_like(q)}%"
                wheres.append(
                    "(LOWER(name) LIKE ? ESCAPE '\\' OR LOWER(tag) LIKE ? ESCAPE '\\' "
                    "OR LOWER(COALESCE(name_cn,'')) LIKE ? ESCAPE '\\' "
                    "OR LOWER(COALESCE(series,'')) LIKE ? ESCAPE '\\' "
                    "OR LOWER(COALESCE(aliases,'')) LIKE ? ESCAPE '\\' "
                    "OR LOWER(COALESCE(core_tags,'')) LIKE ? ESCAPE '\\')"
                )
                params.extend([pat, pat_raw, pat_raw, pat, pat_raw, pat])
            where_sql = " AND ".join(wheres)
            with contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
                cur = conn.cursor()
                total = int(cur.execute(f"SELECT COUNT(*) FROM characters WHERE {where_sql}", params).fetchone()[0])
                rows = cur.execute(
                    f"SELECT id, name, COALESCE(name_cn,''), tag, COALESCE(series,''), COALESCE(series_tag,''), "
                    f"COALESCE(core_tags,''), COALESCE(extra_tags,''), COALESCE(aliases,''), COALESCE(post_count,0) "
                    f"FROM characters WHERE {where_sql} ORDER BY post_count DESC LIMIT ? OFFSET ?",
                    [*params, limit, offset],
                ).fetchall()
            out_items = [
                {
                    "id": int(r[0]),
                    "name": str(r[1]),
                    "name_cn": str(r[2]),
                    "tag": str(r[3]),
                    "series": str(r[4]) or "其他",
                    "series_tag": str(r[5]),
                    "core_tags": str(r[6]),
                    "extra_tags": str(r[7]),
                    "aliases": str(r[8]),
                    "post_count": int(r[9] or 0),
                    "gender": _infer_char_gender(str(r[6])),
                }
                for r in rows
            ]
            return _json({
                "ok": True,
                "total": total,
                "all_total": all_total,
                "offset": offset,
                "limit": limit,
                "series_list": series_list,
                "items": out_items,
            })
        except Exception as exc:
            _log.exception("查询角色库失败")
            return _json({"ok": False, "error": f"角色库查询失败：{exc}"}, 500)

    if method == "GET" and path == "/api/prompt-craft/mat-scenes-legacy":
        cat = (qs.get("cat") or [""])[0].strip()
        q = (qs.get("q") or [""])[0].strip().lower()
        try:
            offset = max(0, int((qs.get("offset") or ["0"])[0]))
        except ValueError:
            offset = 0
        try:
            limit = max(1, min(200, int((qs.get("limit") or ["120"])[0])))
        except ValueError:
            limit = 120
        lib = _load_local_libs()
        all_items = [x for x in (lib.get("prompt_items") or []) if _is_legacy_scene_prompt(x)]
        cat_counts: dict[str, int] = {}
        for x in all_items:
            c = str(x.get("c") or "其他").strip()
            cat_counts[c] = cat_counts.get(c, 0) + 1
        cats = [{"name": k, "count": v} for k, v in sorted(cat_counts.items(), key=lambda kv: (-kv[1], kv[0]))]
        items = all_items
        if cat and cat != "全部":
            items = [x for x in items if str(x.get("c") or "").strip() == cat]
        if q:
            items = [x for x in items if q in str(x.get("n") or "").lower() or q in str(x.get("c") or "").lower()]
        total = len(items)
        return _json({
            "ok": True,
            "total": total,
            "all_total": len(all_items),
            "offset": offset,
            "limit": limit,
            "cats": cats,
            "items": items[offset : offset + limit],
        })

    if method == "GET" and path == "/api/prompt-craft/wf-meta":
        wf_name = (qs.get("name") or [""])[0]
        meta = _load_wf_meta(wf_name)
        return _json({"ok": True, "name": wf_name, **meta})

    if method == "POST" and path == "/api/prompt-craft/wf-import":
        b = _body()
        raw_name = str(b.get("name") or "").strip()
        raw_content = b.get("content")
        overwrite = bool(b.get("overwrite"))
        if not raw_name:
            return _json({"ok": False, "error": "缺少工作流文件名"}, 400)
        safe_name = raw_name.replace("\\", "/").split("/")[-1].strip()
        if (
            not safe_name
            or ".." in safe_name
            or any(ch in safe_name for ch in (":", "\x00", "\r", "\n", "\t"))
            or any(ord(ch) < 32 for ch in safe_name)
        ):
            return _json({"ok": False, "error": "文件名不合法"}, 400)
        if not safe_name.lower().endswith(".json"):
            safe_name += ".json"
        if len(safe_name) > 180 or safe_name.startswith("."):
            return _json({"ok": False, "error": "文件名长度或前缀不合法"}, 400)
        if not isinstance(raw_content, str) or not raw_content.strip():
            return _json({"ok": False, "error": "工作流 JSON 内容为空"}, 400)
        if len(raw_content.encode("utf-8")) > 16 * 1024**2:
            return _json({"ok": False, "error": "工作流文件超过 16MB 限制"}, 413)
        try:
            wf_obj = json.loads(raw_content.lstrip("\ufeff"))
        except Exception as e:
            return _json({"ok": False, "error": f"不是有效的 JSON 文件：{e}"}, 400)
        is_ui_wf = isinstance(wf_obj, dict) and isinstance(wf_obj.get("nodes"), list)
        is_api_wf = (
            isinstance(wf_obj, dict)
            and bool(wf_obj)
            and all(isinstance(v, dict) and isinstance(v.get("class_type"), str) for v in wf_obj.values())
        )
        if not is_ui_wf:
            if is_api_wf:
                return _json({"ok": False, "error": "仅支持 ComfyUI 编辑器格式（含 nodes 的 UI 导出）；API 节点图无法由当前提交流程执行，请先在 ComfyUI 中保存为 UI 工作流再导入"}, 400)
            return _json({"ok": False, "error": "该 JSON 不是有效的 ComfyUI 工作流（缺少 nodes 或 class_type 节点）"}, 400)
        wf_dir = None
        try:
            w_info = _fetch_5179_json("/api/workflows", timeout=2.5)
            d_str = str(w_info.get("dir") or "").strip()
            if d_str:
                wf_dir = Path(d_str)
        except Exception:
            wf_dir = None
        if wf_dir is None:
            root_raw = (_runtime_root or os.getenv("LORA_MENU_COMFY_ROOT", "")).strip()
            wf_raw = os.getenv("LORA_MENU_WORKFLOW_DIR", "").strip()
            wf_dir = Path(wf_raw) if wf_raw else (Path(root_raw) / "user" / "default" / "workflows" if root_raw else Path.cwd() / "workflows")
        wf_dir.mkdir(parents=True, exist_ok=True)
        dest = _safe_file(wf_dir, safe_name)
        if dest.exists() and not overwrite:
            return _json({"ok": False, "exists": True, "name": safe_name, "error": f"工作流已存在：{safe_name}"}, 409)
        pretty = json.dumps(wf_obj, ensure_ascii=False, indent=2)
        if len(pretty.encode("utf-8")) > 16 * 1024**2:
            return _json({"ok": False, "error": "工作流规范化后超过 16MB 限制"}, 413)
        meta = _extract_wf_meta(wf_obj) if is_ui_wf else {}
        _atomic(dest, pretty, encoding="utf-8")
        return _json({"ok": True, "name": safe_name, "path": str(dest), "format": "ui" if is_ui_wf else "api", "meta": meta})

    if method == "POST" and path == "/api/prompt-craft/comfy-free":
        comfy_url = "http://127.0.0.1:8188"
        tgt = {}
        try:
            tgt = _fetch_5179_json("/api/comfy-target", timeout=2.5)
            if tgt.get("comfy"):
                comfy_url = str(tgt["comfy"]).rstrip("/")
        except Exception:
            pass
        if not _trusted_comfy(comfy_url) or not tgt.get("comfy"):
            return _json({"ok":False,"error":"目标不可用"},502)
        try:
            with _open_local(comfy_url + "/queue", timeout=3.0) as qr:
                queue = json.loads(qr.read(16 * 1024**2 + 1))
            if not isinstance(queue, dict) or not isinstance(
                queue.get("queue_running"), list
            ):
                return _json(
                    {"ok": False, "error": "无法确认队列状态，未清理显存"}, 502
                )
            if queue["queue_running"]:
                return _json(
                    {"ok": False, "error": "有任务正在运行，请稍后清理显存"}, 409
                )
            req = urllib.request.Request(
                comfy_url + "/free",
                data=json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _open_local(req, timeout=6.0) as r:
                _ = r.read(65536)
            stats_out = {}
            try:
                with _open_local(comfy_url + "/system_stats", timeout=3.0) as sr:
                    sd = json.loads(sr.read(16*1024**2+1).decode("utf-8", "replace"))
                    devs = sd.get("devices") or []
                    if devs:
                        stats_out["vram_free_gb"] = round(float(devs[0].get("vram_free") or 0) / 1e9, 2)
                    sys_d = sd.get("system") or {}
                    if sys_d:
                        stats_out["ram_free_gb"] = round(float(sys_d.get("ram_free") or 0) / 1e9, 2)
            except Exception:
                pass
            return _json({"ok": True, "comfy": comfy_url, **stats_out})
        except Exception as e:
            return _json({"ok": False, "error": f"清理失败：{e}"}, 502)

    if method == "POST" and path == "/api/prompt-craft/comfy-cancel":
        # 任务归属、取消确认及名额回收只由生成管理器处理。
        return _json({"ok": False, "error": "请通过绘图终端取消任务"}, 409)

    if method == "GET" and path == "/api/prompt-craft/local-draw":
        tier = (qs.get("tier") or ["all"])[0].lower()
        sub = (qs.get("sub") or ["all"])[0].lower()
        use_char = (qs.get("char") or ["1"])[0] not in ("0", "false")
        use_costume = (qs.get("costume") or ["1"])[0] not in ("0", "false")
        use_pose = (qs.get("pose") or ["1"])[0] not in ("0", "false")
        use_tags = (qs.get("tags") or ["1"])[0] not in ("0", "false")
        use_prompt = (qs.get("prompt") or ["1"])[0] not in ("0", "false")
        use_genre = (qs.get("genre") or ["0"])[0] not in ("0", "false")
        genre_id = (qs.get("genre_id") or [""])[0].strip()
        use_world = (qs.get("world") or ["1"])[0] not in ("0", "false")
        use_light = (qs.get("light") or ["1"])[0] not in ("0", "false")
        force_duo = (qs.get("duo") or ["0"])[0] in ("1", "true")
        raw_cnt = (qs.get("count") or [""])[0].strip()
        force_count = int(raw_cnt) if raw_cnt.isdigit() else None
        req_gender = (qs.get("gender") or [""])[0].strip().lower()
        force_poster = (qs.get("poster") or ["0"])[0] in ("1", "true")
        use_artist = (qs.get("artist") or ["0"])[0] in ("1", "true")
        dice_max = (qs.get("dice") or ["0"])[0] in ("1", "true")
        return _json(_draw_local_libs(tier, sub, use_char, use_costume, use_pose, use_tags, use_prompt, use_genre, genre_id, use_world, use_light, force_duo, force_count, req_gender, force_poster, use_artist, dice_max))

    if method == "GET" and path == "/api/prompt-craft/html":
        if not VIEW_HTML.is_file():
            return _json({"ok": False, "error": f"缺少前端文件：{VIEW_HTML}"}, 404)
        return _json({"ok": True, "html": VIEW_HTML.read_text(encoding="utf-8")})

    if method == "GET" and path == "/api/prompt-craft/state":
        layouts = _list_cover_layouts(base_dir)
        mascot_path = VIEW_HTML.parent / "mascot.png"
        mascot_b64 = ""
        if mascot_path.is_file():
            mascot_b64 = "data:image/png;base64," + base64.b64encode(mascot_path.read_bytes()).decode("ascii")
        genres_list = _parse_genres(base_dir)
        stats = dict(_LOCAL_CACHE.get("stats") or _load_local_libs().get("stats") or {})
        stats["genres"] = len(genres_list)
        return _json({
            "ok": True,
            "skill_dir": str(base_dir),
            "mascot_b64": mascot_b64,
            "characters": _list_characters(base_dir),
            "cover_layouts": layouts,
            "cover_themes": COVER_THEMES,
            "genres": genres_list,
            "brainstorm": BRAINSTORM_MATRIX,
            "local_stats": stats,
            "ui_state": _read_ui_state(),
        })

    if path == "/api/prompt-craft/ui-state":
        if method == "GET":
            return _json({"ok": True, **_read_ui_state()})
        if method == "POST":
            saved = _save_ui_state(_body())
            return _json({"ok": True, **saved})

    if method == "GET" and path == "/api/prompt-craft/character":
        slug = _file_key((qs.get("slug") or [""])[0],character=True)
        if not slug:
            return _json({"ok": False, "error": "缺少 slug"}, 400)
        p = _safe_file(base_dir, f"references/characters/{slug}.md")
        if not p.is_file():
            return _json({"ok": False, "error": "角色卡不存在"}, 404)
        ch = _parse_character_md(p.read_text(encoding="utf-8"), slug)
        img_path = _find_char_image(base_dir, slug)
        ch["has_image"] = bool(img_path)
        ch["avatar_url"] = _encode_char_thumb(img_path, max_side=1400) if img_path else ""
        return _json({"ok": True, "character": ch})

    if method == "POST" and path == "/api/prompt-craft/character":
        b = _body()
        name = str(b.get("name") or "").strip()
        supplied = b.get("slug")
        if not supplied and name.casefold() in ("readme","_template"):
            raise ValueError("角色名被保留")
        if not supplied and re.search(r'[\\/]', name):
            return _json({"ok":False,"error":"请指定有效的角色文件名"},400)
        slug = _file_key(supplied or _slugify(name),character=True, writable=True)
        if not slug or slug in ("README", "_template"):
            return _json({"ok": False, "error": "角色名不能为空或使用保留名"}, 400)
        chars_dir = base_dir / "references" / "characters"
        chars_dir.mkdir(parents=True, exist_ok=True)
        ref_img_val = str(b.get("ref_image") or "").strip()
        img_b64 = str(b.get("image_b64") or "").strip()
        if img_b64:
            _, rel_img = _save_char_image_file(base_dir, slug, img_b64)
            if not ref_img_val or ref_img_val == "无" or ref_img_val.startswith(f"references/characters/_images/{slug}."):
                ref_img_val = rel_img
        p = _safe_file(base_dir, f"references/characters/{slug}.md")
        content = _render_character_md({**b, "slug": slug, "name": name or slug, "ref_image": ref_img_val})
        _atomic(p, content, encoding="utf-8")
        _mirror_write(Path("references/characters") / f"{slug}.md", content)
        _refresh_character_readme(base_dir)
        img_path = _find_char_image(base_dir, slug)
        return _json({
            "ok": True,
            "slug": slug,
            "ref_image": ref_img_val,
            "avatar_url": _encode_char_thumb(img_path, max_side=960) if img_path else "",
            "characters": _list_characters(base_dir),
        })

    if method == "POST" and path == "/api/prompt-craft/character-image":
        b = _body()
        slug = _file_key(b.get("slug"), character=True, writable=True)
        if not slug or slug in ("README", "_template"):
            return _json({"ok": False, "error": "请先保存角色卡或提供有效的角色标识"}, 400)
        p = _safe_file(base_dir, f"references/characters/{slug}.md")
        if not p.is_file():
            return _json({"ok": False, "error": "角色卡不存在，请先点击「保存角色卡」"}, 404)
        action = str(b.get("action") or "upload").strip().lower()
        original = p.read_text(encoding="utf-8")
        ch = _parse_character_md(original, slug)
        if action == "delete":
            _delete_char_image_files(base_dir, slug)
            if str(ch.get("ref_image") or "").startswith("references/characters/_images/"):
                ch["ref_image"] = ""
                content = _set_portrait_meta(original, ch["ref_image"])
                _atomic(p, content, encoding="utf-8")
                _mirror_write(Path("references/characters") / f"{slug}.md", content)
            return _json({"ok": True, "slug": slug, "avatar_url": "", "ref_image": ch.get("ref_image", ""), "characters": _list_characters(base_dir)})
        img_b64 = str(b.get("image_b64") or "").strip()
        if not img_b64:
            return _json({"ok": False, "error": "缺少图片数据"}, 400)
        saved_path, rel_img = _save_char_image_file(base_dir, slug, img_b64)
        cur_ref = str(ch.get("ref_image") or "").strip()
        if not cur_ref or cur_ref == "无" or cur_ref.startswith("references/characters/_images/"):
            ch["ref_image"] = rel_img
            content = _set_portrait_meta(original, ch["ref_image"])
            _atomic(p, content, encoding="utf-8")
            _mirror_write(Path("references/characters") / f"{slug}.md", content)
        return _json({
            "ok": True,
            "slug": slug,
            "ref_image": ch.get("ref_image", rel_img),
            "avatar_url": _encode_char_thumb(saved_path, max_side=960),
            "characters": _list_characters(base_dir),
        })

    if method == "POST" and path == "/api/prompt-craft/character/delete":
        b = _body()
        slug = _file_key(b.get("slug"),character=True,writable=True)
        if not slug or slug in ("README", "_template"):
            return _json({"ok": False, "error": "无效的 slug"}, 400)
        p = _safe_file(base_dir, f"references/characters/{slug}.md")
        if not p.is_file():
            return _json({"ok":False,"error":"待删除的文件不存在"},404)
        p.unlink()
        _delete_char_image_files(base_dir, slug)
        _mirror_delete(Path("references/characters") / f"{slug}.md")
        _refresh_character_readme(base_dir)
        return _json({"ok": True, "characters": _list_characters(base_dir)})

    if method == "GET" and path == "/api/prompt-craft/cover-layout":
        lid = _file_key((qs.get("id") or [""])[0])
        p = _safe_file(base_dir, f"references/cover-layouts/{lid}.json")
        if not lid or lid.startswith("_") or not p.is_file():
            return _json({"ok": False, "error": f"找不到布局骨架：{lid}"}, 404)
        return _json({"ok": True, "id": lid, "draft": json.loads(p.read_text(encoding="utf-8"))})

    if method == "POST" and path == "/api/prompt-craft/cover-save":
        b = _body()
        draft = b.get("draft")
        name_in = str(b.get("name") or "").strip()
        desc_in = str(b.get("desc") or "").strip()
        req_id = _file_key(b["id"], writable=True) if b.get("id") else ""
        if not isinstance(draft, dict):
            return _json({"ok": False, "error": "缺少有效的 layout draft JSON"}, 400)
        _check_layout(draft)
        with tempfile.TemporaryDirectory() as td:
            dp = Path(td) / "draft.json"
            op = Path(td) / "out.txt"
            _atomic(dp, json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
            rc_c, out_c = _run_py_script(base_dir, "compile_prompt.py", [str(dp), "--output", str(op)])
            if rc_c != 0:
                return _json({"ok": False, "error": f"布局格式校验未通过：{out_c}"}, 400)
        cl_dir = base_dir / "references" / "cover-layouts"
        cl_dir.mkdir(parents=True, exist_ok=True)
        if req_id and req_id in COVER_LAYOUT_META:
            return _json({"ok": False, "error": "不能覆盖内置 L1–L7 布局"}, 400)
        if req_id and not req_id.startswith("_"):
            lid = req_id
            m_lnum = re.match(r"^L(\d+)", lid, re.I)
            lnum = int(m_lnum.group(1)) if m_lnum else 8
        else:
            max_n = 7
            for p in cl_dir.glob("L*.json"):
                m_l = re.match(r"^L(\d+)(?:_|$)", p.stem, re.I)
                if m_l:
                    max_n = max(max_n, int(m_l.group(1)))
            lnum = max_n + 1
            clean_en_name = re.sub(r"^L\d+\s*", "", name_in, flags=re.I)
            slug_part = _slugify(re.sub(r"[^a-zA-Z0-9]+", "_", clean_en_name)) or "custom"
            lid = f"L{lnum}_{slug_part[:24].lower()}"
            while (cl_dir / f"{lid}.json").exists():
                lnum += 1
                lid = f"L{lnum}_{slug_part[:24].lower()}"
        label_name = name_in or f"L{lnum} 自定义布局"
        if not re.match(rf"^L{lnum}(?:\s|_|$)", label_name, re.I):
            label_name = re.sub(r"^L\d+\s*", "", label_name, flags=re.I).strip() or "自定义布局"
            label_name = f"L{lnum} {label_name}"
        clean_draft = {k: draft[k] for k in ("width", "height", "bbox_coord_space", "bbox_format", "summary", "items") if k in draft}
        content = json.dumps(clean_draft, ensure_ascii=False, indent=2) + "\n"
        meta_map = _load_custom_cover_meta(base_dir, strict=True)
        _atomic(_safe_file(base_dir, f"references/cover-layouts/{lid}.json"), content, encoding="utf-8")
        _mirror_write(Path("references/cover-layouts") / f"{lid}.json", content)
        meta_map[lid] = {"name": label_name, "desc": desc_in or str((clean_draft.get("summary") or {}).get("caption") or "")[:44]}
        _save_custom_cover_meta(base_dir, meta_map)
        return _json({"ok": True, "id": lid, "name": label_name, "layouts": _list_cover_layouts(base_dir)})

    if method == "POST" and path == "/api/prompt-craft/cover-delete":
        b = _body()
        lid = _file_key(b.get("id"),writable=True)
        if not lid or lid in COVER_LAYOUT_META or lid.startswith("_"):
            return _json({"ok": False, "error": "内置 L1–L7 布局不可删除"}, 400)
        p = _safe_file(base_dir, f"references/cover-layouts/{lid}.json")
        meta_map = _load_custom_cover_meta(base_dir, strict=True)
        if not p.is_file():
            return _json({"ok":False,"error":"待删除的文件不存在"},404)
        p.unlink()
        _mirror_delete(Path("references/cover-layouts") / f"{lid}.json")
        if lid in meta_map:
            meta_map.pop(lid, None)
            _save_custom_cover_meta(base_dir, meta_map)
        return _json({"ok": True, "layouts": _list_cover_layouts(base_dir)})

    if method == "POST" and path in ("/api/prompt-craft/cover-lint", "/api/prompt-craft/cover-preview", "/api/prompt-craft/cover-compile"):
        b = _body()
        draft = b.get("draft")
        if not isinstance(draft, dict):
            return _json({"ok": False, "error": "缺少有效的 draft JSON 对象"}, 400)
        _check_layout(draft)
        with tempfile.TemporaryDirectory() as td:
            dp = Path(td) / "draft.json"
            _atomic(dp, json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
            if path.endswith("cover-lint"):
                rc, out = _run_py_script(base_dir, "lint.py", [str(dp), "--mode", "cover"])
                if rc not in (0,1) or '结论：' not in out:
                    return _json({'ok':False,'error':'自检脚本运行失败','output':out[-1000:]},500)
                return _json({"ok": True, "passed": rc == 0, "returncode": rc, "output": out})
            if path.endswith("cover-compile"):
                op = Path(td) / "out.txt"
                rc, out = _run_py_script(base_dir, "compile_prompt.py", [str(dp), "--output", str(op)])
                if rc != 0 or not op.is_file():
                    return _json({"ok": False, "error": out or "编译失败"}, 400)
                return _json({
                    "ok": True,
                    "compiled": op.read_text(encoding="utf-8").strip(),
                    "width": draft.get("width", 1024),
                    "height": draft.get("height", 1536),
                    "log": out,
                })
            if path.endswith("cover-preview"):
                pp = Path(td) / "preview.png"
                rc, out = _run_py_script(base_dir, "preview.py", [str(dp), "--out", str(pp)])
                if rc != 0 or not pp.is_file():
                    return _json({"ok": False, "error": out or "预览图生成失败"}, 400)
                b64 = base64.b64encode(pp.read_bytes()).decode("ascii")
                return _json({"ok": True, "image_b64": f"data:image/png;base64,{b64}", "log": out})

    if method == "POST" and path == "/api/prompt-craft/fetch-image":
        b = _body()
        raw_url = str(b.get("url") or "").strip()
        parsed_u = urllib.parse.urlsplit(raw_url)
        if parsed_u.scheme not in ("http", "https") or not parsed_u.netloc:
            return _json({"ok": False, "error": "仅支持 http/https 图片链接"}, 400)
        try:
            ct, raw_bytes = _public_image(parsed_u)

            fname = Path(parsed_u.path).name or "web_image.png"
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            return _json({"ok": True, "data_b64": f"data:{ct};base64,{b64}", "name": fname})
        except Exception as e:
            return _json({"ok": False, "error": f"拉取图片失败：{e}"}, 400)

    if method == "POST" and path == "/api/prompt-craft/probe":
        b = _body()
        data_b64 = str(b.get("data_b64") or "").strip()
        if not data_b64:
            return _json({"ok": False, "error": "请先选择一张图片"}, 400)
        if "," in data_b64:
            data_b64 = data_b64.split(",", 1)[1]
        try:
            img_bytes = _decode_image(data_b64)
        except Exception as e:
            return _json({"ok": False, "error": f"图片解码失败：{e}"}, 400)
        from PIL import Image
        with Image.open(io.BytesIO(img_bytes)) as im:
            if min(im.size)<6 or im.width*im.height>12_000_000:
                return _json({"ok":False,"error":"测图要求每边至少 6 像素，总像素不超过 1200 万"},400)
        with tempfile.TemporaryDirectory() as td:
            ip = Path(td) / "probe_target.png"
            ip.write_bytes(img_bytes)
            rc, out = _run_py_script(base_dir, "probe.py", [str(ip)])
            if rc != 0:
                return _json({"ok": False, "error": out or "probe.py 运行失败"}, 500)
            parsed_probe = _parse_probe_output(out)
            return _json({"ok": True, **parsed_probe})

    if method == "POST" and path == "/api/prompt-craft/genre-save":
        b = _body()
        title = str(b.get("title") or "").strip()
        if not title:
            return _json({"ok": False, "error": "题材名称不能为空"}, 400)
        gp = _safe_file(base_dir, "references/genres.md")
        txt = gp.read_text(encoding="utf-8") if gp.is_file() else "# 题材库（genre cards）\n"
        target_id = str(b.get("id") or "").strip()
        def _strings(value):
            if isinstance(value,dict):
                for item in value.values():
                    yield from _strings(item)
            elif isinstance(value,list):
                for item in value:
                    yield from _strings(item)
            elif isinstance(value,str):
                yield value
        if target_id and not re.fullmatch(r'G-[0-9]+',target_id):
            return _json({"ok":False,"error":"题材编号无效"},400)
        if (target_id and int(target_id[2:]) < 2) or re.search(r'(?m)^\s*(?:##\s|---\s*$)', '\n'.join(_strings(b)).replace('\r','\n')):
            return _json({"ok":False,"error":"内置卡或非法分节"},400)
        nums = [int(x) for x in re.findall(r"^##\s+G-(\d+)\b", txt, re.M)]
        if target_id and re.match(r"^G-\d+$", target_id):
            if not re.search(rf"^##\s+{re.escape(target_id)}\s+",txt,re.M):
                return _json({"ok":False,"error":"题材已不存在，请刷新"},404)
            gid = target_id
        else:
            # 查重：新增题材卡时检查是否与现有题材卡高度相似
            if not b.get("allow_duplicate"):
                existing_cards = _parse_genres(base_dir)
                norm_title = re.sub(r"[\s（）()×+\-/·]+", "", title).lower()
                new_pal = {x.upper() for x in (b.get("palette") or []) if re.match(r"^#[0-9A-Fa-f]{6}$", str(x))}
                m_new = b.get("metrics") or {}
                for ec in existing_cards:
                    ec_norm = re.sub(r"[\s（）()×+\-/·]+", "", str(ec.get("title") or "")).lower()
                    same_title = bool(norm_title and ec_norm and (norm_title == ec_norm or (len(norm_title) >= 4 and (norm_title in ec_norm or ec_norm in norm_title))))
                    ec_pal = {x.upper() for x in (ec.get("palette") or [])}
                    shared_pal = len(new_pal & ec_pal)
                    mm = re.search(r"`mean`:\s*`([0-9.]+)`[\s\S]*?`flat`:\s*`([0-9.]+)`", ec.get("body") or "")
                    close_metrics = False
                    if mm and m_new.get("mean") is not None and m_new.get("flat") is not None:
                        try:
                            close_metrics = abs(float(mm.group(1)) - float(m_new["mean"])) <= 0.06 and abs(float(mm.group(2)) - float(m_new["flat"])) <= 0.10
                        except Exception:
                            pass
                    if same_title or (shared_pal >= 3 and close_metrics):
                        return _json({
                            "ok": False,
                            "duplicate_id": ec["id"],
                            "duplicate_title": ec["title"],
                            "error": f"检测到与现有题材卡「{ec['id']} · {ec['title']}」高度相似，建议直接覆盖更新该卡或确认另存新卡",
                        })
            next_num = (max(nums) + 1) if nums else 2
            gid = f"G-{next_num:02d}"

        evidence = str(b.get("evidence") or "单样本观察").strip()
        date_str = str(b.get("date") or "").strip()
        if not date_str:
            import datetime
            date_str = datetime.date.today().isoformat()
        m = b.get("metrics") or {}
        palette_str = ", ".join(b.get("palette") or []) or str(b.get("palette_text") or "（待补充）")

        feat_raw = str(b.get("feature") or "").strip() or "（待补充）"
        feat_lines = [
            ln.strip() for ln in feat_raw.splitlines()
            if ln.strip() and not re.search(r"\*\*(?:主体人数|版式锁框)\*\*", ln)
        ]
        if b.get("subject_count") is not None:
            try:
                sc_val = max(0, min(5, int(b.get("subject_count"))))
                feat_lines.append(f"**主体人数**：{sc_val}人" + ("（无人空景）" if sc_val == 0 else ""))
            except Exception:
                pass
        if b.get("is_poster_layout") is not None:
            is_pl = bool(b.get("is_poster_layout"))
            feat_lines.append(f"**版式锁框**：{'是（海报/拼贴/卡框，跳过通用外景）' if is_pl else '否（开放场景，可混搭舞台与光影）'}")
        feat_md = "\n".join(ln if ln.startswith(("-", "*")) else f"- {ln}" for ln in feat_lines)

        layers_raw = str(b.get("layers_md") or "").strip()
        if layers_raw and "|" in layers_raw:
            layer_rows = []
            for ln in layers_raw.splitlines():
                s = ln.strip()
                if not s or s.startswith("|---") or s.startswith("| 层"):
                    continue
                if "|" in s:
                    cols = [c.strip() for c in s.strip("|").split("|")]
                    if len(cols) > 3:
                        cols = [cols[0], " ； ".join(cols[1:-1]), cols[-1]]
                    while len(cols) < 3:
                        cols.append("—")
                    layer_rows.append(f"| {cols[0]} | {cols[1]} | {cols[2]} |")
            layers_table = "\n".join(layer_rows) if layer_rows else "| 主体 | （待补充） | — |"
        else:
            layers_table = (
                f"| 底 / 背景 | {str(b.get('bg_desc') or '（待补充）').strip()} | {str(b.get('bg_pct') or '—').strip()} |\n"
                f"| 主体 / 中景 | {str(b.get('subj_desc') or '（待补充）').strip()} | {str(b.get('subj_pct') or '—').strip()} |\n"
                f"| 前景 / 点缀 | {str(b.get('fg_desc') or '（待补充）').strip()} | {str(b.get('fg_pct') or '—').strip()} |"
            )

        kp_raw = str(b.get("key_points") or "").strip() or "（待补充）"
        kp_lines = [ln.strip() for ln in kp_raw.splitlines() if ln.strip()]
        kp_md = "\n".join(ln if re.match(r"^(\d+\.|-|\*)\s+", ln) else f"{i+1}. {ln}" for i, ln in enumerate(kp_lines))

        pit_raw = str(b.get("pitfalls") or "").strip() or "（待补充）"
        if "|" in pit_raw:
            pit_rows = []
            for ln in pit_raw.splitlines():
                s = ln.strip()
                if not s or s.startswith("|---") or "写错了会怎样" in s:
                    continue
                cols = [c.strip() for c in s.strip("|").split("|")]
                while len(cols) < 2:
                    cols.append("—")
                pit_rows.append(f"| {cols[0]} | {cols[1]} |")
            pit_md = "| 写错了会怎样 | 原因 |\n|---|---|\n" + "\n".join(pit_rows)
        else:
            pit_lines = [ln.strip() for ln in pit_raw.splitlines() if ln.strip()]
            pit_rows = []
            for ln in pit_lines:
                clean = re.sub(r"^[-*\d.]+\s*", "", ln)
                if "：" in clean:
                    a, r = clean.split("：", 1)
                elif ":" in clean:
                    a, r = clean.split(":", 1)
                else:
                    a, r = clean, "未按该题材核心约束描写"
                pit_rows.append(f"| {a.strip()} | {r.strip()} |")
            pit_md = "| 写错了会怎样 | 原因 |\n|---|---|\n" + "\n".join(pit_rows)

        en_style = _clean_genre_en(str(b.get("english_style") or "").strip())
        en_block = f"\n\n### 英文出图骨架\n\n{en_style}" if en_style else ""

        card_md = f"""## {gid} {title}

**证据等级：{evidence}**（样本：{m.get('size', 'custom')}，日期：{date_str}）

### 识别特征

{feat_md}

### 视觉骨架

| 层 | 内容 | 占画面 |
|---|---|---|
{layers_table}

### 数值区间（`probe.py` 实测）

- `mean`: `{m.get('mean', '—')}` | `dark`: `{m.get('dark', '—')}` | `mid`: `{m.get('mid', '—')}` | `bright`: `{m.get('bright', '—')}` | `nw`: `{m.get('nw', '—')}` | `p1`: `{m.get('p1', '—')}` | `p99`: `{m.get('p99', '—')}`
- `sat`: `{m.get('sat', '—')}` | `lit`: `{m.get('lit', '—')}` | `shadow`: `{m.get('shadow', '—')}` | `flat`: `{m.get('flat', '—')}`
- **实测主色板**：{palette_str}

### 写法要点

{kp_md}

### 失败模式

{pit_md}{en_block}"""

        existing_pat = re.compile(rf"(?:^|\n)(?:---\s*\n+)?##\s+{re.escape(gid)}\b[\s\S]*?(?=\n(?:---\s*\n+)?##[ \t]+|\Z)")
        if target_id and existing_pat.search(txt):
            def _repl(m_obj):
                prefix = "\n---\n\n" if m_obj.group(0).lstrip().startswith("---") or m_obj.start() > 0 else ""
                return prefix + card_md
            new_txt = existing_pat.sub(_repl, txt, count=1).rstrip() + "\n"
        else:
            marker = "\n---\n\n## 单张参考图不立卡"
            pos = txt.find(marker)
            if pos >= 0:
                new_txt = txt[:pos].rstrip() + "\n\n---\n\n" + card_md + "\n" + txt[pos:]
            else:
                new_txt = txt.rstrip() + "\n\n---\n\n" + card_md + "\n"
        _atomic(gp, new_txt, encoding="utf-8")
        _mirror_write(Path("references/genres.md"), new_txt)
        return _json({"ok": True, "id": gid, "genres": _parse_genres(base_dir)})

    if method == "POST" and path == "/api/prompt-craft/genre-delete":
        b = _body()
        gid = str(b.get("id") or "").strip()
        if not re.match(r"^G-\d+$", gid) or int(gid[2:]) < 2:
            return _json({"ok": False, "error": "仅允许删除自建题材卡（G-02 及以后）"}, 400)
        gp = _safe_file(base_dir, "references/genres.md")
        txt = gp.read_text(encoding="utf-8") if gp.is_file() else ""
        pat = re.compile(rf"(?m)^(?:---\s*\n+)?##\s+{re.escape(gid)}\b[\s\S]*?(?=\n(?:---\s*\n+)?##[ \t]+|\Z)")
        if not pat.search(txt):
            return _json({"ok":False,"error":"题材已不存在"},404)
        new_txt = pat.sub("", txt, count=1)
        _atomic(gp, new_txt, encoding="utf-8")
        _mirror_write(Path("references/genres.md"), new_txt)
        return _json({"ok": True, "genres": _parse_genres(base_dir)})

    return _json({"ok": False, "error": f"未知接口：{method} {path}"}, 404)


def _clean_genre_en(s: str) -> str:
    """清理题材英文骨架中的水印/签名残留及脱离服饰的角落饰品误写，保留原有句间标点。"""
    raw = str(s or "")
    wm_clause_re = re.compile(r"\b(?:watermark|signature|artist\s*mark|artist\s*name|handwritten\s+mark|corner\s+mark)\b", re.I)
    orn_clause_re = re.compile(r"\b(?:pale|detached|floating|loose)\s+ring\s+ornaments?\s+(?:at|in|on)\s+(?:lower|upper|bottom|top)[^.;,]*", re.I)
    tokens = re.findall(r"[^.,;]+[.,;]?", raw)
    kept = []
    for tok in tokens:
        t = tok.strip()
        if not t:
            continue
        sep = t[-1] if t[-1] in ".,;" else ""
        body = t[:-1].strip() if sep else t
        if wm_clause_re.search(body):
            continue
        body = orn_clause_re.sub("", body).strip(" ,;")
        if body:
            kept.append(body + sep)
    joined = " ".join(kept)
    joined = re.sub(r"(\d)\.\s+(\d)", r"\1.\2", joined)
    joined = re.sub(r"\s+([.,;])", r"\1", joined)
    joined = re.sub(r"([,;])\s*([.;])", r"\2", joined)
    joined = re.sub(r"\.{2,}", ".", joined)
    return re.sub(r"\s{2,}", " ", joined).strip(" ,;")


async def _analyze_genre_vision(raw_body: bytes | None, context: Any) -> tuple[int, str, bytes]:
    import asyncio

    def _json(data: Any, status: int = 200) -> tuple[int, str, bytes]:
        return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8")

    try:
        b = _request_data.get() if _request_data.get() is not None else _validated_payload(raw_body)
    except Exception:
        b = {}
    if not isinstance(b, dict):
        b = {}
    data_b64 = str(b.get("data_b64") or "").strip()
    if not data_b64:
        return _json({"ok": False, "error": "缺少图片数据"}, 400)
    if "," in data_b64:
        data_b64 = data_b64.split(",", 1)[1]
    try:
        img_bytes = await asyncio.to_thread(_decode_image,data_b64)
    except Exception as e:
        return _json({"ok": False, "error": f"图片解码失败：{e}"}, 400)

    if context is None:
        return _json({"ok": False, "error": "未拿到 AstrBot context，无法调用视觉模型"}, 500)

    metrics = b.get("metrics") or {}
    palette = b.get("palette") or []
    grid_rows = b.get("grid") or []
    grid_txt = ""
    if isinstance(grid_rows, list) and grid_rows:
        try:
            grid_txt = "\n- 6×6明度网格（上到下、左到右，0黑~1白）：" + " / ".join(
                "[" + ",".join(f"{float(v):.2f}" for v in row) + "]" for row in grid_rows[:6] if isinstance(row, list)
            )
        except Exception:
            grid_txt = ""
    prompt = f"""请仔细观察输入图片的真实构图与几何分栏，结合下方 `probe.py` 实测数据做一图一档的精准视觉拆解，只输出一个合法 JSON 对象（不要输出 markdown 代码块外的多余解释）：

实测数据：
- 分辨率：{metrics.get('size', '')}
- 明度均值 mean={metrics.get('mean', '')}，暗部(<0.15)={metrics.get('dark', '')}，中调={metrics.get('mid', '')}，亮部(>0.75)={metrics.get('bright', '')}，近白(>0.95)={metrics.get('nw', '')}，最暗1% p1={metrics.get('p1', '')}，最亮1% p99={metrics.get('p99', '')}
- 饱和度 sat={metrics.get('sat', '')}，亮部饱和 lit={metrics.get('lit', '')}，暗部饱和 shadow={metrics.get('shadow', '')}，平缓度 flat={metrics.get('flat', '')}
- 候选主色：{', '.join(palette)}{grid_txt}

【核心纪律】：
1. 必须先真实清点当前图片的版式骨架（单幅满版 / 左右非对称多格封面 / 上下分栏 / 九宫格 / 对称海报等），严禁套用固定模板或脑补不存在的“右主左条/手账拼贴”。
2. 若是多格封面或分镜拼贴，必须按「顶部→中部（左栏占宽%与上下几格、右栏占宽%与上下几格）→底部尾标栏→四角徽章/斜角丝带/爆炸贴」逐区精确坐标化描述，区分主大格与小分镜格的真实左右上下方位！
3. 【前景主角 vs 背景路人严禁混算】：`subject_count` **只统计前景需要用户抽卡替换的核心主角人数**！背景里小比例、背对/侧背对镜头、穿统一制服干活的工作人员/技师/观众/路人**绝不能计入 `subject_count`**，必须单独写进 `background_npcs`（注明数量、制服/性别与位置）并保留在背景英文描述中（否则下游抽卡会把背景男员工误替换成多个大号随机女角）。
4. 【地平线判别俯仰机位】：先看地平线与物体顶面——如果能看到大片地板斜纹、轮胎顶面、桌面或车顶，地平线偏上，**必为 high-angle 俯拍**！严禁仅因前景人物伸手/拿道具凑近镜头就误判为 low-angle 仰拍。

严格按下面 JSON 字段返回（全部精炼具体、物理可验证、拒绝模板套话）：
{{
  "title": "精准概括当前图片真实版式与画风的名称（含英文副名，例如：非对称左主右三格漫画封面（asymmetric multi-panel magazine cover）或单幅夜景街景等，严禁千篇一律写手账拼贴）",
  "feature": [
    "识别特征1（版面骨架与分栏几何）：明确说明整图分几个大区、主图与小格分别在左还是右/上还是下、各栏大约占宽%、小分镜一共几格及排列方向",
    "识别特征2（人物动作姿态、四肢摆位与机位骨架）：逐区逐格精确写清每个人物的身体朝向（正视/三分之二侧身/正侧身/背身回眸）、躯干倾斜或弯腰拱背幅度、头部转角与视线方向、双手手肘与手掌扶按/举放落点、腿部站/坐/跪/跨步形态，以及与桌椅/地面/门框等物体的物理交互与仰俯机位（严禁只写“站姿/坐姿”四个字）",
    "识别特征3（装帧与装饰锚点）：标题栏、副标题条、斜角丝带、锯齿爆炸贴/角标徽章、底部黑/白留白条各自的精确四角位置与造型",
    "识别特征4（色彩分工与色数）：结合实测 hex 值说明哪几个颜色只用于边框/角标/字体/背景底色，哪块承担暗部与高光",
    "识别特征5（镜头、材质与平涂质感）：结合 flat/sat 数值说明线稿硬度、框线描边样式、赛璐璐还是厚涂、是否有景深虚化"
  ],
  "layers": [
    {{"layer": "版面分区 / 宫格排布", "content": "逐一写清上栏、左栏(占宽%及格数)、右栏(占宽%及格数)、下栏的精确方位与每格景别", "pct": "100%全图结构"}},
    {{"layer": "底 / 背景框线", "content": "外框底色、分格白边/黑底、明度档位及留白带位置", "pct": "大致占比%"}},
    {{"layer": "主体 / 动作与机位骨架", "content": "人数、各画格中人物的精确身体朝向、脊柱弯曲/前倾或弯腰角度、头脸朝向与视线、左右手臂手掌落点、腿膝脚姿态及仰俯视机位（不写死发色/瞳色/服饰名）", "pct": "大致占比%"}},
    {{"layer": "标题 / 徽章涂鸦层", "content": "主标题、副标题横条、锯齿爆炸贴、斜角丝带、底部台词区的精确坐标", "pct": "大致占比%"}},
    {{"layer": "暗部 / 高光锚点", "content": "最暗 p1 落在哪块区域、最亮 p99 高光落在哪（如边框描边/高光点）", "pct": "大致占比%"}}
  ],
  "palette_notes": ["#XXXXXX（用途说明）", "#XXXXXX（用途说明）", "#XXXXXX（用途说明）"],
  "subject_count": 1,
  "background_npcs": "仅写背景里不作为抽卡主角的小比例人员/工作人员/观众（如 4 small distant male pit-crew mechanics in dark navy uniforms working near monitors, inside open hood and car door）；没有则留空字符串",
  "camera_pitch_check": "按地平线高度与可见顶面判别：elevated high-angle downward view（看到大片地面/轮胎顶面/车顶/桌面） | eye-level | low-angle upward view（地平线压底且见天花板）；写明地平线大致在画面 y=?%",
  "lighting_pattern_check": "必须盯着脸颊、额头、锁骨/肩膀与衣袖上的明暗交界线判别，严禁因下雪/阴天/室内就顺口套写 soft diffused light：①若脸/肩/衣上有明显斑驳光斑、树枝/花影硬投影或强明暗切割带，必写 dramatic dappled sunlight (komorebi) with crisp cast shadows across face, shoulder and hair；②若有锐利逆光边缘亮带写 strong rim backlighting with deep shadow pools；③只有全脸全衣完全无硬影、过渡均匀柔和时才写 soft diffused overcast light",
  "is_poster_layout": true,
  "english_style": "75-125词纯版式+背景+渲染英文骨架（【分工纪律】：若画面含前景主角 subject_count>0，这里只写画幅比例、按地平线判定的真实俯仰视角 camera pitch、镜头远近与留白余量、主角所在水平三分位（如 viewer-left third 而不是笼统写 foreground）、大件主体/车辆朝向（如 front bumper angled down-right toward viewer）、背景小比例工作人员 background_npcs、分栏几何、背景材质、**严格匹配 lighting_pattern_check 的真实光影反差（禁止把斑驳光影/硬投影写成 soft diffused light）**与色板/渲染风格，**不要细写主角手臂/手/腿/膝/脚动作**，全部主角动作将由下一步 Pass 2 专门提取，避免前后重复冲突！）：①写清画幅比例、单幅或分栏结构与真实俯仰视角（看到地面/车顶/轮胎顶面必写 high-angle shot looking down，切勿误写 slightly low）；②多格图按 TOP / LEFT COLUMN / RIGHT COLUMN / BOTTOM FOOTER 写清各格位置与占比；③单幅图若含背景路人/技师，用 small distant background staff 简要写明性别/制服/位置（绝不写成主角色）；④禁止把裙摆/衣服上的吊坠/系带/流苏误写成脚或地面散落独立环饰；⑤严禁写死原图主角发色/瞳色/IP名；严禁出现 watermark / signature / artist mark；色板只用于背景/边框/装饰（never altering character hair or outfit colors）；⑥纯文本模型看不到图只返回 {{\"vision_unavailable\": true}}。",
  "key_points": [
    "1. 写法顺序与版式锚定（先锚定整张画的分区几何与主次格位置，再写具体动作与背景，防止版式崩回普通单图）",
    "2. 动作与机位精准复刻（写明每格的身体朝向、脊柱弯曲/前倾角度、手脚扶按支撑点、视线方向与仰俯视角，避免退化成僵硬站姿）",
    "3. 颜色与明度控制（结合实测 mean/p1/nw/lit，防止过曝或暗部死黑）",
    "4. 各格占比与坐标纪律（左右栏宽比例、主格与各小格的大小/间距/白边框写法）",
    "5. 防串色与跨格一致性约束（标题/角标安全隔离、边框清晰度、人物发色瞳色服饰与背景色板解耦）"
  ],
  "pitfalls": [
    {{"symptom": "版式错位或退化成普通单图/左右颠倒的错格（症状1）", "reason": "具体根因与如何按本图左右上下坐标写清占位"}},
    {{"symptom": "颜色发灰、过曝或底框融成一团（症状2）", "reason": "具体根因与实测色板/边框分离改法"}},
    {{"symptom": "跨格角色换脸变装或角标文字压脸（症状3）", "reason": "具体根因与安全区隔离改法"}},
    {{"symptom": "各分镜透视/景别雷同无节奏感（症状4）", "reason": "主画格与各辅助小格如何区分景别视角"}}
  ]
}}"""

    prefer_id = str((b or {}).get("provider_id") or "").strip()
    sorted_providers, err = _sorted_vision_providers(context, prefer_id)
    if err:
        return _json({"ok": False, "error": err}, 400)

    with tempfile.TemporaryDirectory() as td:
        ip = Path(td) / "vision_analyze.png"
        await asyncio.to_thread(ip.write_bytes,img_bytes)
        errors = []
        for prov in sorted_providers:
            pid = _provider_id(prov) or "provider"
            try:
                resp = await asyncio.wait_for(
                    prov.text_chat(
                        prompt=prompt,
                        session_id=uuid.uuid4().hex,
                        image_urls=[str(ip)],
                        system_prompt="你是资深 AI 绘画构图与提示词工程师。必须亲自看到输入图像才能分析；若未收到图像或不支持看图，直接输出 {\"vision_unavailable\": true}，严禁编造。",
                    ),
                    timeout=55.0,
                )
                txt = (getattr(resp, "completion_text", None) or "").strip()
                if not txt:
                    errors.append(f"{pid}: 返回空")
                    continue
                doc = _extract_json_obj(txt)
                if not doc:
                    errors.append(f"{pid}: 未返回有效题材 JSON")
                    continue

                if doc.get("vision_unavailable"):
                    errors.append(f"{pid}: 模型不支持识图")
                    continue
                if not isinstance(doc.get("title"),str) or not doc["title"].strip():
                    errors.append(f"{pid}: 题材缺少标题")
                    continue
                for field in ("layers","pitfalls"):
                    rows = doc.get(field)
                    doc[field] = [row for row in rows if isinstance(row,dict)] if isinstance(rows,list) else []
                for field in ("key_points","feature","palette_notes"):
                    rows = doc.get(field)
                    doc[field] = [row for row in rows if isinstance(row,str)] if isinstance(rows,list) else []
                if not isinstance(doc.get("is_poster_layout"),bool):
                    doc.pop("is_poster_layout",None)

                # 清理 Pass 1 中残留的水印/签名要求与脱离服饰的角落饰品误写
                base_en = _clean_genre_en(str(doc.get("english_style") or ""))
                doc["english_style"] = base_en

                # Pass 2：有人物时单独跑一次「纯动作与关节坐标拆解」，消除多任务长文本导致的左右镜像幻觉与重复冲突
                sc_val = doc.get("subject_count")
                try:
                    has_person = (sc_val is None) or (int(sc_val) > 0)
                except Exception:
                    has_person = True
                if has_person:
                    pose_prompt = """你是专业的二次元人体姿态、重力轴向与关节定位工程师。**忽略画风、色板、HEX、水印、排版理论以及背景里的小比例工作人员/路人/观众**，只盯着图中**前景核心主角**的真实肢体坐标（x=0最左~1000最右，y=0最顶~1000最底）、真实地平线俯仰视角与身体倒置/重力朝向做精确拆解，只返回一个合法 JSON 对象：

{
  "asymmetric": true,
  "horizon_and_camera_pitch": "先标地平线大致 y 值(0顶~1000底)再判俯仰：若能看到大片地面/车顶/轮胎顶面/桌面且地平线偏上，必写 elevated high-angle downward view (approx XX° above)；平视写 eye-level；只有地平线压底且见天花板才写 low-angle！严禁因前景伸手/举道具误判 low-angle",
  "hero_horizontal_zone": "明确前景主角实际占据的水平区间：viewer-left third | center-left | center | center-right | viewer-right third（必须看头部与腰部中心 x 坐标，不要把左三分人物写成居中）",
  "camera": "精确机位视角、景别与真实俯仰角度（与 horizon_and_camera_pitch 严格一致）",
  "framing_margin": "tight close-up cropped at edges | balanced normal | slightly zoomed out with generous margins（并务必写明下边缘精确裁切解剖位置，例如 bottom edge cuts at upper chest/mid-chest with waist and obi NOT visible，或 cuts at mid-thigh，或 full body feet visible，严禁把胸上近景拉远成半身腰景）",
  "body_orientation_and_gravity": "必须先判别整体轴向与重力：upright standing | seated | supine face-up | prone | arched horizontally / inverted suspended upside-down；写明头是否低于臀或与躯干呈横向倒悬弓背、胸腹朝向（面朝下/朝上/侧向），以及长发/垂落衣摆受重力垂直向哪个边缘垂坠",
  "anchor_side_orientation": "明确写清画面左右两侧分别对应身体的哪一端及大件参照物方位（例如：主角在画面左三分、头朝上略倾、扳手伸向左上；赛车占右半并车头朝右下斜停）",
  "head": {"xy": ["x", "y"], "tilt": "正/倒/微歪角度与朝向", "gaze": "必须写明视线具体落点目标（looking directly down at flower/prop in hand | direct eye contact at viewer | off-frame viewer-left/right），禁止笼统写 cast downward", "expression": "眼眉嘴角神态"},
  "torso": {"posture": "倒悬弓背/仰卧/俯卧/侧坐/前倾弯腰/站立等", "angle": "躯干脊柱弧线角度与扭转方向"},
  "viewer_left_arm": {"visibility": "visible | occluded | cropped_off_frame", "elbow_xy": ["x", "y"], "hand_xy": ["x", "y"], "action": "画面左侧手臂状态（注明手肘起源位置如 lower-center vs far-left edge；若反绑在身后/被遮挡必须写 pulled/bound behind back 或 occluded，切勿脑补伸到前景），若有握物兼伸指比划要写清具体手势；不可见时坐标填 null"},
  "viewer_right_arm": {"visibility": "visible | occluded | cropped_off_frame", "elbow_xy": ["x", "y"], "hand_xy": ["x", "y"], "action": "画面右侧手臂真实位置（注明手肘起源是胸前中下还是右外缘，避免手部向外漂移）与遮挡/反绑/叉腰/扶撑状态", "holding_shape": "手里真实所握物体几何造型或 empty / hidden"},
  "knee_thigh_gap": "tightly pressed together touching (zero gap) | slightly apart | bent knees tucked upward toward upper edge | spread wide",
  "legs": {"front_leg": "哪条大腿/膝盖更靠镜头前景、哪条在后侧叠压", "asymmetry": "两条腿各自弯折角度与延伸方向（区分向右上抬起 vs 向左下垂，并明确区分下垂的白色布条/飘带/流苏不是腿或脚）"},
  "viewer_left_foot": {"visibility": "visible | occluded | cropped_off_frame", "xy": ["x", "y"], "relative_height": "top-right/upper/middle/lower/cropped_or_occluded", "angle": "若可见写出靴尖/脚尖朝向与弯曲状态；若贴边被裁切或藏在身后必须写 cropped/occluded 且 xy 填 null，严禁脑补垂到底部"},
  "viewer_right_foot": {"visibility": "visible | occluded | cropped_off_frame", "xy": ["x", "y"], "relative_height": "top-right/upper/middle/lower/cropped_or_occluded", "angle": "同上，如实标注可见性，切勿把垂落裙摆/布带流苏当成脚"},
  "multi_panel_note": "若为多格图，简述各小格动作差异；单图留空",
  "pose_prompt_en": "90-140词唯一权威主角动作复刻英文段（严禁任何发色/瞳色/IP/水印/签名/鞋袜衣物名！）：①先写 framing_margin（含下缘精确裁切解剖部位，如 bottom edge cuts at mid-chest, waist NOT visible）、真实 camera 俯仰角度（与 horizon_and_camera_pitch 一致）以及主角精确水平位置；②首句按 body_orientation_and_gravity 与 anchor_side_orientation 写明整体姿态与重力方向；③若 asymmetric=true 必写 strongly asymmetrical pose, not mirrored；④严格按 visibility 写 viewer-left / viewer-right 手臂起源位置（例如手从胸前中下向上抬而非从右边缘伸入）、持物与手指比划姿态；⑤严格按 knee_thigh_gap 与双脚 visibility 写膝盖与腿靴朝向（只写腿脚姿势不写死鞋袜款式；若裁切/遮挡则明确写 cropped/tucked behind）；⑥写明头部倾斜角度与视线**精确落点目标**（如 gazing directly down at the blossom touching her fingertips），以及口型神态。"
}"""
                    try:
                        p_resp = await asyncio.wait_for(
                            prov.text_chat(
                                prompt=pose_prompt,
                                session_id=uuid.uuid4().hex,
                                image_urls=[str(ip)],
                                system_prompt="你是精准的人体姿态、地平线俯仰与空间坐标拆解工程师。忽略背景小比例工作人员/路人，只拆解前景核心主角；先依据地平线高度和可见顶面判定真实俯仰角度，再严格以观看者视角（viewer-left / viewer-right）标注位置、身体倒悬/卧立朝向及肢体可见性，严禁镜像对称脑补或误判低机位。",
                            ),
                            timeout=40.0,
                        )
                        p_txt = (getattr(p_resp, "completion_text", None) or "").strip()
                        p_doc = _extract_json_obj(p_txt)
                        if isinstance(p_doc, dict) and p_doc.get("pose_prompt_en"):
                            pose_en = _clean_genre_en(str(p_doc.get("pose_prompt_en") or ""))
                            if pose_en:
                                doc["pose_audit"] = p_doc
                                _no_pipe = lambda v: str(v or "").replace("|", "／").strip()
                                l_arm = p_doc.get("viewer_left_arm") or {}
                                r_arm = p_doc.get("viewer_right_arm") or {}
                                l_ft = p_doc.get("viewer_left_foot") or {}
                                r_ft = p_doc.get("viewer_right_foot") or {}
                                lh = l_arm.get("hand_xy") or []
                                rh = r_arm.get("hand_xy") or []
                                lf = l_ft.get("xy") or []
                                rf = r_ft.get("xy") or []
                                h_pitch = _no_pipe(p_doc.get("horizon_and_camera_pitch") or doc.get("camera_pitch_check") or "")
                                h_zone = _no_pipe(p_doc.get("hero_horizontal_zone") or "")
                                orient = _no_pipe(p_doc.get("body_orientation_and_gravity") or (p_doc.get("torso") or {}).get("posture") or "")
                                anchor_lr = _no_pipe(p_doc.get("anchor_side_orientation") or "")
                                l_act = _no_pipe(l_arm.get("action") or "")
                                r_act = _no_pipe(r_arm.get("action") or "")
                                l_vis = _no_pipe(l_arm.get("visibility") or "visible")
                                r_vis = _no_pipe(r_arm.get("visibility") or "visible")
                                lf_vis = _no_pipe(l_ft.get("visibility") or l_ft.get("relative_height") or "")
                                rf_vis = _no_pipe(r_ft.get("visibility") or r_ft.get("relative_height") or "")
                                leg_as = _no_pipe((p_doc.get("legs") or {}).get("asymmetry") or "")
                                k_gap = _no_pipe(p_doc.get("knee_thigh_gap") or "")
                                fm = _no_pipe(p_doc.get("framing_margin") or "")
                                bg_npcs = _no_pipe(doc.get("background_npcs") or "")
                                audit_txt = (
                                    f"视角/地平线={h_pitch}；主角水平位={h_zone}；轴向与重力={orient}；左右端={anchor_lr}；"
                                    f"不对称={bool(p_doc.get('asymmetric'))}；留白={fm}；双膝={k_gap}；"
                                    f"左臂手[{l_vis}]{lh}({l_act}) vs 右臂手[{r_vis}]{rh}({r_act})；"
                                    f"双腿:{leg_as}；左脚[{lf_vis}]{lf} vs 右脚[{rf_vis}]{rf}"
                                    + (f"；背景小人={bg_npcs}" if bg_npcs else "")
                                )
                                doc["layers"].append({"layer": "动作关节坐标复核", "content": audit_txt, "pct": "动作锚点"})
                                bg_tail = ""
                                if bg_npcs and bg_npcs.lower() not in base_en.lower():
                                    bg_tail = f" BACKGROUND STAFF (do not replace with hero characters): {bg_npcs}."
                                doc["english_style"] = _clean_genre_en(
                                    f"{base_en}.{bg_tail} EXACT POSE & CAMERA: {pose_en}."
                                    if base_en else f"{pose_en}.{bg_tail}"
                                )
                    except Exception:
                        pass

                return _json({"ok": True, "analysis": doc, "provider": pid})
            except Exception as e:
                errors.append(f"{pid}: {e}")
        return _json({"ok": False, "error": "视觉模型调用失败（请确认 AstrBot 已启用支持识图的多模态模型）：" + " | ".join(errors[:3])}, 502)


async def _diff_fix_genre_vision(raw_body: bytes | None, context: Any) -> tuple[int, str, bytes]:
    """对比原图（图1）与生成图（图2），自动诊断差异并输出修正后的英文出图骨架与失败模式。"""
    import asyncio

    def _json(data: Any, status: int = 200) -> tuple[int, str, bytes]:
        return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8")

    try:
        b = _request_data.get() if _request_data.get() is not None else _validated_payload(raw_body)
    except Exception:
        b = {}
    if not isinstance(b, dict):
        b = {}

    def _strip_b64(val: Any) -> str:
        s = str(val or "").strip()
        return s.split(",", 1)[1] if "," in s else s

    orig_raw = _strip_b64(b.get("orig_b64"))
    gen_raw = _strip_b64(b.get("gen_b64"))
    if not orig_raw or not gen_raw:
        return _json({"ok": False, "error": "请同时提供「原图」与「生成图」两张图片"}, 400)
    try:
        orig_bytes = await asyncio.to_thread(_decode_image, orig_raw)
        gen_bytes = await asyncio.to_thread(_decode_image, gen_raw)
    except Exception as e:
        return _json({"ok": False, "error": f"图片解码失败：{e}"}, 400)

    if context is None:
        return _json({"ok": False, "error": "未拿到 AstrBot context，无法调用视觉模型"}, 500)

    cur_title = str(b.get("current_title") or "").strip()
    cur_en = str(b.get("current_en") or "").strip()
    cur_pit = str(b.get("current_pitfalls") or "").strip()[:1200]
    user_hint = str(b.get("user_hint") or "").strip()[:400]

    prompt = f"""你是资深的 AI 绘画构图复盘与提示词工程师。我将提供 **2 张图**：
- **图 1 = 原图参考（目标构图、机位、光影、裁切、动作与背景基准）**
- **图 2 = 按当前题材卡生成的图**

当前题材卡名称：{cur_title or '（未填写）'}
当前英文出图骨架：{cur_en or '（空，请根据图1重写完整英文骨架）'}
当前已记录失败模式：{cur_pit or '（无）'}
用户补充吐槽/关注点：{user_hint or '（无，请自行全面对比找差距）'}

请逐项严格对比图 1 与图 2，找出**最核心的复刻差距**，重点核查以下 7 项：
1. **主角人数 vs 背景小人**：图 1 是否只有少数前景主角（如 1 人）+ 背景小比例工作人员/路人？图 2 是否错把路人当成多个大号主角？
2. **地平线与俯仰机位**：看地面/桌面/车顶/轮胎顶面可见度，图 2 是否把俯拍画成了平视/仰拍（或反之）？
3. **景别与下边缘裁切**：图 2 是否把胸上近景拉远成了腰景/半身像，或把贴边裁切强行补全？
4. **主角水平占位与大件朝向**：主角在画面左/中/右三分位是否偏移？车辆/花枝/刀柄等大件的方位与朝向是否一致？
5. **身体重力轴向、肢体起源与视线落点**：倒悬/弯腰/仰卧朝向是否正确？左右臂是从胸前中下抬起还是外缘伸入？裁切或遮挡的手脚是否被乱画？眼神是否盯着原图同一个目标？
6. **光影反差与明暗切割**：图 1 是否有斑驳树影/硬日光（komorebi）/强逆光边缘与深阴影？图 2 是否被洗成了平平的柔光或棚拍光？
7. **多余文字/错色/氛围跑偏**：图 2 是否出现原图没有的文字、错误色调或丢失背景层次（景深虚化/冷暖对比）？

只返回一个合法 JSON 对象（不要输出代码块外的多余解释）：
{{
  "vision_unavailable": false,
  "subject_count": 1,
  "summary_cn": "一句话精炼概括这次修正了哪 2-3 个关键差距",
  "diff_points": [
    "差距1（维度名）：图1是什么 vs 图2错成了什么",
    "差距2（维度名）：图1是什么 vs 图2错成了什么",
    "差距3（维度名）：图1是什么 vs 图2错成了什么"
  ],
  "pitfalls_add": [
    {{"symptom": "简短失败症状", "reason": "导致该差距的根因及提示词具体改法"}}
  ],
  "fixed_english_style": "修正后的完整英文出图骨架（保留原骨架中准确的空间与色板约束；直接改写或删除导致图2跑偏的错句，强化缺失的俯仰机位、下缘裁切解剖位置、光影反差、手臂起源、视线精确落点、主角水平三分位及 BACKGROUND STAFF 描述；严格使用 viewer-left/viewer-right；严禁写死原图角色发色/瞳色/IP名；严禁出现 watermark/signature/artist mark；若无文字标题则明确 no text, no title bar；若含人物动作请保留 EXACT POSE & CAMERA: 段落）"
}}"""

    prefer_id = str(b.get("provider_id") or "").strip()
    sorted_providers, err = _sorted_vision_providers(context, prefer_id)
    if err:
        return _json({"ok": False, "error": err}, 400)

    with tempfile.TemporaryDirectory() as td:
        p_orig = Path(td) / "orig.png"
        p_gen = Path(td) / "gen.png"
        await asyncio.to_thread(p_orig.write_bytes, orig_bytes)
        await asyncio.to_thread(p_gen.write_bytes, gen_bytes)
        errors = []
        for prov in sorted_providers:
            pid = _provider_id(prov) or "provider"
            try:
                resp = await asyncio.wait_for(
                    prov.text_chat(
                        prompt=prompt,
                        session_id=uuid.uuid4().hex,
                        image_urls=[str(p_orig), str(p_gen)],
                        system_prompt="你是严谨的双图对比复盘与提示词修正专家。图1为原图基准，图2为生成图；必须亲自看到两张图才能对比，若未收到图像或不支持识图，直接输出 {\"vision_unavailable\": true}，严禁编造。",
                    ),
                    timeout=65.0,
                )
                txt = (getattr(resp, "completion_text", None) or "").strip()
                if not txt:
                    errors.append(f"{pid}: 返回空")
                    continue
                doc = _extract_json_obj(txt)
                if not doc:
                    errors.append(f"{pid}: 未返回有效 JSON")
                    continue
                if doc.get("vision_unavailable"):
                    errors.append(f"{pid}: 模型不支持识图")
                    continue
                fixed_en = _clean_genre_en(str(doc.get("fixed_english_style") or "").strip())
                if not fixed_en:
                    errors.append(f"{pid}: 未返回修正后的英文骨架")
                    continue
                doc["fixed_english_style"] = fixed_en
                doc["diff_points"] = [str(x).strip() for x in (doc.get("diff_points") or []) if str(x).strip()][:8]
                pits = []
                for row in (doc.get("pitfalls_add") or []):
                    if isinstance(row, dict) and (row.get("symptom") or row.get("reason")):
                        pits.append({
                            "symptom": str(row.get("symptom") or "").replace("|", "／").strip(),
                            "reason": str(row.get("reason") or "").replace("|", "／").strip(),
                        })
                doc["pitfalls_add"] = pits[:5]
                if doc.get("subject_count") is not None:
                    try:
                        doc["subject_count"] = max(0, min(5, int(doc["subject_count"])))
                    except Exception:
                        doc.pop("subject_count", None)
                return _json({"ok": True, "result": doc, "provider": pid})
            except Exception as e:
                errors.append(f"{pid}: {e}")
        return _json({"ok": False, "error": "双图对比修卡失败（请确认所选模型支持同时看两张图）：" + " | ".join(errors[:3])}, 502)


_COVER_BAN_RE = re.compile(
    r"\b(?:masterpiece|best quality|very aesthetic|ultra-detailed|highly detailed|absurdres|award winning|top quality|amazing quality|"
    r"contax|portra|polaroid|leica|unreal engine|octane|blender cycles|blue archive|genshin impact|pokemon|nintendo|naruto|honkai|arknights|fate/grand order|"
    r"censored|mosaic censoring|bar censor|watermark|signature|worst quality|bad anatomy|lowres|blurry|cosplay)\b",
    re.I,
)


_CN_PUNCT_MAP = str.maketrans({
    "，": ", ", "。": ". ", "；": "; ", "：": ": ", "！": "! ", "？": "? ",
    "（": " (", "）": ") ", "、": ", ", "“": '"', "”": '"', "‘": "'", "’": "'",
})
_COVER_OVERHEAD_RE = re.compile(r"\boverhead(?:\s+(?:shot|view|angle|camera))?\b", re.I)


def _clean_cover_text(s: str) -> str:
    cleaned = _COVER_BAN_RE.sub("", str(s or ""))
    # lint 关 3：机位 overhead 会退化成正常立姿，统一改写为 high-angle
    cleaned = _COVER_OVERHEAD_RE.sub("high-angle view from about sixty degrees above", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip(" ,;")


def _clean_cover_en(s: str) -> str:
    """英文 caption 专用：再把中文标点换成英文标点（lint 关 5）。"""
    return re.sub(r"\s{2,}", " ", _clean_cover_text(s).translate(_CN_PUNCT_MAP)).strip(" ,;")


def _extract_json_obj(txt: str) -> dict[str, Any] | None:
    """从模型回复里稳定提取第一个合法 JSON 对象（兼容 ```json 代码块与前后夹杂说明）。"""
    s = str(txt or "")
    if len(s)>512*1024:
        return None
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", s, re.I)
    cands = [fence.group(1)] if fence else []
    cands.append(s)
    for candidate in cands:
        obj = _model_json(candidate)
        if obj is not None:
            return obj
    return None


def _load_custom_cover_meta(base_dir: Path, *, strict=False) -> dict[str, dict[str, str]]:
    mp = _safe_file(base_dir, "references/cover-layouts/_meta.json")
    if not mp.is_file():
        return {}
    try:
        data = json.loads(mp.read_text(encoding="utf-8-sig"))
        if strict and not isinstance(data,dict):
            raise ValueError("格式错误")
        return data if isinstance(data, dict) else {}
    except Exception:
        if strict:
            raise ValueError("布局索引读取失败，已阻止覆盖")
        return {}


def _save_custom_cover_meta(base_dir: Path, meta_map: dict[str, dict[str, str]]) -> None:
    mp = _safe_file(base_dir, "references/cover-layouts/_meta.json")
    mp.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(meta_map, ensure_ascii=False, indent=2) + "\n"
    _atomic(mp, content, encoding="utf-8")
    _mirror_write(Path("references/cover-layouts/_meta.json"), content)


def _list_cover_layouts(base_dir: Path) -> list[dict[str, Any]]:
    cl_dir = base_dir / "references" / "cover-layouts"
    custom_meta = _load_custom_cover_meta(base_dir)
    layouts: list[dict[str, Any]] = []
    if not cl_dir.is_dir():
        return layouts

    def _sort_key(p: Path) -> tuple[int, str]:
        m = re.match(r"^L(\d+)", p.stem, re.I)
        return (int(m.group(1)) if m else 999, p.stem)

    for p in sorted(cl_dir.glob("*.json"), key=_sort_key):
        if p.name.startswith("_") or p.is_symlink():
            continue
        meta = next((v for k,v in COVER_LAYOUT_META.items() if k.casefold()==p.stem.casefold()),None) or custom_meta.get(p.stem) or {"name": p.stem, "desc": ""}
        layouts.append({
            "id": p.stem,
            "name": meta.get("name") or p.stem,
            "desc": meta.get("desc") or "",
            "builtin": any(k.casefold()==p.stem.casefold() for k in COVER_LAYOUT_META),
        })
    return layouts


_NON_CHAT_MODEL_RE = re.compile(r"embed|rerank|whisper|tts|stt|audio", re.I)
_VISION_MODEL_RE = re.compile(r"vision|vl\b|gemini|gpt-4|gpt-5|claude|4o|kimi|glm-4v|step-1v|doubao.*vision|qwen.*vl", re.I)


def _provider_id(pv: Any) -> str:
    pid = str(getattr(pv, "id", "") or "").strip()
    if not pid:
        cfg = getattr(pv, "provider_config", None)
        if isinstance(cfg, dict):
            pid = str(cfg.get("id") or "").strip()
    if not pid:
        meta_fn = getattr(pv, "meta", None)
        if callable(meta_fn):
            try:
                pid = str(getattr(meta_fn(), "id", "") or "").strip()
            except Exception:
                pid = ""
    return pid


def _provider_model_name(pv: Any) -> str:
    cfg = getattr(pv, "provider_config", None)
    for getter in (
        lambda: pv.get_model() if callable(getattr(pv, "get_model", None)) else "",
        lambda: getattr(pv, "model_name", ""),
        lambda: cfg.get("model", "") if isinstance(cfg, dict) else "",
        lambda: getattr(pv.meta(), "model", "") if callable(getattr(pv, "meta", None)) else "",
        lambda: getattr(pv, "model", ""),
    ):
        try:
            v = str(getter() or "").strip()
            if v:
                return v
        except Exception:
            pass
    return ""


def _provider_is_vision(pv: Any) -> bool:
    cfg = getattr(pv, "provider_config", None)
    if isinstance(cfg, dict):
        mods = cfg.get("modalities")
        if isinstance(mods, (list, tuple)) and any(str(x).lower() in ("image", "vision") for x in mods):
            return True
    pid = _provider_id(pv)
    model = _provider_model_name(pv)
    ptype = str(getattr(pv, "provider_type", "") or (cfg.get("type") if isinstance(cfg, dict) else "") or "")
    return bool(_VISION_MODEL_RE.search(f"{pid} {model} {ptype}"))


def _collect_chat_providers(context: Any) -> tuple[list[Any], Any, str]:
    if context is None:
        return [], None, "未拿到 AstrBot context，无法读取大模型列表"
    cur = None
    providers: list[Any] = []
    seen_ids: set[str] = set()

    def _add(pv: Any) -> None:
        if pv is None:
            return
        pid = _provider_id(pv)
        if pid and pid in seen_ids:
            return
        if pv in providers:
            return
        if pid:
            seen_ids.add(pid)
        providers.append(pv)

    try:
        cur = context.get_using_provider()
        _add(cur)
    except Exception:
        pass
    try:
        for p in (context.get_all_providers() or []):
            _add(p)
    except Exception:
        pass
    try:
        pm = getattr(context, "provider_manager", None)
        inst_map = getattr(pm, "inst_map", None) if pm is not None else None
        if isinstance(inst_map, dict):
            for p in inst_map.values():
                _add(p)
    except Exception:
        pass
    if not providers:
        return [], cur, "AstrBot 未配置任何可用大模型提供商"
    filtered = []
    for pv in providers:
        cfg = getattr(pv, "provider_config", None)
        blob = " ".join([
            _provider_id(pv),
            _provider_model_name(pv),
            str(getattr(pv, "provider_type", "") or (cfg.get("type") if isinstance(cfg, dict) else "") or ""),
        ])
        if _NON_CHAT_MODEL_RE.search(blob):
            continue
        filtered.append(pv)
    return (filtered or providers), cur, ""


def _effective_prefer_id(prefer_id: str = "") -> str:
    return str(prefer_id or _read_ui_state().get("ai_provider") or "").strip()


def _select_explicit_provider(providers: list[Any], pref: str) -> tuple[list[Any], str]:
    picked = [p for p in providers if _provider_id(p) == pref]
    if not picked:
        picked = [p for p in providers if _provider_model_name(p) == pref]
    if not picked:
        return [], f"未找到所选 AI 模型「{pref}」（可能已在 AstrBot 停用或变更，请点 ↻ 刷新列表或切回自动推荐）"
    return [picked[0]], ""


def _prioritize_provider(providers: list[Any], prefer_id: str = "") -> list[Any]:
    pref = _effective_prefer_id(prefer_id)
    if not pref:
        return providers
    picked, _ = _select_explicit_provider(providers, pref)
    return picked if picked else providers


def _read_cmd_config_providers() -> list[dict[str, Any]]:
    cfg_path = PLUGIN_DIR.parent.parent / "cmd_config.json"
    if not cfg_path.is_file():
        return []
    try:
        doc = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for raw in (doc.get("provider") or []):
        if not isinstance(raw, dict) or not raw.get("enable", True):
            continue
        pid = str(raw.get("id") or "").strip()
        if not pid:
            continue
        model = str(raw.get("model") or ((raw.get("model_config") or {}).get("model") if isinstance(raw.get("model_config"), dict) else "") or "").strip()
        ptype = str(raw.get("type") or raw.get("provider") or raw.get("provider_source_id") or "").strip()
        if _NON_CHAT_MODEL_RE.search(f"{pid} {model} {ptype}"):
            continue
        mods = raw.get("modalities")
        is_vis = bool(
            (isinstance(mods, (list, tuple)) and any(str(x).lower() in ("image", "vision") for x in mods))
            or _VISION_MODEL_RE.search(f"{pid} {model} {ptype}")
        )
        disp = model or pid
        out.append({
            "id": pid,
            "model": model,
            "type": ptype,
            "is_vision": is_vis,
            "is_default": False,
            "label": f"{'[视觉] ' if is_vis else ''}{disp}",
        })
    return out


def _list_ai_providers(context: Any) -> dict[str, Any]:
    providers, cur, err = _collect_chat_providers(context)
    cur_id = _provider_id(cur) if cur is not None else ""
    saved_id = str(_read_ui_state().get("ai_provider") or "").strip()
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for pv in providers:
        pid = _provider_id(pv)
        if not pid or pid in seen_ids:
            continue
        seen_ids.add(pid)
        cfg = getattr(pv, "provider_config", None)
        model = _provider_model_name(pv)
        ptype = str(getattr(pv, "provider_type", "") or (cfg.get("type") if isinstance(cfg, dict) else "") or "").strip()
        is_vis = _provider_is_vision(pv)
        is_def = bool(pv is cur or (cur_id and pid == cur_id))
        tag_vis = "[视觉] " if is_vis else ""
        if model and pid.endswith("/" + model):
            disp = model
        elif model and model.lower() not in pid.lower():
            disp = f"{pid} · {model}"
        else:
            disp = pid
        def_part = " (当前默认)" if is_def else ""
        items.append({
            "id": pid,
            "model": model,
            "type": ptype,
            "is_vision": is_vis,
            "is_default": is_def,
            "label": f"{tag_vis}{disp}{def_part}",
        })
    if not items:
        items = _read_cmd_config_providers()
    return {"ok": True, "selected": saved_id, "providers": items, "error": err if not items else ""}


def _sorted_vision_providers(context: Any, prefer_id: str = "") -> tuple[list[Any], str]:
    providers, _cur, err = _collect_chat_providers(context)
    if err:
        return [], err

    pref = _effective_prefer_id(prefer_id)
    if pref:
        return _select_explicit_provider(providers, pref)

    def _vision_score(pv: Any) -> int:
        if _provider_is_vision(pv):
            return 10
        blob = f"{_provider_id(pv)} {_provider_model_name(pv)}".lower()
        if re.search(r"deepseek-r1|deepseek-reasoner|o1-mini|o3-mini|qwen-?math|coder", blob):
            return -10
        return 1

    sorted_providers = sorted(providers, key=_vision_score, reverse=True)
    if not sorted_providers:
        return [], "当前配置的模型均不支持图像识别"
    return sorted_providers, ""


def _sorted_text_providers(context: Any, prefer_id: str = "") -> tuple[list[Any], str]:
    """按聊天大模型优先级排序；若用户手动指定了模型，则严格仅使用所选模型不静默降级。"""
    providers, _cur, err = _collect_chat_providers(context)
    if err:
        return [], err
    pref = _effective_prefer_id(prefer_id)
    if pref:
        return _select_explicit_provider(providers, pref)
    return providers, ""


def _detect_bbox_space(doc: dict[str, Any]) -> str:
    """整张图统一判定一次坐标系，避免同图内不同框被按不同坐标系缩放导致错位穿模。"""
    vals: list[float] = []
    boxes = [doc.get("character_bbox_norm")]
    boxes += [p.get("bbox_norm") for p in (doc.get("panels") or []) if isinstance(p, dict)]
    boxes += [t.get("bbox_norm") for t in (doc.get("texts") or []) if isinstance(t, dict)]
    for b in boxes:
        if isinstance(b, (list, tuple)) and len(b) == 4:
            try:
                vals.extend(float(v) for v in b)
            except Exception:
                pass
    if not vals:
        return "norm1000"
    gmax = max(vals)
    if gmax <= 1.5:
        return "unit"
    if gmax <= 1000.5:
        return "norm1000"
    return "pixel"


def _scale_norm_bbox(box: Any, cw: int, ch: int, fallback: list[int], space: str = "norm1000", iw: int = 0, ih: int = 0) -> list[int]:
    if not (isinstance(box, (list, tuple)) and len(box) == 4):
        return list(fallback)
    try:
        vals = [float(v) for v in box]
    except Exception:
        return list(fallback)
    if space == "unit":
        nx1, ny1, nx2, ny2 = [v * 1000.0 for v in vals]
    elif space == "pixel":
        # 模型看到的是原图，像素坐标必须按原图尺寸归一化，而不是按目标画布
        sw, sh = max(1, iw or cw), max(1, ih or ch)
        nx1, ny1, nx2, ny2 = vals[0] * 1000.0 / sw, vals[1] * 1000.0 / sh, vals[2] * 1000.0 / sw, vals[3] * 1000.0 / sh
    else:
        nx1, ny1, nx2, ny2 = vals
    nx1, ny1, nx2, ny2 = [max(0.0, min(1000.0, v)) for v in (nx1, ny1, nx2, ny2)]
    if nx1 > nx2:
        nx1, nx2 = nx2, nx1
    if ny1 > ny2:
        ny1, ny2 = ny2, ny1
    x1 = max(16, min(cw - 64, int(round((nx1 / 1000.0 * cw) / 8.0) * 8)))
    y1 = max(16, min(ch - 64, int(round((ny1 / 1000.0 * ch) / 8.0) * 8)))
    x2 = max(x1 + 48, min(cw - 16, int(round((nx2 / 1000.0 * cw) / 8.0) * 8)))
    y2 = max(y1 + 48, min(ch - 16, int(round((ny2 / 1000.0 * ch) / 8.0) * 8)))
    return [x1, y1, x2, y2]


def _bbox_overlap_ratio(a: list[int], b: list[int]) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])) or 1
    return inter / small


def _cover_overlap_warnings(draft: dict[str, Any]) -> list[str]:
    """检查主图与分镜、分镜与分镜之间的严重重叠（小框被覆盖 >60%）。"""
    items = draft.get("items") or []
    named: list[tuple[str, list[int]]] = []
    pn = 0
    for it in items:
        if it.get("label") == "character":
            named.append(("主图人物", it["bbox"]))
        elif it.get("label") == "object" and "overlapping_props" not in (it.get("tags") or []):
            pn += 1
            named.append((f"分镜 {pn}", it["bbox"]))
    warns = []
    for i in range(len(named)):
        for j in range(i + 1, len(named)):
            r = _bbox_overlap_ratio(named[i][1], named[j][1])
            if r > 0.6:
                warns.append(f"{named[i][0]} 与 {named[j][0]} 重叠 {int(r * 100)}%")
    return warns


def _sanitize_cover_draft(doc: dict[str, Any], cw: int, ch: int, iw: int = 0, ih: int = 0) -> dict[str, Any]:
    space = _detect_bbox_space(doc)
    pal = [str(x).strip() for x in (doc.get("palette") or []) if re.match(r"^#[0-9A-Fa-f]{6}$", str(x).strip())][:5]
    if not pal:
        pal = ["#F5EEF4", "#26212A", "#FF5A8A", "#FFFFFF"]
    canvas = str(doc.get("canvas") or "collage").strip()
    if canvas not in ("single", "multi_panel", "collage"):
        canvas = "collage"
    sum_cap = _clean_cover_en(doc.get("summary_caption") or "") or (
        "Vertical anime multi-panel magazine cover collage, asymmetrical framed layout with crisp borders and tonal separation, All characters are adult women in their twenties, thin frame gutters, graphic typography accents."
    )
    items: list[dict[str, Any]] = []
    hero_cap = _clean_cover_en(doc.get("character_caption") or "") or (
        "Main heroine in expressive upper-body shot filling the primary hero frame, crisp cel-shaded linework and clear rim highlights."
    )
    hero_box = _scale_norm_bbox(doc.get("character_bbox_norm"), cw, ch, [32, 176, int(cw * 0.64) // 8 * 8, int(ch * 0.72) // 8 * 8], space, iw, ih)
    items.append({"label": "character", "caption": hero_cap, "bbox": hero_box})

    panels = doc.get("panels") or []
    panel_idx = 0
    for i, pan in enumerate(panels[:10]):
        if not isinstance(pan, dict):
            continue
        fy1 = max(16, min(ch - 112, 200 + panel_idx * 180))
        pbox = _scale_norm_bbox(pan.get("bbox_norm"), cw, ch, [int(cw * 0.68) // 8 * 8, fy1, cw - 32, min(ch - 16, fy1 + 160)], space, iw, ih)
        pcap = _clean_cover_en(pan.get("caption") or "") or f"Inset comic panel #{panel_idx + 1} with crisp border depicting a distinct reaction close-up."
        # 避免视觉模型把主图人物本身又重复列成第一个全屏分镜格
        if _bbox_overlap_ratio(pbox, hero_box) > 0.78 and re.search(r"full-bleed|central portrait|primary hero|main (?:portrait|character|figure)", pcap, re.I):
            continue
        panel_idx += 1
        items.append({"label": "object", "caption": pcap, "bbox": pbox, "tags": [f"inset_panel_{panel_idx}"]})
        if panel_idx >= 8:
            break

    props_cap = _clean_cover_en(doc.get("props_caption") or "")
    if props_cap:
        items.append({"label": "object", "caption": props_cap, "bbox": [16, 128, cw - 16, ch - 32], "tags": ["overlapping_props"]})

    texts = doc.get("texts") or []
    for i, tx in enumerate(texts[:12]):
        if not isinstance(tx, dict):
            continue
        tbox = _scale_norm_bbox(tx.get("bbox_norm"), cw, ch, [32, 32, cw - 32, 160], space, iw, ih)
        tcap = _clean_cover_en(tx.get("caption") or "") or f"Graphic decorative typography mark #{i + 1}."
        tlit = _clean_cover_text(tx.get("text") or "") or "TITLE"
        items.append({"label": "text", "caption": tcap, "text": tlit, "bbox": tbox})

    return {
        "width": cw,
        "height": ch,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "canvas": canvas,
            "meta": ["doujinshi cover", "anime illustration"],
            "palette": pal,
            "caption": sum_cap,
        },
        "items": items,
    }


async def _analyze_cover_layout_vision(raw_body: bytes | None, context: Any) -> tuple[int, str, bytes]:
    import asyncio
    import io
    from PIL import Image

    def _json(data: Any, status: int = 200) -> tuple[int, str, bytes]:
        return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8")

    try:
        b = _request_data.get() if _request_data.get() is not None else _validated_payload(raw_body)
    except Exception:
        b = {}
    data_b64 = str((b or {}).get("data_b64") or "").strip()
    if not data_b64:
        return _json({"ok": False, "error": "缺少图片数据"}, 400)
    if "," in data_b64:
        data_b64 = data_b64.split(",", 1)[1]
    if len(data_b64) > 40 * 1024 * 1024:
        return _json({"ok": False, "error": "图片过大（>30MB），请先压缩后再上传"}, 413)
    try:
        from PIL import ImageOps
        def prepare_image():
            raw_bytes = _decode_image(data_b64)
            with Image.open(io.BytesIO(raw_bytes)) as im0:
                # 手机照片 EXIF 旋转校正，否则横竖比例会判反
                im = ImageOps.exif_transpose(im0).convert("RGB")
            iw, ih = im.size
            # 统一重编码为长边 ≤2048 的 PNG，避免后缀与内容不符及超大图被视觉接口拒绝
            scale = min(1.0, 2048.0 / max(iw, ih))
            if scale < 1.0:
                im = im.resize((max(1, int(iw * scale)), max(1, int(ih * scale))), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="PNG", optimize=True)
            img_bytes = buf.getvalue()
            sw, sh = im.size
            return img_bytes,iw,ih,sw,sh
        img_bytes,iw,ih,sw,sh = await asyncio.to_thread(prepare_image)

    except Exception as e:
        return _json({"ok": False, "error": f"图片解码失败：{e}"}, 400)

    ratio = iw / max(1, ih)
    buckets = [(1536, 864), (1536, 1024), (1024, 1024), (1024, 1536), (864, 1536)]
    cw, ch = min(buckets, key=lambda b: abs((b[0] / b[1]) - ratio))

    prefer_id = str((b or {}).get("provider_id") or "").strip()
    sorted_providers, err = _sorted_vision_providers(context, prefer_id)
    if err:
        return _json({"ok": False, "error": err}, 400)

    prompt = f"""请仔细观察这张封面/多格构图参考图（图片尺寸 {sw}×{sh}），用 0~1000 归一化坐标 [x1, y1, x2, y2]（左上角为 0,0，右下角为 1000,1000）精确提取出每个画格与文字区，生成符合 MOSS 构图模板格式的 JSON（不要 markdown 代码块外多余文字）：

{{
  "name_cn": "2~8字中文构图简称（如：左主右三格、双栏斜切页）",
  "desc_cn": "1句简洁描述各格方位比例（如：左上主格+左下宽格，右列3竖格+右下角标）",
  "canvas": "collage 或 multi_panel 或 single",
  "palette": ["#XXXXXX", "#XXXXXX", "#XXXXXX", "#XXXXXX"],
  "summary_caption": "45-75词英文总调：必须用一句 'Framed by ...' 写清整图版式几何结构（如主图位置、圆框/拍立得/胶片等分镜排列与边框），外加整体画风、网点框线与 All characters are adult women in their twenties，禁写原图角色外貌/作品名，禁用 masterpiece/best quality/ultra-detailed",
  "character_bbox_norm": [x1, y1, x2, y2],
  "character_caption": "20-40词英文主格构图描述：写清主格方位、景别、机位与光影（不写死特定角色发色/名字）",
  "panels": [
    {{"bbox_norm": [x1, y1, x2, y2], "caption": "20-35词英文描述小分镜格（严禁把主图人物再重复当成一个分镜），严格按 '<几何框形/边框/倾斜角度/挂件结构>, showing <视角与动作>' 格式输出，例如 'Circular white-bordered inset panel, slight high angle, showing close-up reaction'"}}
  ],
  "texts": [
    {{"bbox_norm": [x1, y1, x2, y2], "caption": "英文描述标题栏/角标/爆炸贴/丝带/尾标的位置与样式", "text": "对应占位短字或原标题"}}
  ],
  "props_caption": "若画面有跨越格线的贴纸/丝带/道具装饰请写1句英文描述，没有则留空字符串"
}}
注意：若你是纯文本模型看不到图，只返回 {{"vision_unavailable": true}}；character_bbox_norm 与各个 panels 的坐标必须准确反映你在图片里看到的真实左右上下分栏，不得互相重叠穿模！"""

    base_dir = _skill_dir()
    with tempfile.TemporaryDirectory() as td:
        ip = Path(td) / "cover_analyze.png"
        await asyncio.to_thread(ip.write_bytes,img_bytes)
        errors = []
        deadline = time.monotonic() + 120.0
        for prov in sorted_providers:
            pid = _provider_id(prov) or "provider"
            remain = deadline - time.monotonic()
            if remain < 8:
                errors.append(f"{pid}: 总时限已用尽，跳过")
                break
            try:
                resp = await asyncio.wait_for(
                    prov.text_chat(
                        prompt=prompt,
                        session_id=uuid.uuid4().hex,
                        image_urls=[str(ip)],
                        system_prompt="你是精准的 UI 与漫画分镜版式几何拆解工程师，严格按真实图片像素区域返回 [0..1000] 归一化 bbox JSON。",
                    ),
                    timeout=min(55.0, remain),
                )
                txt = (getattr(resp, "completion_text", None) or "").strip()
                doc = _extract_json_obj(txt)
                if not doc:
                    errors.append(f"{pid}: 未返回 JSON")
                    continue
                if doc.get("vision_unavailable"):
                    errors.append(f"{pid}: 不支持识图")
                    continue
                boxes = [doc.get("character_bbox_norm")]
                for group in ("panels","texts"):
                    if isinstance(doc.get(group),list):
                        boxes.extend(row.get("bbox_norm") for row in doc[group] if isinstance(row,dict))
                if not any(isinstance(box,list) and len(box)==4 and all(
                    type(n) in (int,float) and math.isfinite(n) for n in box
                ) and box[2]>box[0] and box[3]>box[1] for box in boxes):
                    errors.append(f"{pid}: 未返回布局坐标")
                    continue
                draft = _sanitize_cover_draft(doc, cw, ch, sw, sh)
                _check_layout(draft)
                dp = Path(td) / "draft.json"
                pp = Path(td) / "preview.png"
                await asyncio.to_thread(_atomic,dp, json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
                rc_l, out_l = await asyncio.to_thread(_run_py_script,base_dir, "lint.py", [str(dp), "--mode", "cover"])
                if rc_l not in (0,1) or '结论：' not in out_l:
                    return _json({"ok":False,"error":"自检脚本运行失败"},500)
                rc_p, _ = await asyncio.to_thread(_run_py_script,base_dir, "preview.py", [str(dp), "--out", str(pp)])
                prev_b64 = ("data:image/png;base64," + await asyncio.to_thread(lambda: base64.b64encode(pp.read_bytes()).decode("ascii"))) if (rc_p == 0 and pp.is_file()) else ""
                return _json({
                    "ok": True,
                    "provider": pid,
                    "name_cn": str(doc.get("name_cn") or "看图反推布局").strip(),
                    "desc_cn": str(doc.get("desc_cn") or "").strip(),
                    "draft": draft,
                    "preview_b64": prev_b64,
                    "lint_passed": rc_l == 0,
                    "lint_output": out_l,
                    "overlap_warnings": _cover_overlap_warnings(draft),
                })
            except asyncio.TimeoutError:
                errors.append(f"{pid}: 超时")
            except Exception as e:
                errors.append(f"{pid}: {e}")
        return _json({"ok": False, "error": "视觉解析封面布局失败：" + " | ".join(errors[:3])}, 502)


async def _translate_cover_items(raw_body: bytes | None, context: Any) -> tuple[int, str, bytes]:
    """使用 AstrBot 对话大模型批量或单条翻译封面提示词（英/日 <-> 简体中文，英文遵循 MOSS 清洗规则）。"""
    import asyncio

    def _json(data: Any, status: int = 200) -> tuple[int, str, bytes]:
        return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8")

    try:
        b = _request_data.get() if _request_data.get() is not None else _validated_payload(raw_body)
    except Exception:
        b = {}
    items = (b or {}).get("items") or []
    if not isinstance(items, list) or not items:
        return _json({"ok": False, "error": "缺少待翻译内容"}, 400)

    clean_items = []
    for it in items[:20]:
        if not isinstance(it, dict):
            continue
        iid = str(it.get("id") or "").strip()
        txt = str(it.get("text") or "").strip()
        hint = str(it.get("hint") or "").strip()
        kind = str(it.get("kind") or "panel").strip()
        direction = str(it.get("direction") or "to_zh").strip()
        if iid and (txt or hint):
            clean_items.append({"id": iid, "text": txt, "hint": hint, "kind": kind, "direction": direction})
    if not clean_items:
        return _json({"ok": False, "error": "待翻译文本框为空"}, 400)

    prefer_id = str((b or {}).get("provider_id") or "").strip()
    providers, err = _sorted_text_providers(context, prefer_id)
    if err:
        return _json({"ok": False, "error": err}, 400)

    payload_json = json.dumps(clean_items, ensure_ascii=False, indent=2)
    prompt = f"""请逐条精准翻译下面列表里的 AI 绘画/漫画封面分镜内容，并只返回一个合法 JSON 对象 `{{"results": {{"<id>": "<译文>"}}}}`（不要输出任何额外说明）：

规则：
- 若某条 `direction` 为 `"to_zh"`：
  - 若 `kind == "text"` 且带 `hint`（位置描述），请输出简明中文：`[位置] <hint的中文意思> ｜ [字面] <text的中文意思>`；若无 `hint` 只译 `text`。
  - 其他 `kind`（场景/人物/道具/分镜）：准确直译为流畅自然、便于用户核对构图与人物动作/服装的简体中文。
- 若 `direction` 为 `"to_en"`：
  - 译为纯英文 MOSS 绘画描述句，用英文半角标点，**严禁**出现 `masterpiece`、`best quality`、`ultra-detailed`、`overhead`（请改写为 `high-angle view`）或中文标点。
- 若 `direction` 为 `"to_ja"`：
  - 译为地道自然、短促有力的日文同人/杂志封面标题、角标、气泡台词或拟声词。

待翻译条目：
{payload_json}"""

    errors = []
    for prov in providers[:3]:
        pid = _provider_id(prov) or "provider"
        try:
            resp = await asyncio.wait_for(
                prov.text_chat(
                    prompt=prompt,
                    session_id=uuid.uuid4().hex,
                    system_prompt="你是精准的双语漫画分镜与 AI 绘画提示词翻译助手。严格按输入条目 id 返回 JSON 对象。",
                ),
                timeout=50.0,
            )
            txt = (getattr(resp, "completion_text", None) or "").strip()
            doc = _extract_json_obj(txt)
            res_map = (doc or {}).get("results") if isinstance(doc, dict) else None
            if not isinstance(res_map, dict) and isinstance(doc, dict):
                # 兼容模型直接返回 {"id": "..."} 而不套 results 键
                res_map = {k: v for k, v in doc.items() if isinstance(v, str)}
            if not res_map:
                errors.append(f"{pid}: 未返回有效的 results JSON")
                continue
            out_map: dict[str, str] = {}
            for it in clean_items:
                val = str(res_map.get(it["id"]) or "").strip()
                if not val:
                    continue
                if it["direction"] == "to_en":
                    val = _clean_cover_en(val)
                elif it["direction"] == "to_ja":
                    val = _clean_cover_text(val)
                out_map[it["id"]] = val
            if not out_map:
                errors.append(f"{pid}: 译文为空")
                continue
            return _json({"ok": True, "results": out_map, "provider": pid})
        except asyncio.TimeoutError:
            errors.append(f"{pid}: 超时")
        except Exception as e:
            errors.append(f"{pid}: {e}")
    return _json({"ok": False, "error": "翻译调用失败：" + " | ".join(errors[:3])}, 502)


async def _ai_edit_cover_fields(raw_body: bytes | None, context: Any) -> tuple[int, str, bytes]:
    """基于封面分镜现有内容与用户修改建议，智能改写整页未锁定栏位或单个指定栏位。"""
    import asyncio

    def _json(data: Any, status: int = 200) -> tuple[int, str, bytes]:
        return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8")

    try:
        b = _request_data.get() if _request_data.get() is not None else _validated_payload(raw_body)
    except Exception:
        b = {}
    instruction = str((b or {}).get("instruction") or "").strip()
    if not instruction:
        return _json({"ok": False, "error": "请先输入你想让 AI 修改的建议"}, 400)
    if len(instruction) > 2000:
        instruction = instruction[:2000]

    raw_fields = (b or {}).get("fields") or {}
    if not isinstance(raw_fields, dict) or not raw_fields:
        return _json({"ok": False, "error": "当前页面没有可修改的栏位"}, 400)

    clean_fields: dict[str, str] = {}
    for k, v in list(raw_fields.items())[:32]:
        ks = str(k or "").strip()
        if ks and re.fullmatch(r"(?:summary|hero|props|panel:\d+|text:\d+)", ks):
            clean_fields[ks] = str(v or "").strip()[:3000]
    if not clean_fields:
        return _json({"ok": False, "error": "未找到有效的封面分镜栏位"}, 400)

    raw_hints = (b or {}).get("hints") or {}
    clean_hints: dict[str, str] = {}
    if isinstance(raw_hints, dict):
        for k, v in raw_hints.items():
            ks = str(k or "").strip()
            if ks in clean_fields and str(v or "").strip():
                clean_hints[ks] = str(v).strip()[:300]

    target = str((b or {}).get("target") or "all").strip()
    locked_set = {str(x).strip() for x in ((b or {}).get("locked") or []) if str(x).strip()}

    if target and target != "all":
        if target not in clean_fields:
            return _json({"ok": False, "error": f"目标栏位不存在：{target}"}, 400)
        editable_keys = [target]
    else:
        editable_keys = [k for k in clean_fields.keys() if k not in locked_set]
        if not editable_keys:
            return _json({"ok": False, "error": "所有栏位都已锁定 🔒，请先解锁需要修改的栏位"}, 400)

    prefer_id = str((b or {}).get("provider_id") or "").strip()
    eff_pref = _effective_prefer_id(prefer_id)
    providers, err = _sorted_text_providers(context, eff_pref)
    if err:
        return _json({"ok": False, "error": err}, 400)

    scope_desc = (
        f"本次【仅修改单个栏位】`{target}`；其余栏位仅作画风/人物/构图上下文参考，严禁写入 `updates`。"
        if target and target != "all"
        else f"本次为【整页按建议修改】，允许修改的栏位为：{json.dumps(editable_keys, ensure_ascii=False)}。"
        + (f"已锁定不可修改的栏位：{json.dumps(sorted(locked_set), ensure_ascii=False)}（严禁出现在 updates 中）。" if locked_set else "")
    )

    context_obj = {
        "fields": clean_fields,
        **({"text_slot_hints": clean_hints} if clean_hints else {}),
    }
    prompt = f"""你是 MOSS 漫画/杂志封面分镜提示词精修助手。请根据用户的修改建议，在【当前已有内容的基础之上】做精准修改，并只返回一个合法 JSON 对象：
`{{"updates": {{"<栏位key>": "<改写后的完整内容>"}}, "note": "<一句话简体中文说明改了什么>"}}`

{scope_desc}

严格规则：
1. **增量修改、保留其余**：只改动用户建议涉及的部分，用户没提到的构图框架、人物特征、画风、光线、分镜结构、文字必须尽量保留；不要整段推翻重写。若某目标栏位当前为空，则结合建议与上下文新写内容。
2. **仅返回需要改动的栏位**：整页修改时，不需要改动的栏位不要放进 `updates`；单栏修改时，只返回 `{target}` 这一个 key。
3. **英文描述栏位**（`summary` / `hero` / `props` / `panel:*`）：
   - 必须输出自然流畅的纯英文 MOSS 绘画描述句，使用英文半角标点；
   - **严禁**出现 `masterpiece`、`best quality`、`ultra-detailed`、`overhead`（请改用 `high-angle view`）或中文标点；
   - `summary` 若原有版式/边框/人物成年定调句（如 `Framed by ...`、`all characters are adult ...`），除非用户明确要求改版式，否则保留结构只改内容。
4. **文字/贴纸栏位**（`text:*`）：
   - 结合 `text_slot_hints` 位置说明，输出短促自然的标题/角标/气泡台词（默认沿用原语言或按用户建议切换中/日/英）。

用户修改建议：
{instruction}

当前封面分镜各栏位内容：
{json.dumps(context_obj, ensure_ascii=False, indent=2)}"""

    errors = []
    for prov in providers[:3]:
        pid = _provider_id(prov) or "provider"
        try:
            resp = await asyncio.wait_for(
                prov.text_chat(
                    prompt=prompt,
                    session_id=uuid.uuid4().hex,
                    system_prompt="你是精准的 MOSS 漫画封面分镜精修助手。始终在原有文本基础上按用户建议修改，严格只返回 JSON 对象。",
                ),
                timeout=60.0,
            )
            txt = (getattr(resp, "completion_text", None) or "").strip()
            doc = _extract_json_obj(txt)
            if not isinstance(doc, dict):
                errors.append(f"{pid}: 未返回合法 JSON")
                continue
            raw_updates = doc.get("updates")
            if not isinstance(raw_updates, dict):
                raw_updates = {k: v for k, v in doc.items() if k in editable_keys and isinstance(v, str)}
            out_map: dict[str, str] = {}
            for k in editable_keys:
                if not isinstance(raw_updates.get(k), str):
                    continue
                val = raw_updates[k].strip()
                if not val:
                    continue
                if k.startswith("text:"):
                    val = _clean_cover_text(val)
                else:
                    val = _clean_cover_en(val)
                if val:
                    out_map[k] = val
            if not out_map:
                errors.append(f"{pid}: 未返回有效的修改结果")
                continue
            note = str(doc.get("note") or "").strip()[:160]
            return _json({"ok": True, "updates": out_map, "note": note, "provider": pid})
        except asyncio.TimeoutError:
            errors.append(f"{pid}: 超时")
        except Exception as e:
            errors.append(f"{pid}: {e}")
    return _json({"ok": False, "error": "AI 修改失败：" + " | ".join(errors[:3])}, 502)


def _score_local_match(q: str, cn_text: str, en_text: str) -> int:
    qn = q.strip().lower()
    if not qn:
        return 0
    cn_l = (cn_text or "").lower()
    en_l = (en_text or "").lower()
    if qn == cn_l or qn == en_l or qn.replace(" ", "_") == en_l:
        return 100
    if qn in cn_l or qn in en_l or qn.replace(" ", "_") in en_l:
        return 75
    tokens = [t for t in re.split(r"[\s,，、/|]+", qn) if len(t) >= 1]
    if not tokens:
        return 0
    hit_c = sum(1 for t in tokens if t in cn_l or t in en_l)
    if hit_c == len(tokens):
        return 60
    if hit_c > 0 and len(tokens) > 1:
        return 25 * hit_c
    return 0


def _search_brain_local_dim(dim: str, query: str, tier: str = "all") -> list[dict[str, Any]]:
    """按维度检索本地词库/矩阵/角色库/姿势库/服装库/提示词库，按相关度去重排序。"""
    lib = _load_local_libs()
    pgcats = lib.get("pgcats") or []
    by_cat = {c.get("id"): c for c in pgcats if c.get("id")}
    results: list[tuple[int, dict[str, Any]]] = []
    seen_en: set[str] = set()

    def push(sc: int, cn: str, en: str, src_tag: str, extra: dict[str, Any] | None = None) -> None:
        en_s = _clean_cover_en(en or "") or str(en or "").strip()
        if sc <= 0 or not en_s:
            return
        k = en_s.lower()[:80]
        if k in seen_en:
            return
        seen_en.add(k)
        row = {"cn": f"[{src_tag}] {cn}", "raw_cn": cn, "en": en_s, "source": "local", "src_tag": src_tag}
        if extra:
            row.update(extra)
        results.append((sc, row))

    if dim == "world":
        for w in BRAINSTORM_MATRIX.get("worlds") or []:
            push(_score_local_match(query, w.get("cn", ""), w.get("en", "")), w.get("cn", ""), w.get("en", ""), "内置舞台")
        for cid, label in (("environment", "本地场景"), ("nsfw_scene", "成人场景"), ("weather", "天气氛围")):
            for t in (by_cat.get(cid) or {}).get("tags") or []:
                t_en = str(t.get("t") or "").strip()
                t_zh = str(t.get("zh") or t_en).strip()
                sc = _score_local_match(query, t_zh, t_en)
                if sc > 0 and not _UNDERAGE_BLOCK_RE.search(t_en + " " + t_zh):
                    en_val = t_en if cid == "weather" else f"set in {t_en}"
                    push(sc, t_zh, en_val, label)

    elif dim == "light":
        for lt in BRAINSTORM_MATRIX.get("lightings") or []:
            push(_score_local_match(query, lt.get("cn", ""), lt.get("en", "")), lt.get("cn", ""), lt.get("en", ""), "内置光影")
        for cid, label in (("lighting", "本地光影"), ("atmosphere", "本地氛围"), ("weather", "天色光感")):
            for t in (by_cat.get(cid) or {}).get("tags") or []:
                t_en = str(t.get("t") or "").strip()
                t_zh = str(t.get("zh") or t_en).strip()
                push(_score_local_match(query, t_zh, t_en), t_zh, t_en, label)

    elif dim == "identity":
        for c in _list_characters(_skill_dir()):
            sc = _score_local_match(query, c.get("name", ""), f"{c.get('slug','')} {c.get('identity','')}")
            if sc > 0:
                en_val = ", ".join(x for x in (c.get("identity"), c.get("outfit_default")) if x)
                push(sc + 15, c.get("name", ""), en_val, "私人角色卡", {"kind": "private", "slug": c.get("slug", "")})
        for dc in _search_local_danbooru_chars(query, limit=6, tier=tier, strip_outfit=False):
            push(90, dc.get("cn") or dc.get("name_cn") or dc.get("name", ""), dc.get("en", ""), "本地角色库", {"gender": dc.get("gender", "female")})
        for ide in BRAINSTORM_MATRIX.get("identities") or []:
            push(_score_local_match(query, ide.get("cn", ""), ide.get("en", "")), ide.get("cn", ""), ide.get("en", ""), "内置设定")
        for cos in (lib.get("costumes_sfw") or []) + (lib.get("costumes_adult") or []):
            nm = str(cos.get("name") or "").strip()
            cat = str(cos.get("cat") or "").strip()
            en_c = ", ".join(str(x).strip() for x in (cos.get("tags") or []) if str(x).strip()) or str(cos.get("prompt") or "")
            sc = _score_local_match(query, f"{cat} {nm}", en_c)
            if sc > 0:
                push(sc - 5, f"{cat}·{nm}" if cat else nm, en_c, "本地衣装")

    elif dim == "action":
        for act in BRAINSTORM_MATRIX.get("actions") or []:
            push(_score_local_match(query, act.get("cn", ""), act.get("en", "")), act.get("cn", ""), act.get("en", ""), "内置瞬间")
        for ps in lib.get("poses") or []:
            nm = str(ps.get("name") or "").strip()
            cat = str(ps.get("cat") or "").strip()
            views = ps.get("views") or []
            p_en = ""
            if views and isinstance(views[0], dict):
                p_en = str(views[0].get("prompt") or views[0].get("tags") or "").strip()
            if not p_en:
                p_en = str(ps.get("prompt") or ps.get("tags") or "").strip()
            sc = _score_local_match(query, f"{cat} {nm}", p_en)
            if sc > 0 and p_en:
                push(sc, f"{cat}·{nm}" if cat else nm, p_en, "本地姿势")
        skip_cats = {"environment", "weather", "lighting"}
        for c in pgcats:
            if c.get("id") in skip_cats:
                continue
            cname = str(c.get("name") or c.get("id") or "").strip()
            for t in c.get("tags") or []:
                t_en = str(t.get("t") or "").strip()
                t_zh = str(t.get("zh") or t_en).strip()
                sc = _score_local_match(query, t_zh, t_en)
                if sc > 0 and not _UNDERAGE_BLOCK_RE.search(t_en + " " + t_zh):
                    push(sc, t_zh, t_en, cname or "语义词包")

    if len(results) < 5:
        for pr in lib.get("prompt_items") or []:
            nm = str(pr.get("name") or "").strip()
            zh = str(pr.get("zh") or "").strip()
            cat = str(pr.get("cat") or "").strip()
            val = str(pr.get("prompt") or pr.get("val") or "").strip()
            sc = _score_local_match(query, f"{cat} {nm} {zh}", val)
            if sc >= 55 and val and not _UNDERAGE_BLOCK_RE.search(val + " " + zh):
                push(sc - 10, nm or zh[:24], val, cat or "提示词库")
            if len(results) >= 12:
                break

    results.sort(key=lambda x: x[0], reverse=True)
    return [r for _, r in results[:8]]


async def _resolve_brain_dim(raw_body: bytes | None, context: Any) -> tuple[int, str, bytes]:
    """脑洞四维度（舞台/身份/动态/光影）先检本地库，未命中或强制AI时由大模型生成规范中英条目。"""
    import asyncio

    def _json(data: Any, status: int = 200) -> tuple[int, str, bytes]:
        return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8")

    try:
        b = _request_data.get() if _request_data.get() is not None else _validated_payload(raw_body)
    except Exception:
        b = {}
    dim = str((b or {}).get("dim") or "").strip().lower()
    query = str((b or {}).get("query") or "").strip()
    tier = str((b or {}).get("tier") or "all").strip().lower()
    force_ai = bool((b or {}).get("force_ai"))
    if dim not in ("world", "identity", "action", "light"):
        return _json({"ok": False, "error": f"不支持的维度：{dim}"}, 400)
    if not query:
        return _json({"ok": False, "error": "请先输入想搜索或生成的关键词"}, 400)

    hits: list[dict[str, Any]] = []
    if not force_ai:
        hits = await asyncio.to_thread(_search_brain_local_dim, dim, query, tier)
        if hits:
            return _json({"ok": True, "source": "local", "dim": dim, "hits": hits, "picked": hits[0]})

    prefer_id = str((b or {}).get("provider_id") or "").strip()
    providers, err = _sorted_text_providers(context, prefer_id)
    if err:
        return _json({"ok": False, "error": f"本地未命中「{query}」，且{err}"}, 400)

    dim_guide = {
        "world": "世界观与场景舞台（写出地点/环境/天气/陈设细节英文短语，如 set in rain-slicked neon cyber alley with hanging lanterns）",
        "identity": "角色身份/种族/反差外貌与服饰设定（写清外貌、服饰或反差萌细节英文，如 silver-haired shrine maiden wearing loose dark haori and red ribbon；同时判定 gender 为 female/male/neutral）",
        "action": "动态动作与互动瞬间（写清人物姿态、眼神、手部交互与画面张力，如 leaning over railing glancing back with windblown hair）",
        "light": "光影质感与色温氛围（写清光源方向、冷暖对比与空气质感，如 warm sunset rim lighting against cool teal ambient shadows, soft volumetric haze）",
    }[dim]

    prompt = f"""请把用户输入的中文/日文/英文构想转化为用于 MOSS-Image 二次元绘图的规范词条。
目标维度：{dim_guide}
当前尺度偏好：{tier}
用户输入：{query}

要求：
1. 只返回一个合法 JSON 对象：`{{"cn": "<6~20字简洁中文概括>", "en": "<20~45词地道英文画面词条>", "gender": "<female|male|neutral>"}}`
2. 英文必须符合 MOSS 规范：使用半角英文逗号分隔短语，严禁出现 `masterpiece`、`best quality`、`ultra-detailed`、`overhead`（需俯视请用 `high-angle view`），涉及成年/成人题材默认成年男女设定。"""

    errors = []
    for prov in providers[:3]:
        pid = _provider_id(prov) or "provider"
        try:
            resp = await asyncio.wait_for(
                prov.text_chat(
                    prompt=prompt,
                    session_id=uuid.uuid4().hex,
                    system_prompt="你是精准的二次元绘图词条构造助手，只返回合法 JSON。",
                ),
                timeout=30.0,
            )
            txt = (getattr(resp, "completion_text", None) or "").strip()
            doc = _extract_json_obj(txt)
            if not isinstance(doc, dict) or not doc.get("en"):
                errors.append(f"{pid}: 未返回有效 en JSON")
                continue
            cn_val = str(doc.get("cn") or query).strip()
            en_val = _clean_cover_en(str(doc.get("en") or ""))
            if not en_val:
                errors.append(f"{pid}: 清洗后 en 为空")
                continue
            gender_val = str(doc.get("gender") or "female").strip().lower()
            if gender_val not in ("female", "male", "neutral"):
                gender_val = "female"
            picked = {"cn": f"[AI生成] {cn_val}", "raw_cn": cn_val, "en": en_val, "source": "ai", "src_tag": "AI判断写入", "gender": gender_val}
            return _json({"ok": True, "source": "ai", "dim": dim, "hits": [], "picked": picked, "provider": pid})
        except asyncio.TimeoutError:
            errors.append(f"{pid}: 超时")
        except Exception as e:
            errors.append(f"{pid}: {e}")
    return _json({"ok": False, "error": "本地未命中且 AI 生成失败：" + " | ".join(errors[:3])}, 502)


async def _generate_cover_texts_ai(raw_body: bytes | None, context: Any) -> tuple[int, str, bytes]:
    """根据当前封面题材、主图人物、尺度与文字格定位，调用大模型即时创作不重样的日/英文封面文案。"""
    import asyncio

    def _json(data: Any, status: int = 200) -> tuple[int, str, bytes]:
        return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8")

    try:
        b = _request_data.get() if _request_data.get() is not None else _validated_payload(raw_body)
    except Exception:
        b = {}
    slots = (b or {}).get("slots") or []
    if not isinstance(slots, list) or not slots:
        return _json({"ok": False, "error": "缺少待生成文字框列表"}, 400)

    clean_slots = []
    for s in slots[:16]:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or "").strip()
        role = str(s.get("role") or "title").strip().lower()
        hint = str(s.get("hint") or "").strip()
        cur = str(s.get("current") or "").strip()
        if sid:
            clean_slots.append({"id": sid, "role": role, "hint": hint[:120], "current": cur[:80]})
    if not clean_slots:
        return _json({"ok": False, "error": "有效文字框为空"}, 400)

    prefer_id = str((b or {}).get("provider_id") or "").strip()
    providers, err = _sorted_text_providers(context, prefer_id)
    if err:
        return _json({"ok": False, "error": err}, 400)

    theme = str((b or {}).get("theme") or "").strip()[:160]
    summary = str((b or {}).get("summary") or "").strip()[:260]
    hero = str((b or {}).get("hero") or "").strip()[:260]
    tier = str((b or {}).get("tier") or "all").strip().lower()
    avoid_list = [str(x).strip() for x in ((b or {}).get("avoid") or []) if str(x).strip()][:35]
    seed_salt = uuid.uuid4().hex[:6]

    role_rules = (
        "- `title`: 日文同人/杂志主标题（6~14字，有视觉张力和记忆点，贴合当前题材与人物气质）\n"
        "- `subtitle`: 英文全大写副标题（2~5个词，如 MIDNIGHT VELVET KISS，不能带引号）\n"
        "- `badge`: 印章/贴纸/丝带短角标（2~6字日文，如 特装秘蔵、禁断収録、極上限定、今夜解禁）\n"
        "- `bubble`: 角色口吻的日文短台词气泡（6~18字，有情绪/语气助词，自然不生硬）\n"
        "- `note`: 手写边角批注/副感言短句（8~20字日文，有氛围感或故事余韵）\n"
        "- `sfx`: 漫画日文拟声词（2~5个片假/平假名，如 ドキッ、じゅるっ、くしゅっ、ぽわっ）"
    )
    tier_hint = {
        "nsfw": "整体偏向成人诱惑、亲密心跳、秘藏色气但不低俗生硬的同人封绘语感",
        "ecchi": "整体偏向微露撩人、暧昧脸红、轻俏恶作剧的杂志特辑语感",
        "sfw": "整体偏向清澈明亮、心动日常、时尚画集/轻小说封面语感",
    }.get(tier, "根据当前画面和题材自由匹配鲜明且富有个性的封面语感")

    slots_json = json.dumps(clean_slots, ensure_ascii=False, indent=2)
    avoid_json = json.dumps(avoid_list, ensure_ascii=False)
    prompt = f"""你是资深的日本同人志与商业插画杂志美术编辑（本次创意种子 {seed_salt}）。
请严格结合下面的【当前题材】【主图人物】【画面总调】与每个文字框的 `role` 定位，为每个框创作**全新、贴题、彼此不重复**的短文字，并只返回一个合法 JSON 对象 `{{"results": {{"<id>": "<新文案>"}}}}`：

创作上下文：
- 题材：{theme or '自由同人主题'}
- 尺度风格：{tier_hint}
- 整图定调：{summary or '（无）'}
- 主图人物：{hero or '（无）'}

各 `role` 长度与语体规范：
{role_rules}

严禁重复以下已有/最近出现过的文案（也绝对不要照抄每个槽位的 `current` 原文）：
{avoid_json}

待创作文字框：
{slots_json}"""

    errors = []
    for prov in providers[:3]:
        pid = _provider_id(prov) or "provider"
        try:
            resp = await asyncio.wait_for(
                prov.text_chat(
                    prompt=prompt,
                    session_id=uuid.uuid4().hex,
                    system_prompt="你是精准的日系同人封面与杂志排版文案创作者，严格按输入 id 返回 JSON 对象 {\"results\": {...}}。",
                ),
                timeout=30.0,
            )
            txt = (getattr(resp, "completion_text", None) or "").strip()
            doc = _extract_json_obj(txt)
            res_map = (doc or {}).get("results") if isinstance(doc, dict) else None
            if not isinstance(res_map, dict) and isinstance(doc, dict):
                res_map = {k: v for k, v in doc.items() if isinstance(v, str)}
            if not isinstance(res_map, dict):
                errors.append(f"{pid}: 未返回有效 results JSON")
                continue
            out_map: dict[str, str] = {}
            for s in clean_slots:
                val = _clean_cover_text(str(res_map.get(s["id"]) or "").strip())
                if val and val != s["current"]:
                    if s["role"] == "subtitle":
                        val = val.upper()
                    out_map[s["id"]] = val
            if not out_map:
                errors.append(f"{pid}: 返回新文案为空或与原句相同")
                continue
            return _json({"ok": True, "results": out_map, "provider": pid})
        except asyncio.TimeoutError:
            errors.append(f"{pid}: 超时")
        except Exception as e:
            errors.append(f"{pid}: {e}")
    return _json({"ok": False, "error": "AI 创作封面文字失败：" + " | ".join(errors[:3])}, 502)


async def _refine_gen_prompt(raw_body: bytes | None, context: Any) -> tuple[int, str, bytes]:
    """根据用户中文/英文修改意见（可选附带最新成图让视觉模型对照），智能改写本页出图正/负向提示词（兼容普通英文词与 MOSS Layout JSON）。"""
    import asyncio
    import io
    from PIL import Image, ImageOps

    def _json(data: Any, status: int = 200) -> tuple[int, str, bytes]:
        return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8")

    try:
        b = _request_data.get() if _request_data.get() is not None else _validated_payload(raw_body)
    except Exception:
        b = {}
    instruction = str((b or {}).get("instruction") or "").strip()
    cur_pos = str((b or {}).get("pos") or "").strip()
    cur_neg = str((b or {}).get("neg") or "").strip()
    img_b64 = str((b or {}).get("image_b64") or "").strip()
    if not instruction:
        return _json({"ok": False, "error": "请先输入想让 AI 修改的要求"}, 400)

    is_layout_json = False
    if cur_pos.startswith("{") and '"summary"' in cur_pos:
        try:
            parsed_pos = json.loads(cur_pos)
            is_layout_json = isinstance(parsed_pos, dict) and isinstance(parsed_pos.get("items"), list)
        except Exception:
            is_layout_json = False

    img_bytes: bytes | None = None
    if img_b64:
        raw_part = img_b64.split(",", 1)[1] if "," in img_b64 else img_b64
        try:
            def prepare_image():
                raw_img = _decode_image(raw_part)
                with Image.open(io.BytesIO(raw_img)) as im0:
                    im = ImageOps.exif_transpose(im0).convert("RGB")
                iw, ih = im.size
                scale = min(1.0, 1536.0 / max(iw, ih))
                if scale < 1.0:
                    im = im.resize((max(1, int(iw * scale)), max(1, int(ih * scale))), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format="PNG", optimize=True)
                img_bytes = buf.getvalue()
                return img_bytes
            img_bytes = await asyncio.to_thread(prepare_image)

        except Exception as exc:
            return _json({"ok":False,"error":f"参考图解码失败：{exc}"},400)

    prefer_id = str((b or {}).get("provider_id") or "").strip()
    eff_pref = _effective_prefer_id(prefer_id)
    providers: list[Any] = []
    v_list: list[Any] = []
    if eff_pref:
        t_provs, t_err = _sorted_text_providers(context, eff_pref)
        if t_err:
            return _json({"ok": False, "error": t_err}, 400)
        providers = t_provs
        if img_bytes is not None:
            v_list = [pv for pv in providers if _provider_is_vision(pv)]
    else:
        if img_bytes is not None:
            v_list, _ = _sorted_vision_providers(context, "")
            providers.extend(v_list)
        t_provs, t_err = _sorted_text_providers(context, "")
        for pv in t_provs:
            if pv not in providers:
                providers.append(pv)
        if not providers:
            return _json({"ok": False, "error": t_err or "AstrBot 未配置可用大模型提供商"}, 400)

    format_rule = (
        "当前正面提示词是 **MOSS Layout JSON** 结构：\n"
        "- 返回的 `pos` 必须是合法的 JSON 对象（或严格 JSON 字符串），完整保留 `width`、`height`、`bbox_coord_space`、`bbox_format`、`summary`、`items` 字段与各 `[x1, y1, x2, y2]` 坐标（除非用户明确要求移动/增删画格，否则保持坐标不变）。\n"
        "- 只修改用户要求调整的 `summary.caption`、`items[i].caption`、`items[i].text` 等，未要求修改的部分原样保留。"
        if is_layout_json
        else
        "当前正面提示词为普通英文描述或标签串（也可能为空，此时请从零编写完整画面提示词）：\n"
        "- 精准执行用户的增删改需求，**严禁**擅自改动用户没提到的角色特征、画风、构图与机位。\n"
        "- 输出纯英文描述，使用英文半角标点。"
    )
    img_hint = "（附带了当前刚生成的图片，请先对照画面找出问题与需要调整的位置，再按用户意见定向修改。）\n" if img_bytes else ""
    prompt = f"""你是专业的 MOSS-Image AI 绘画提示词精修助手。{img_hint}
请根据用户修改意见更新提示词，并只返回一个合法 JSON 对象（不要输出 markdown 解释之外的文字）：
{{"pos": <修改后的完整正面提示词(字符串或Layout JSON对象)>, "neg": <修改后的负向提示词字符串，若无需改动可原样返回>, "summary_cn": "<15~40字简体中文简述改了哪里>"}}

规范要求：
1. {format_rule}
2. 英文文本严格遵循 MOSS 规范：严禁出现 `masterpiece`、`best quality`、`ultra-detailed`、`worst quality`、`overhead`（若需俯视请写 `high-angle view` 或 `high-angle three-quarter`）。
3. 若用户提到“手崩了/多余肢体/去掉某个不想要的元素/不要文字”，除调整 `pos` 外也可在 `neg` 中补充对应阻断词；如果用户没提负向修改，`neg` 保持原样即可。

用户修改意见：
{instruction}

当前正面提示词：
{cur_pos or "（当前为空，请直接按用户意见生成完整英文提示词）"}

当前负向提示词：
{cur_neg or "（空）"}"""

    errors = []
    with tempfile.TemporaryDirectory() as td:
        ip = Path(td) / "refine_ref.png"
        if img_bytes is not None:
            await asyncio.to_thread(ip.write_bytes,img_bytes)
        for prov in providers[:4]:
            pid = _provider_id(prov) or "provider"
            use_img = (img_bytes is not None) and (prov in v_list)
            try:
                kwargs: dict[str, Any] = {
                    "prompt": prompt,
                    "session_id": uuid.uuid4().hex,
                    "system_prompt": "你是精准的 AI 绘画提示词精修专家，严格返回包含 pos、neg、summary_cn 的合法 JSON 对象。",
                }
                if use_img:
                    kwargs["image_urls"] = [str(ip)]
                resp = await asyncio.wait_for(prov.text_chat(**kwargs), timeout=48.0)
                txt = (getattr(resp, "completion_text", None) or "").strip()
                doc = _extract_json_obj(txt)
                if not isinstance(doc, dict) or doc.get("pos") is None:
                    errors.append(f"{pid}: 未返回有效 pos JSON")
                    continue
                raw_pos = doc.get("pos")
                if is_layout_json:
                    if isinstance(raw_pos, str):
                        try:
                            raw_pos = json.loads(raw_pos)
                        except Exception:
                            raw_pos = _extract_json_obj(raw_pos)
                    if not isinstance(raw_pos, dict) or not isinstance(raw_pos.get("items"), list):
                        errors.append(f"{pid}: 未维持 Layout JSON 结构")
                        continue
                    required = ("width","height","bbox_format","bbox_coord_space","summary")
                    if any(k in parsed_pos and k not in raw_pos for k in required) or not raw_pos["items"] or any(
                        not isinstance(item,dict) or not isinstance(item.get("bbox"),list)
                        or len(item["bbox"])!=4 or any(type(n) not in (int,float) or not math.isfinite(n) for n in item["bbox"])
                        for item in raw_pos["items"]
                    ):
                        errors.append(f"{pid}: 布局缺少必要字段或坐标")
                        continue
                    new_pos = json.dumps(raw_pos, ensure_ascii=False)
                else:
                    new_pos = _clean_cover_en(str(raw_pos)) if isinstance(raw_pos, str) else json.dumps(raw_pos, ensure_ascii=False)
                if not new_pos.strip():
                    errors.append(f"{pid}: 返回 pos 为空")
                    continue
                new_neg = str(doc.get("neg") if doc.get("neg") is not None else cur_neg).strip()
                sum_cn = str(doc.get("summary_cn") or "已按指令微调提示词").strip()
                return _json({"ok": True, "pos": new_pos, "neg": new_neg, "summary_cn": sum_cn, "provider": pid, "used_image": bool(use_img)})
            except asyncio.TimeoutError:
                errors.append(f"{pid}: 超时")
            except Exception as e:
                errors.append(f"{pid}: {e}")
    return _json({"ok": False, "error": "AI 改词失败：" + " | ".join(errors[:3])}, 502)


_request_data = contextvars.ContextVar("craft_payload", default=None)


def _validated_payload(raw):
    def reject_constant(_):
        raise ValueError("不支持非有限数字")
    obj = json.loads(raw or b"{}",parse_constant=reject_constant)
    if not isinstance(obj,dict):
        raise ValueError("请求体必须是 JSON 对象")
    return obj


async def handle_proxy_request(method, target, raw_body, context=None):
    import asyncio
    def fail(reason, code=400):
        return code, "application/json; charset=utf-8", json.dumps({"ok":False,"error":reason},ensure_ascii=False).encode()

    if len(raw_body or b"") > 48*1024**2:
        return fail("请求过大",413)
    parsed = urllib.parse.urlsplit(target)
    if parsed.scheme or parsed.netloc or not re.fullmatch(r"/api/prompt-craft/[a-z-]+(?:/delete)?", parsed.path):
        return fail("无效接口",404)
    warnings = []
    token = _mirror_errors.set(warnings)
    request_token = _request_data.set(None)
    try:
        if method == "POST":
            _request_data.set(await asyncio.to_thread(_validated_payload, raw_body))
        code, ct, raw = await _dispatch(method,target,raw_body,context)
        if len(raw)>64*1024**2:
            return fail("响应过大",413)
        if warnings:
            result = json.loads(raw)
            result["warning"] = "主目录已更新，镜像未同步：" + "、".join(warnings)
            raw = json.dumps(result,ensure_ascii=False).encode()
        return code, ct, raw
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        return fail(str(exc)[:240])
    except OSError:
        _log.exception("构图工坊文件或网络操作失败")
        return fail("读写失败，请刷新核对保存状态后再试",500)
    finally:
        _mirror_errors.reset(token)
        _request_data.reset(request_token)



async def _dispatch(method: str, target: str, raw_body: bytes | None, context: Any = None) -> tuple[int, str, bytes]:
    import asyncio
    parsed = urllib.parse.urlsplit(target)
    if method == "GET" and parsed.path == "/api/prompt-craft/ai-providers":
        return 200, "application/json; charset=utf-8", json.dumps(_list_ai_providers(context), ensure_ascii=False).encode("utf-8")
    if method == "GET" and parsed.path == "/api/prompt-craft/artist-search":
        return await _handle_artist_search(parsed.query, context)
    if method == "GET" and parsed.path == "/api/prompt-craft/char-search":
        return await _handle_char_search(parsed.query, context)
    if method == "POST" and parsed.path == "/api/prompt-craft/genre-analyze":
        return await _analyze_genre_vision(raw_body, context)
    if method == "POST" and parsed.path == "/api/prompt-craft/genre-diff-fix":
        return await _diff_fix_genre_vision(raw_body, context)
    if method == "POST" and parsed.path == "/api/prompt-craft/cover-analyze":
        return await _analyze_cover_layout_vision(raw_body, context)
    if method == "POST" and parsed.path == "/api/prompt-craft/translate":
        return await _translate_cover_items(raw_body, context)
    if method == "POST" and parsed.path == "/api/prompt-craft/cover-ai-edit":
        return await _ai_edit_cover_fields(raw_body, context)
    if method == "POST" and parsed.path == "/api/prompt-craft/cover-texts-ai":
        return await _generate_cover_texts_ai(raw_body, context)
    if method == "POST" and parsed.path == "/api/prompt-craft/refine-prompt":
        return await _refine_gen_prompt(raw_body, context)
    if method == "POST" and parsed.path == "/api/prompt-craft/brain-resolve":
        return await _resolve_brain_dim(raw_body, context)
    def handle():
        with _shared_write() if method == "POST" and parsed.path.endswith(("-save","-delete","-import","/state","-update","/delete","/ui-state","/character","-image","/update")) else contextlib.nullcontext():
            return _handle_sync(method,target,raw_body)
    return await asyncio.to_thread(handle)
