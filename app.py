import csv, io, os, re, secrets, tempfile, threading
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx, psycopg
from faster_whisper import WhisperModel
from rapidfuzz import fuzz, process
from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse
from pyluach import dates
from starlette.concurrency import run_in_threadpool

_found = {}
TZ = ZoneInfo("Asia/Jerusalem")
SECRET, ADMIN, DB = os.environ["API_SECRET"], os.environ["ADMIN_KEY"], os.environ["DATABASE_URL"]
MAX_PER_PHONE = int(os.getenv("MAX_PER_PHONE", "2"))
MONTHS = "ינואר פברואר מרץ אפריל מאי יוני יולי אוגוסט ספטמבר אוקטובר נובמבר דצמבר".split()
PETITION = (Path(__file__).parent / "petition.txt").read_text(encoding="utf-8")
app = FastAPI()
YEMOT_TOKEN = os.environ["YEMOT_TOKEN"]
STREETS = list(dict.fromkeys(
    x.strip() for x in (Path(__file__).parent / "streets.txt").read_text(encoding="utf-8-sig").splitlines()
    if x.strip() and "B144" not in x and "מפות" not in x))
LOCK = threading.Lock()
_model = None


def transcribe(path, hint):
    """מוריד הקלטה מימות המשיח ומתמלל אותה"""
    global _model
    if not path.lower().endswith(".wav"):
        path += ".wav"
    r = httpx.get("https://www.call2all.co.il/ym/api/DownloadFile", timeout=15,
                  params={"token": YEMOT_TOKEN, "path": "ivr2:/" + path.split(":")[-1].lstrip("/")})
    r.raise_for_status()
    if r.content[:4] != b"RIFF":
        raise ValueError("לא התקבל קובץ שמע")
    with LOCK, tempfile.NamedTemporaryFile(suffix=".wav") as f:
        f.write(r.content)
        f.flush()
        _model = _model or WhisperModel(os.getenv("WHISPER_MODEL", "base"), device="cpu",
                                        compute_type="int8", cpu_threads=1)
        parts, _ = _model.transcribe(f.name, language="he", beam_size=1, initial_prompt=hint)
        return " ".join(x.text.strip() for x in parts).strip(" .,!?")


def matches(heard):
    text = re.sub(r"^(רחוב|ברחוב|שדרות|סמטת)\s+", "", heard)
    found = process.extract(text, STREETS, scorer=fuzz.WRatio, limit=3, score_cutoff=60)
    return [m[0] for m in found]


def fill_names():
    """תמלול השמות אחרי סיום השיחה"""
    with db() as c:
        rows = c.execute("SELECT call_id,first_rec,last_rec FROM signers WHERE first_name=''").fetchall()
    for call_id, first, last in rows:
        try:
            a = transcribe(first, "שם פרטי")
            b = transcribe(last, "שם משפחה")
            with db() as c:
                c.execute("UPDATE signers SET first_name=%s,last_name=%s WHERE call_id=%s", (a, b, call_id))
        except Exception as e:
            print("transcribe failed", call_id, type(e).__name__)


def ask(msg, var, keys="1.2", digits=1):
    return f"read={say(msg)}={var},no,{digits},1,10,No,yes,yes,,{keys},,,,"


def record(msg, var, name):
    return f"read={say(msg)}={var},no,record,/Atzuma,{name},,,,1,15"


def db():
    return psycopg.connect(DB)


@app.on_event("startup")
def init():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS signers(
            call_id text PRIMARY KEY, phone text NOT NULL,
            first_name text DEFAULT '', last_name text DEFAULT '',
            street text, house text, first_rec text, last_rec text, street_rec text,
            hebrew_date text, signed_at timestamptz DEFAULT now())""")


def clean(text):
    """תווים ששוברים את תחביר ימות המשיח"""
    return " ".join(re.sub(r"[.\-\"'&|=,/]", " ", text).split())


def say(text):
    # כל שורה נשארת הודעה קצרה, ונקודה מפרידה בין הודעות
    return ".".join("t-" + clean(line) for line in text.splitlines() if clean(line))


def bye(text):
    return f"id_list_message={say(text)}&go_to_folder=hangup"


def handle(p):
    now = datetime.now(TZ)
    phone, call_id = p.get("ApiPhone", ""), re.sub(r"\W", "", p.get("ApiCallId", ""))[:40]
    if not phone.isdigit() or len(phone) < 9 or not call_id:
        return bye("לא ניתן לחתום ממספר חסוי")

    with db() as c:
        if c.execute("SELECT 1 FROM signers WHERE call_id=%s", (call_id,)).fetchone():
            return bye("חתימתכם כבר נקלטה")
        used = c.execute("SELECT count(*) FROM signers WHERE phone=%s", (phone,)).fetchone()[0]
    if used >= MAX_PER_PHONE:
        return bye("ממספר זה כבר נקלטו מספר החתימות המרבי")

    if "go" not in p:
        msg = say("עצומה לשמירת השבת ברחובות בני ברק\n"
                  "לחתימה הקישו 1 בכל שלב ליציאה הקישו 2\n" + PETITION +
                  "\nלחתימה הקישו 1 ליציאה הקישו 2")
        return f"read={msg}=go,no,1,1,10,No,yes,yes,,1.2,,,,"
    if p["go"] != "1":
        return bye("תודה ושלום")

    if "first" not in p:
        return record("יישמרו הטלפון ההקלטות והתמלול לצורך העצומה\n"
                      "אמרו את שמכם הפרטי ובסיום הקישו סולמית", "first", call_id + "a")
    if "last" not in p:
        return record("אמרו את שם המשפחה ובסיום הקישו סולמית", "last", call_id + "b")

    street, rec = "", ""
    for i in (1, 2, 3):
        rv, cv = f"rec{i}", f"pick{i}"
        if rv not in p:
            return record("אמרו את שם הרחוב או השכונה בבני ברק בלבד ובסיום הקישו סולמית",
                          rv, f"{call_id}s{i}")
        rec = p[rv]
        if p.get(cv) == "0":
            continue
        # התוצאות חוזרות בבקשה הבאה, לכן שומרים אותן ולא מתמללים שוב
        if rec not in _found:
            try:
                _found[rec] = matches(transcribe(rec, "רחוב בבני ברק: רבי עקיבא, חזון איש, ירושלים"))
            except Exception as e:
                print("street failed", type(e).__name__)
                _found[rec] = []
        options = _found[rec]
        keys = [str(n) for n in range(len(options) + 1)]
        if cv not in p:
            if not options and i == 3:
                break
            menu = "\n".join(f"ל{clean(o)} הקישו {n}" for n, o in enumerate(options, 1))
            return ask((menu or "לא זוהה רחוב") + "\nלהקלטה מחדש הקישו 0", cv, ".".join(keys))
        if p[cv] in keys:
            street = options[int(p[cv]) - 1]
        break

    if "house" not in p:
        return ask("הקישו את מספר הבית ובסיום סולמית", "house", "", 4)

    heb = dates.GregorianDate(now.year, now.month, now.day).to_heb().hebrew_date_string()
    if "ok" not in p:
        msg = say(f"היום {heb}\n{now.day} ב{MONTHS[now.month - 1]} {now.year}\n"
                  "בחתימתי אני מצטרף לדרישה שבעצומה\n"
                  "לאישור אני מאשר הקישו 1 לביטול הקישו 2")
        return f"read={msg}=ok,no,1,1,10,No,yes,yes,,1.2,,,,"
    if p["ok"] != "1":
        return bye("החתימה בוטלה")

    with db() as c:
        c.execute("INSERT INTO signers(call_id,phone,street,house,first_rec,last_rec,street_rec,hebrew_date) "
                  "VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                  (call_id, phone, street, p["house"], p["first"], p["last"], rec, heb))
    threading.Thread(target=fill_names, daemon=True).start()
    return bye("חתימתכם נקלטה בהצלחה\nתודה רבה")


@app.api_route("/yemot", methods=["GET", "POST"])
async def yemot(request: Request):
    p = dict(request.query_params)
    if request.method == "POST":
        p.update(await request.form())
    if not secrets.compare_digest(p.get("secret", "").encode(), SECRET.encode()):
        return PlainTextResponse("forbidden", 403)
    if p.get("hangup") == "yes":
        return PlainTextResponse("ok")
    return PlainTextResponse(await run_in_threadpool(handle, p))


@app.get("/export")
def export(key: str = ""):
    if not secrets.compare_digest(key.encode(), ADMIN.encode()):
        return PlainTextResponse("forbidden", 403)
    threading.Thread(target=fill_names, daemon=True).start()  # השלמת תמלולים חסרים
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["טלפון", "שם פרטי", "משפחה", "רחוב", "בית", "הקלטת שם", "הקלטת משפחה",
                "הקלטת רחוב", "תאריך עברי", "מועד"])
    with db() as c:
        for row in c.execute("SELECT phone,first_name,last_name,street,house,first_rec,last_rec,"
                             "street_rec,hebrew_date,signed_at FROM signers ORDER BY signed_at"):
            cells = [str(v or "") for v in row[:-1]]
            cells = ["'" + v if v.startswith(("=", "+", "-", "@")) else v for v in cells]
            cells[0] = '="%s"' % row[0]
            w.writerow(cells + [row[-1].astimezone(TZ).strftime("%d/%m/%Y %H:%M")])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=signatures.csv"})
