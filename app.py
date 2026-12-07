import json, os, threading, time, urllib.request, urllib.parse
import http.client, socket, ssl, uuid, zipfile, io
from datetime import datetime
try:
    from zoneinfo import ZoneInfo
except ImportError:  # juda eski Python
    ZoneInfo = None
from xml.sax.saxutils import escape as xml_escape
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).parent
QUESTIONS = json.loads((ROOT / "questions.json").read_text(encoding="utf-8"))
# Railway'da doimiy fayllar Volume ichida saqlanadi (masalan /data).
# Volume ulanmagan bo'lsa, fayllar dastur papkasida turadi.
DATA_DIR = Path(os.environ.get("DATA_DIR") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or ROOT)
DATA_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = DATA_DIR / "config.json"
STATE = {}
BOT_THREAD = None
BOT_LOCK = threading.Lock()
BOT_STATUS = {"running": False, "message": "Bot hali ishga tushmagan"}
STOP = threading.Event()
# Telegram callback acknowledgement and old-message cleanup run in background,
# so they do not delay delivery of the next question.
API_BACKGROUND = ThreadPoolExecutor(max_workers=8)
# Har bir foydalanuvchi alohida ishlanadi: bir kishi boshqasini kutib qolmaydi.
WORKERS = ThreadPoolExecutor(max_workers=32)

# --- TEZKOR TELEGRAM ULANISHI ---------------------------------------------
# Har bir so'rov uchun yangi HTTPS ulanish ochish (TLS handshake) juda sekin.
# Shuning uchun har bir oqim (thread) bitta ulanishni qayta-qayta ishlatadi.
API_HOST = "api.telegram.org"
_TLS = threading.local()
_SSL_CTX = ssl.create_default_context()
# Agar kompyuterda proxy sozlangan bo'lsa, eski (urllib) usul ishlatiladi.
_PROXY = urllib.request.getproxies().get("https")
_RETRYABLE = (http.client.RemoteDisconnected, http.client.CannotSendRequest,
              http.client.BadStatusLine, ConnectionResetError, ConnectionAbortedError,
              BrokenPipeError)

class _TgConnection(http.client.HTTPSConnection):
    def connect(self):
        # IPv4 ni afzal ko'ramiz: ishlamaydigan IPv6 uzoq "qotish"larga sabab bo'ladi.
        sock = None
        try:
            addr = socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_STREAM)[0][4]
            sock = socket.create_connection(addr, self.timeout)
        except OSError:
            sock = socket.create_connection((self.host, self.port), self.timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)

def _conn(timeout):
    c = getattr(_TLS, "conn", None)
    if c is None:
        c = _TgConnection(API_HOST, 443, timeout=timeout, context=_SSL_CTX)
        _TLS.conn = c
    c.timeout = timeout
    if c.sock is not None:
        try:
            c.sock.settimeout(timeout)
        except OSError:
            _drop_conn()
            return _conn(timeout)
    return c

def _drop_conn():
    c = getattr(_TLS, "conn", None)
    if c is not None:
        try: c.close()
        except Exception: pass
    _TLS.conn = None

def _multipart(data, files):
    boundary = "----AlAzizBoundary" + uuid.uuid4().hex
    parts = []
    for k, v in (data or {}).items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'.encode() + str(v).encode() + b"\r\n")
    for field, (filename, content, ctype) in files.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
            f'Content-Type: {ctype}\r\n\r\n'.encode() + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"

def api(token, method, data=None, timeout=40, files=None):
    if files:
        payload, ctype = _multipart(data, files)
    else:
        payload, ctype = urllib.parse.urlencode(data or {}).encode(), "application/x-www-form-urlencoded"
    if _PROXY:
        url = f"https://{API_HOST}/bot{token}/{method}"
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": ctype})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            result = json.loads(r.read().decode("utf-8"))
    else:
        path = f"/bot{token}/{method}"
        headers = {"Content-Type": ctype, "Connection": "keep-alive"}
        for attempt in (0, 1):
            c = _conn(timeout)
            try:
                c.request("POST", path, body=payload, headers=headers)
                raw = c.getresponse().read()
                break
            except _RETRYABLE:
                # Eski (yopilgan) ulanish — yangisini ochib bir marta qayta urinamiz.
                _drop_conn()
                if attempt:
                    raise
            except Exception:
                _drop_conn()
                raise
        result = json.loads(raw.decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(result.get("description", "Telegram API xatosi"))
    return result["result"]

def send(token, chat_id, text, keyboard=None):
    data = {"chat_id": chat_id, "text": text}
    if keyboard:
        data["reply_markup"] = json.dumps(keyboard, ensure_ascii=False)
    return api(token, "sendMessage", data, timeout=20)

def api_background(token, method, data):
    """Run non-user-facing Telegram API work without blocking the next reply."""
    try:
        API_BACKGROUND.submit(api, token, method, data, 12)
    except RuntimeError:
        # Executor shutdown should not interrupt the main bot flow.
        pass

# Rasmiy javoblar kaliti (Al_Aziz_50_javoblar.docx asosida).
ANSWER_KEY = {'1': 'D', '2': 'C', '3': 'B', '4': 'D', '5': 'B', '6': 'C', '7': 'A', '8': 'D', '9': 'A', '10': 'D', '11': 'B', '12': 'A', '13': 'D', '14': 'A', '15': 'A', '16': 'A', '17': 'A', '18': 'A', '19': 'A', '20': 'C', '21': 'C', '22': 'B', '23': 'C', '24': 'C', '25': 'B', '26': 'C', '27': 'B', '28': 'B', '29': 'B', '30': 'C', '31': 'C', '32': 'D', '33': 'B', '34': 'A', '35': 'D', '36': 'B', '37': 'C', '38': 'B', '39': 'D', '40': 'A', '41': 'C', '42': 'C', '43': 'A', '44': 'D', '45': 'A', '46': 'B', '47': 'B', '48': 'D', '49': 'D', '50': 'D'}
TOTAL = len(QUESTIONS)
assert len(ANSWER_KEY) == TOTAL, "Javob kaliti va savollar soni mos emas"

def config_read():

    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    return {}

def save_config(token, admin_id):
    cfg = {"token": token.strip(), "admin_id": int(admin_id), "answer_key": ANSWER_KEY}
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg

# --- NATIJALARNI SAQLASH VA EXCEL ------------------------------------------
# DATABASE_URL berilgan bo'lsa (Railway Postgres), natijalar bazaga yoziladi.
# Aks holda avvalgidek results.json fayliga yoziladi.
RESULTS_FILE = DATA_DIR / "results.json"
RESULTS_LOCK = threading.Lock()
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
_TZ_NAME = os.environ.get("TZ_NAME", "Asia/Tashkent")

def now_local():
    """Server qayerda bo'lmasin, sana O'zbekiston vaqtida yoziladi."""
    if ZoneInfo is not None:
        try:
            return datetime.now(ZoneInfo(_TZ_NAME))
        except Exception:
            pass
    return datetime.now()

def _db():
    import psycopg  # faqat Postgres rejimida kerak
    return psycopg.connect(DATABASE_URL, autocommit=True, connect_timeout=10)

def db_init():
    """Jadvalni yaratadi; results.json dagi eski natijalarni bir marta ko'chiradi."""
    with _db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS results (
                id          SERIAL PRIMARY KEY,
                telegram_id BIGINT NOT NULL,
                name        TEXT NOT NULL,
                category    TEXT NOT NULL,
                correct     INTEGER NOT NULL,
                wrong       INTEGER NOT NULL,
                percent     NUMERIC(5,1) NOT NULL,
                answers     TEXT,
                date        TEXT NOT NULL,
                created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
            )""")
        empty = conn.execute("SELECT NOT EXISTS (SELECT 1 FROM results)").fetchone()[0]
        old = _json_read() if empty else []
        for r in old:
            _db_insert(conn, r)
        if old:
            print(f"results.json dan {len(old)} ta eski natija bazaga ko'chirildi.")

def _db_insert(conn, row):
    conn.execute(
        "INSERT INTO results (telegram_id, name, category, correct, wrong, percent, answers, date) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (row.get("telegram_id"), row.get("name", ""), row.get("category", ""), row.get("correct", 0),
         row.get("wrong", 0), row.get("percent", 0), row.get("answers"), row.get("date", "")))

def _json_read():
    if RESULTS_FILE.exists():
        try:
            return json.loads(RESULTS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []

def results_read():
    if DATABASE_URL:
        with _db() as conn:
            cur = conn.execute("SELECT telegram_id, name, category, correct, wrong, percent, answers, date "
                               "FROM results ORDER BY id")
            cols = [c.name for c in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        for r in rows:
            r["percent"] = float(r["percent"])
        return rows
    return _json_read()

def result_save(row):
    if DATABASE_URL:
        with _db() as conn:
            _db_insert(conn, row)
        return
    with RESULTS_LOCK:
        rows = _json_read()
        rows.append(row)
        tmp = RESULTS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, RESULTS_FILE)

def _xml_text(v):
    s = "".join(ch for ch in str(v) if ch in "\t\n\r" or ord(ch) >= 32)
    return xml_escape(s)

def build_xlsx(rows):
    """Faqat Python standart kutubxonasi bilan oddiy .xlsx fayl yaratadi."""
    headers = ["№", "Ism-familiya", "Bo‘lim", "To‘g‘ri javoblar", "Noto‘g‘ri", "Foiz (%)", "Telegram ID", "Sana"]
    widths = [6, 32, 16, 16, 12, 10, 16, 20]
    def col(i):
        return "ABCDEFGH"[i]
    def cell(ref, v, style=0):
        st = f' s="{style}"' if style else ""
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return f'<c r="{ref}"{st}><v>{v}</v></c>'
        return f'<c r="{ref}" t="inlineStr"{st}><is><t xml:space="preserve">{_xml_text(v)}</t></is></c>'
    out = ['<row r="1">' + "".join(cell(f"{col(i)}1", h, 1) for i, h in enumerate(headers)) + "</row>"]
    for n, r in enumerate(rows, start=1):
        vals = [n, r.get("name", ""), r.get("category", ""), r.get("correct", 0), r.get("wrong", 0),
                r.get("percent", 0), str(r.get("telegram_id", "")), r.get("date", "")]
        rn = n + 1
        out.append(f'<row r="{rn}">' + "".join(cell(f"{col(i)}{rn}", v) for i, v in enumerate(vals)) + "</row>")
    last = len(rows) + 1
    cols = "".join(f'<col min="{i+1}" max="{i+1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths))
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
             f'<cols>{cols}</cols><sheetData>{"".join(out)}</sheetData>'
             f'<autoFilter ref="A1:H{last}"/></worksheet>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
              '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
              '<fill><patternFill patternType="solid"><fgColor rgb="FFE8B94E"/></patternFill></fill></fills>'
              '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>'
              '<cellXfs count="2"><xf/><xf fontId="1" fillId="2" applyFont="1" applyFill="1"/></cellXfs></styleSheet>')
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        "xl/workbook.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Natijalar" sheetId="1" r:id="rId1"/></sheets>'
            f'<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">Natijalar!$A$1:$H${last}</definedName></definedNames>'
            '</workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '</Relationships>',
        "xl/worksheets/sheet1.xml": sheet,
        "xl/styles.xml": styles,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            z.writestr(name, content)
    return buf.getvalue()

def send_excel(token, chat_id):
    rows = results_read()
    if not rows:
        send(token, chat_id, "Hozircha birorta ham test natijasi yo‘q.")
        return
    data = build_xlsx(rows)
    fname = f"natijalar_{now_local().strftime('%Y-%m-%d_%H-%M')}.xlsx"
    api(token, "sendDocument",
        {"chat_id": chat_id, "caption": f"📊 Test natijalari: {len(rows)} ta"},
        timeout=60,
        files={"document": (fname, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})

def setup_admin_menu(token, admin_id):
    """Admin uchun bot menyusiga /excel bo'limini qo'shadi (faqat adminga ko'rinadi)."""
    cmds = [{"command": "start", "description": "Testni boshlash"},
            {"command": "excel", "description": "Barcha natijalarni Excel formatda yuklash"}]
    try:
        api(token, "setMyCommands", {
            "commands": json.dumps(cmds, ensure_ascii=False),
            "scope": json.dumps({"type": "chat", "chat_id": admin_id}),
        }, timeout=15)
        api(token, "setChatMenuButton", {
            "chat_id": admin_id, "menu_button": json.dumps({"type": "commands"}),
        }, timeout=15)
    except Exception as e:
        print("Admin menyusini o'rnatib bo'lmadi (admin botga avval /start yozsin):", e)

def user_start(token, chat_id):
    STATE[chat_id] = {"step": "name", "answers": [], "index": 0}
    send(token, chat_id, "Assalomu alaykum! AL-AZIZ ACADEMY nazorat testiga xush kelibsiz.\n\nIsm va familiyangizni kiriting:")

def show_question(token, chat_id):
    s = STATE[chat_id]
    q = QUESTIONS[s["index"]]
    lines = [f"📝 {q['number']}/{TOTAL}-savol", "", q["question"], ""]
    for letter, val in q["options"].items():
        lines.append(f"{letter}) {val}")
    kb = {"inline_keyboard": [[{"text": a, "callback_data": f"ans:{a}"} for a in "ABCD"]]}
    msg = send(token, chat_id, "\n".join(lines), kb)
    s["qmsg"] = msg.get("message_id")

def finish(token, chat_id, cfg):
    s = STATE[chat_id]
    key = ANSWER_KEY
    correct = sum(1 for i, a in enumerate(s["answers"], start=1) if key.get(str(i)) == a)
    wrong = TOTAL - correct
    percent = round(correct / TOTAL * 100, 1)
    category = s["category"]
    name = s["name"]
    user_text = (
        "✅ TEST YAKUNLANDI!\n\n"
        f"👤 {name}\n"
        f"📂 Bo‘lim: {category}\n"
        f"📊 Natija: {correct}/{TOTAL}\n"
        f"❌ Noto‘g‘ri: {wrong}\n"
        f"📈 Foiz: {percent}%\n\n"
        "Testda qatnashganingiz uchun rahmat!"
    )
    try:
        result_save({"telegram_id": chat_id, "name": name, "category": category,
                     "correct": correct, "wrong": wrong, "percent": percent,
                     "answers": "".join(s["answers"]),
                     "date": now_local().strftime("%Y-%m-%d %H:%M")})
    except Exception as e:
        print("Natijani saqlashda xato:", e)
    # Holatni darhol tozalaymiz: keyingi xabar yuborishda xato bo'lsa ham
    # foydalanuvchi "osilib" qolmaydi.
    STATE.pop(chat_id, None)
    try:
        send(token, chat_id, user_text)
    except Exception as e:
        print("O'quvchiga natijani yuborib bo'lmadi:", e)
    admin_text = (
        "📥 YANGI TEST NATIJASI\n\n"
        f"🆔 Telegram ID: {chat_id}\n"
        f"👤 Ism-familiya: {name}\n"
        f"📂 Bo‘lim: {category}\n"
        f"📝 Jami savol: {TOTAL} ta\n"
        f"✅ To‘g‘ri: {correct} ta\n"
        f"❌ Noto‘g‘ri: {wrong} ta\n"
        f"📊 Natija: {correct}/{TOTAL}\n"
        f"📈 Foiz: {percent}%"
    )
    try:
        send(token, cfg["admin_id"], admin_text)
    except Exception as e:
        print("Adminga natijani yuborib bo'lmadi (admin botga /start yozganmi?):", e)

def handle_update(token, cfg, upd):
    if "message" in upd:
        msg = upd["message"]
        chat_id = msg["chat"]["id"]
        txt = (msg.get("text") or "").strip()
        cmd = (txt.split() or [""])[0].split("@")[0].lower()
        if cmd in ("/exelformat", "/excelformat", "/excel", "/natijalar") and chat_id == cfg.get("admin_id"):
            send_excel(token, chat_id)
            return
        if cmd == "/start":
            if chat_id == cfg.get("admin_id"):
                # Admin botni birinchi marta ochganda ham menyu paydo bo'lishi uchun.
                API_BACKGROUND.submit(setup_admin_menu, token, chat_id)
            user_start(token, chat_id)
            return
        if chat_id not in STATE:
            send(token, chat_id, "Testni boshlash uchun /start buyrug‘ini yuboring.")
            return
        s = STATE[chat_id]
        if s["step"] == "name":
            if len(txt.split()) < 2 or len(txt) > 100 or txt.startswith("/"):
                send(token, chat_id, "Iltimos, ism va familiyangizni to‘liq kiriting.")
                return
            s["name"] = txt
            s["step"] = "category"
            categories = ["Menejerlar", "Operatorlar", "Ustozlar", "Rahbarlar", "Boshqa"]
            kb = {"inline_keyboard": [[{"text": c, "callback_data": "cat:" + c}] for c in categories]}
            send(token, chat_id, "Bo‘limingizni tanlang:", kb)
        return
    if "callback_query" in upd:
        cq = upd["callback_query"]
        chat_id = cq["message"]["chat"]["id"]
        data = cq.get("data", "")
        # Acknowledge the button tap in the background; do not make the
        # user wait for this auxiliary Telegram request.
        api_background(token, "answerCallbackQuery", {"callback_query_id": cq["id"]})
        if chat_id not in STATE:
            return
        s = STATE[chat_id]
        if data.startswith("cat:") and s["step"] == "category":
            s["category"] = data[4:]
            s["step"] = "test"
            s["index"] = 0
            send(token, chat_id, "Test boshlandi! Har bir savolda bitta javobni tanlang.")
            show_question(token, chat_id)
        elif data.startswith("ans:") and s["step"] == "test":
            # Tugma ikki marta bosilsa yoki eski savol tugmasi bosilsa — e'tiborsiz qoldiramiz,
            # aks holda keyingi savol javobsiz o'tib ketadi.
            if s.get("qmsg") is not None and cq["message"]["message_id"] != s["qmsg"]:
                return
            chosen = data[4:]
            if chosen not in ("A", "B", "C", "D"):
                return
            old_msg = cq["message"]["message_id"]
            s["qmsg"] = None
            s["answers"].append(chosen)
            s["index"] += 1
            if s["index"] >= TOTAL:
                api_background(token, "deleteMessage", {"chat_id": chat_id, "message_id": old_msg})
                finish(token, chat_id, cfg)
                return
            try:
                show_question(token, chat_id)
            except Exception:
                # Keyingi savol yuborilmadi: javobni bekor qilamiz, eski savol tugmalari
                # ishlashda qoladi va o'quvchi qayta bosishi mumkin.
                s["answers"].pop()
                s["index"] -= 1
                s["qmsg"] = old_msg
                raise
            # Keyingi savol yetib borgach, eski savol xabarini o'chiramiz.
            api_background(token, "deleteMessage", {"chat_id": chat_id, "message_id": old_msg})

# Har bir chat uchun alohida navbat: bitta foydalanuvchining xabarlari tartib bilan,
# turli foydalanuvchilar esa bir vaqtda (parallel) ishlanadi.
_CHAT_QUEUES = {}
_CHAT_LOCK = threading.Lock()

def _chat_of(upd):
    try:
        if "message" in upd:
            return upd["message"]["chat"]["id"]
        if "callback_query" in upd:
            return upd["callback_query"]["message"]["chat"]["id"]
    except (KeyError, TypeError):
        pass
    return None

def _drain(token, cfg, chat_id):
    while True:
        with _CHAT_LOCK:
            q = _CHAT_QUEUES[chat_id]
            if not q:
                del _CHAT_QUEUES[chat_id]
                return
            upd = q.popleft()
        try:
            handle_update(token, cfg, upd)
        except Exception as e:
            print("Update xatosi:", e)

def dispatch(token, cfg, upd):
    chat_id = _chat_of(upd)
    with _CHAT_LOCK:
        q = _CHAT_QUEUES.get(chat_id)
        if q is not None:
            q.append(upd)
            return
        _CHAT_QUEUES[chat_id] = deque([upd])
    WORKERS.submit(_drain, token, cfg, chat_id)

def polling(token, cfg):
    offset = None
    while not STOP.is_set():
        try:
            params = {"timeout": 25}
            if offset is not None:
                params["offset"] = offset
            updates = api(token, "getUpdates", params, timeout=35)
            for upd in updates:
                offset = upd["update_id"] + 1
                dispatch(token, cfg, upd)
        except Exception as e:
            BOT_STATUS["message"] = "Telegram bilan aloqa xatosi: " + str(e)
            time.sleep(1)
    BOT_STATUS["running"] = False

HTML = r"""<!doctype html>
<html lang="uz"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AL-AZIZ ACADEMY | Bot sozlamalari</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#0b1020;color:#f4f6ff;font-family:Arial,sans-serif;min-height:100vh;display:grid;place-items:center;padding:22px}
.card{width:min(650px,100%);background:#151d33;border:1px solid #293653;border-radius:20px;padding:28px;box-shadow:0 20px 70px #0007}
h1{margin:0 0 8px;font-size:25px}.sub{color:#aebbd4;margin:0 0 24px;line-height:1.5}
label{display:block;margin:16px 0 7px;color:#dce5f7;font-weight:700}input,textarea{width:100%;background:#0d1528;border:1px solid #344564;color:white;border-radius:10px;padding:13px;font-size:15px;outline:none}
textarea{min-height:110px;resize:vertical}button{width:100%;margin-top:20px;padding:15px;border:0;border-radius:11px;background:#e8b94e;color:#151515;font-weight:800;font-size:15px;cursor:pointer}
.status{margin-top:18px;padding:14px;border-radius:10px;background:#0d1528;color:#c8d4e9;white-space:pre-wrap}.hint{font-size:13px;color:#9baac4;line-height:1.5;margin-top:8px}
</style></head><body><main class="card">
<h1>AL-AZIZ ACADEMY</h1><p class="sub">Telegram test botini sozlash va ishga tushirish paneli</p>
<form id="f">
<label>Telegram Bot API tokeni</label><input name="token" placeholder="BotFather bergan token" required>
<label>Admin Telegram ID</label><input name="admin_id" placeholder="Masalan: 123456789" required>
<div class="hint">To‘g‘ri javoblar bot ichiga oldindan joylangan. Sizdan faqat token va Admin ID so‘raladi.</div>
<button type="submit">BOTNI ISHGA TUSHIRISH</button>
</form><div class="status" id="status">Holat: tekshirilmoqda...</div>
</main><script>
fetch('/status').then(r=>r.json()).then(j=>{document.getElementById('status').textContent='Holat: '+j.message;}).catch(()=>{});
document.getElementById('f').addEventListener('submit',async e=>{
 e.preventDefault();let s=document.getElementById('status');s.textContent='Tekshirilmoqda...';
 let data=Object.fromEntries(new FormData(e.target).entries());
 try{let r=await fetch('/start',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});let j=await r.json();s.textContent=j.message;}
 catch(err){s.textContent='XATOLIK YUZ BERDI: '+err;}
});
</script></body></html>"""

def start_bot(token, admin_id, persist=True):
    """Tokenni tekshiradi, sozlamani saqlaydi va botni ishga tushiradi."""
    global BOT_THREAD
    with BOT_LOCK:
        if BOT_STATUS["running"]:
            return BOT_STATUS["message"]
        # Avval token ishlashini tekshiramiz, keyin saqlaymiz.
        me = api(token, "getMe", {})
        if persist:
            cfg = save_config(token, admin_id)
        else:
            # Railway rejimi: token faqat muhit o'zgaruvchisida, diskka yozilmaydi.
            cfg = {"token": token, "admin_id": admin_id, "answer_key": ANSWER_KEY}
        STOP.clear()
        BOT_STATUS["running"] = True
        BOT_STATUS["message"] = f"BOT ISHLADI: @{me.get('username','bot')}"
        BOT_THREAD = threading.Thread(target=polling, args=(cfg["token"], cfg), daemon=True)
        BOT_THREAD.start()
        API_BACKGROUND.submit(setup_admin_menu, cfg["token"], cfg["admin_id"])
        return BOT_STATUS["message"]

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if not self._local_host():
            self.send_error(403); return
        if self.path == "/":
            body = HTML.encode()
            self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8")
            self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
        elif self.path == "/status":
            self.reply({"message": BOT_STATUS["message"], "running": BOT_STATUS["running"]})
        else:
            self.send_error(404)
    def _local_host(self):
        # DNS-rebinding hujumlaridan himoya: faqat shu kompyuter manzili qabul qilinadi.
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")
    def do_POST(self):
        if self.path != "/start":
            self.send_error(404); return
        # CSRF himoyasi: begona saytlar JSON so'rovni bu panelga yubora olmaydi.
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        origin = self.headers.get("Origin")
        if (not self._local_host() or ctype != "application/json"
                or (origin and origin not in ("http://127.0.0.1:8000", "http://localhost:8000"))):
            self.send_error(403); return
        try:
            if BOT_STATUS["running"]:
                self.reply({"message":"BOT ALLAQACHON ISHLAYAPTI. Token yoki Admin ID ni o'zgartirish uchun dasturni yopib, qayta oching.","ok":True}); return
            length=int(self.headers.get("Content-Length","0"))
            if length > 10000:
                raise ValueError("So'rov juda katta")
            data=json.loads(self.rfile.read(length).decode())
            token=str(data["token"]).strip()
            admin_id=int(str(data["admin_id"]).strip())
            message=start_bot(token, admin_id)
            self.reply({"message":message,"ok":True})
        except Exception as e:
            BOT_STATUS["message"]="XATOLIK YUZ BERDI: "+str(e)
            self.reply({"message":BOT_STATUS["message"],"ok":False}, status=400)
    def reply(self,obj,status=200):
        body=json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(status);self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
    def log_message(self,*args): pass

def run_server_mode(token, admin_id):
    """Railway (yoki boshqa server) rejimi: veb-panelsiz, muhit o'zgaruvchilari bilan."""
    print("Server rejimi: bot BOT_TOKEN va ADMIN_ID muhit o'zgaruvchilaridan ishga tushmoqda.")
    if DATABASE_URL:
        print("Natijalar Postgres bazasiga saqlanadi.")
        while True:
            try:
                db_init()
                break
            except Exception as e:
                print("Bazaga ulanib bo'lmadi, 5 soniyadan keyin qayta urinamiz:", e)
                time.sleep(5)
    else:
        print("Natijalar fayli:", RESULTS_FILE)
    while True:
        try:
            print(start_bot(token, admin_id, persist=False))
            break
        except Exception as e:
            print("Ishga tushirib bo'lmadi, 10 soniyadan keyin qayta urinamiz:", e)
            time.sleep(10)
    BOT_THREAD.join()

def run_local_mode():
    print("AL-AZIZ ACADEMY bot paneli: http://127.0.0.1:8000")
    if DATABASE_URL:
        db_init()
    saved = config_read()
    if saved.get("token") and saved.get("admin_id"):
        # Oldin saqlangan sozlama bo'lsa, bot avtomatik ishga tushadi.
        try:
            print(start_bot(saved["token"], int(saved["admin_id"])))
        except Exception as e:
            print("Saqlangan token bilan ishga tushirib bo'lmadi:", e)
    print("Brauzerda shu manzilni oching. Oynani yopmang — bot ishlashi uchun dastur ochiq turishi kerak.")
    ThreadingHTTPServer(("127.0.0.1",8000),Handler).serve_forever()

if __name__ == "__main__":
    env_token = os.environ.get("BOT_TOKEN", "").strip()
    env_admin = os.environ.get("ADMIN_ID", "").strip()
    if env_token:
        if not env_admin.lstrip("-").isdigit():
            raise SystemExit("ADMIN_ID muhit o'zgaruvchisi to'g'ri raqam emas.")
        run_server_mode(env_token, int(env_admin))
    else:
        run_local_mode()
