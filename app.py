import csv, io, os, re, secrets
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx, psycopg
from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse
from pyluach import dates

TZ = ZoneInfo("Asia/Jerusalem")
SECRET, ADMIN, DB = os.environ["API_SECRET"], os.environ["ADMIN_KEY"], os.environ["DATABASE_URL"]
MAX_PER_PHONE = int(os.getenv("MAX_PER_PHONE", "2"))
BEFORE = timedelta(minutes=int(os.getenv("MINUTES_BEFORE", "60")))
AFTER = timedelta(minutes=int(os.getenv("MINUTES_AFTER", "30")))
MONTHS = "ינואר פברואר מרץ אפריל מאי יוני יולי אוגוסט ספטמבר אוקטובר נובמבר דצמבר".split()
PETITION = (Path(__file__).parent / "petition.txt").read_text(encoding="utf-8")
app = FastAPI()
_cache = {}


def db():
    return psycopg.connect(DB)


@app.on_event("startup")
def init():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS signatures(
            call_id text PRIMARY KEY, phone text NOT NULL, recording text NOT NULL,
            hebrew_date text NOT NULL, signed_at timestamptz NOT NULL DEFAULT now())""")


def clean(text):
    """תווים ששוברים את תחביר ימות המשיח"""
    return " ".join(re.sub(r"[.\-\"'&|=,/]", " ", text).split())


def say(text):
    # כל שורה נשארת הודעה קצרה, ונקודה מפרידה בין הודעות
    return ".".join("t-" + clean(line) for line in text.splitlines() if clean(line))


def closed_now(now):
    """סגור בשבת ובחג. אם אין זמנים, הקו סגור ליתר ביטחון."""
    day = now.date()
    if day not in _cache:
        r = httpx.get("https://www.hebcal.com/hebcal", timeout=8, params={
            "v": 1, "cfg": "json", "c": "on", "maj": "on", "i": "on", "M": "on",
            "geo": "pos", "latitude": 32.0807, "longitude": 34.8338,
            "tzid": "Asia/Jerusalem", "start": day - timedelta(days=5),
            "end": day + timedelta(days=5)})
        r.raise_for_status()
        events = sorted(
            (datetime.fromisoformat(i["date"]), i["category"])
            for i in r.json()["items"] if i["category"] in ("candles", "havdalah"))
        if not events:
            raise ValueError("no times")
        _cache.clear()
        _cache[day] = events
    start = None
    for when, kind in _cache[day]:
        if kind == "candles":
            start = start or when
        else:
            if start and start - BEFORE <= now <= when + AFTER:
                return True
            start = None
    return bool(start and now >= start - BEFORE)


def bye(text):
    return f"id_list_message={say(text)}&go_to_folder=hangup"


def handle(p):
    now = datetime.now(TZ)
    try:
        if closed_now(now):
            return bye("הקו אינו פעיל בשבת ובחג")
    except Exception:
        return bye("הקו אינו זמין כעת\nנסו שוב מאוחר יותר")

    phone, call_id = p.get("ApiPhone", ""), re.sub(r"\W", "", p.get("ApiCallId", ""))[:40]
    if not phone.isdigit() or len(phone) < 9 or not call_id:
        return bye("לא ניתן לחתום ממספר חסוי")

    with db() as c:
        if c.execute("SELECT 1 FROM signatures WHERE call_id=%s", (call_id,)).fetchone():
            return bye("חתימתכם כבר נקלטה")
        used = c.execute("SELECT count(*) FROM signatures WHERE phone=%s", (phone,)).fetchone()[0]
    if used >= MAX_PER_PHONE:
        return bye("ממספר זה כבר נקלטו מספר החתימות המרבי")

    if "go" not in p:
        msg = say("עצומה לשמירת השבת ברחובות בני ברק\n"
                  "לחתימה הקישו 1 בכל שלב ליציאה הקישו 2\n" + PETITION +
                  "\nלחתימה הקישו 1 ליציאה הקישו 2")
        return f"read={msg}=go,no,1,1,10,No,yes,yes,,1.2,,,,"
    if p["go"] != "1":
        return bye("תודה ושלום")

    if "name" not in p:
        msg = say("בחתימתכם יישמרו מספר הטלפון והקלטת השם לצורך העצומה\n"
                  "אמרו לאחר הצליל שם פרטי שם משפחה ורחוב מגורים ובסיום הקישו סולמית")
        return f"read={msg}=name,no,record,/Atzuma,{call_id},,,,2,30"

    heb = dates.GregorianDate(now.year, now.month, now.day).to_heb().hebrew_date_string()
    if "ok" not in p:
        msg = say(f"היום {heb}\n{now.day} ב{MONTHS[now.month - 1]} {now.year}\n"
                  "בחתימתי אני מצטרף לדרישה שבעצומה\n"
                  "לאישור אני מאשר הקישו 1 לביטול הקישו 2")
        return f"read={msg}=ok,no,1,1,10,No,yes,yes,,1.2,,,,"
    if p["ok"] != "1":
        return bye("החתימה בוטלה")

    with db() as c:
        c.execute("INSERT INTO signatures(call_id,phone,recording,hebrew_date) "
                  "VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                  (call_id, phone, p["name"], heb))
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
    return PlainTextResponse(handle(p))


@app.get("/export")
def export(key: str = ""):
    if not secrets.compare_digest(key.encode(), ADMIN.encode()):
        return PlainTextResponse("forbidden", 403)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["טלפון", "קובץ הקלטה", "תאריך עברי", "מועד חתימה"])
    with db() as c:
        for phone, rec, heb, at in c.execute(
                "SELECT phone,recording,hebrew_date,signed_at FROM signatures ORDER BY signed_at"):
            w.writerow(['="%s"' % phone if phone.isdigit() else "", rec, heb,
                        at.astimezone(TZ).strftime("%d/%m/%Y %H:%M")])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=signatures.csv"})
