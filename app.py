# -*- coding: utf-8 -*-
import os
import re
import json
import sqlite3
import uuid
import wave
import subprocess
import shutil
import asyncio
import threading
import difflib
from datetime import datetime, timedelta
from typing import List, Optional

import numpy as np
import requests
from fastapi import FastAPI, Request, Form, File, UploadFile, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, StreamingResponse
import jwt


# ---------- Загрузка .env ----------
def load_dotenv():
    if os.path.exists(".env"):
        try:
            with open(".env", "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        except Exception:
            pass


load_dotenv()

SECRET_KEY = os.environ.get("JWT_SECRET", "preispodnya_butik_secret_jwt_2026")
ALGORITHM = "HS256"
PROJECTS_DB = "projects.json"
UPLOAD_DIR = "web_uploads"
RENDER_PROGRESS = {}
OUTPUT_DIR = "web_outputs"

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

ROLE_SUPER = "superadmin"
ROLE_ADMIN = "admin"
ROLE_1H = "user_1h"
ROLE_24H = "user_24h"
ROLE_DURATIONS = {ROLE_1H: 1, ROLE_24H: 24}

DEFAULT_SETTINGS = {
    "freq": 1000,       # частота / высота пика, Гц
    "pulse_hz": 0,      # скорость пульсации пиков (0 = сплошной)
    "volume": 0.35,     # громкость 0..1
    "pad": 0.06         # запас вокруг слова, сек
}


# ---------- База пользователей ----------
def init_db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'user_24h',
        expires_at TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    try:
        c.execute("ALTER TABLE users ADD COLUMN expires_at TEXT")
    except Exception:
        pass
    c.execute("SELECT * FROM users WHERE username='admin'")
    if not c.fetchone():
        c.execute(
            "INSERT INTO users (username,password,role,expires_at) VALUES ('admin','admin123',?,'')",
            (ROLE_SUPER,)
        )
    else:
        c.execute(
            "UPDATE users SET role=?, password='admin123', expires_at='' WHERE username='admin'",
            (ROLE_SUPER,)
        )
    conn.commit()
    conn.close()


init_db()


# ---------- Словарь матов (РФ + КЗ) ----------
BAD_SUBSTRINGS = [
    "хуй", "хуе", "хуя", "хуи", "хул", "хуем", "хуйн", "хуесос", "хуев", "ахуе", "охуе", "поху",
    "нахуй", "нахуя", "нихуя", "хуяк", "хуила", "хуйло", "хуйня", "хуйню", "хуйни",
    "пизд", "пезд", "пизж", "пзд", "пизда", "пизде", "пиздо", "пизди", "пиздюк", "пизден",
    "пиздец", "пиздато", "пиздатый", "пиздабол", "пиздобрат", "распиздя", "спизди",
    "ебат", "ебан", "ебал", "ебл", "ебу", "ебн", "ебо", "уеб", "уебан", "уебок", "уебищ",
    "заеб", "заебал", "заебись", "наеб", "наебал", "наебк", "выеб", "проеб", "подъеб",
    "доеб", "разъеб", "отъеб", "съеб", "перееб", "ибат", "ибан", "ибал", "ебись", "ебло",
    "ебальн", "ебуч", "долбоеб", "долбоя", "долбоящ",
    "бляд", "блят", "бляц", "блядь", "блять", "блядин", "блядск", "распизд",
    "мудак", "мудац", "мудач", "мудил", "мудило",
    "гондон", "гандон",
    "пидор", "пидар", "педор", "педар", "пидорас", "пидорск", "пидарск", "пидорасн", "пидр",
    "залуп", "мандо", "манда", "манде", "мандавош",
    "шлюх", "сучар", "сучон", "сучк", "сучий", "сучья", "сучье",
    "ебучий", "ебучая", "ебучее", "ебучие",
    # Казахские
    "котак", "котакбас", "кутак", "котакка", "котактан",
    "шешен", "шешенд", "шешендi", "шешене",
    "амын", "амынд", "амшык",
    "сигей", "сигин", "сигил", "сиге", "сигейин", "сигиндер", "сигейди", "сигеді",
    "жалеп",
    "ташак", "ташакбас",
    "енең", "енен", "енеңд", "ененд", "енеңдi", "енендi",
    "сұқ", "сук", "сүй", "сық", "боқ", "көт", "көтбас", "көтке", "көтті",
    # дополнительные частые
    "лох", "лошара", "чмо", "чмошник", "лошок"
]

EXACT_BAD_WORDS = {
    "бля", "бл", "сука", "сук", "суки", "сукой", "нах", "пох", "хер", "хера", "херня", "херово",
    "ам", "амы", "сіг", "сиг", "боқ", "көт", "сұқ", "сүй", "сық"
}

SAFE_WORDS = {
    "хрен", "хрена", "хреново", "блин", "капец", "пипец",
    "фиг", "фига", "нафиг", "пофиг"
}

PROMPT = PROMPT = (
    "Разговорная речь со стрима, эмоции, маты, ненормативная лексика, русский и казахский мат. "
    "Обязательно дословно записывай маты без цензуры и эвфемизмов: блядь, блять, бля, сука, сучка, "
    "пиздец, пизда, пиздабол, нахуй, хуй, хуя, хуевый, охуел, похуй, ахуеть, ебать, ебанный, ебал, заебал, "
    "мудак, пидор, пидорас, гандон, долбоеб, шлюха, сучара, "
    "котакбас, қотақбас, шешең, сігей, жалеп, амын, енең, ташақ."
)


def normalize_ru_kz(s: str) -> str:
    s = s.lower().replace("ё", "е")
    trans = str.maketrans({
        "ә": "а", "ғ": "г", "қ": "к", "ң": "н",
        "ө": "о", "ұ": "у", "ү": "у", "і": "и", "һ": "х"
    })
    return s.translate(trans)


def is_bad(txt: str) -> bool:
    if not txt:
        return False
    if "*" in txt:
        return True
    raw_low = txt.lower().strip()
    if raw_low in SAFE_WORDS:
        return False
    norm = normalize_ru_kz(raw_low)
    letters = re.sub(r"[^а-яa-zәғқңөұүі]", "", norm)
    if not letters or letters in SAFE_WORDS:
        return False
    if letters in EXACT_BAD_WORDS:
        return True
    for root in BAD_SUBSTRINGS:
        if root in letters:
            return True
    # Фаззи-проверка для характерных слов, которые Whisper может слегка исказить
    if len(letters) >= 4:
        for canonical in ("блядь", "пиздец", "хуйня", "ебать", "заебал", "сука", "пидор", "мудак", "котакбас", "шешен"):
            if difflib.SequenceMatcher(None, letters, canonical).ratio() >= 0.82:
                return True
    return False


# Разорванные пробелами/дефисами маты в тексте сегмента
SPLIT_BAD_REGEX = re.compile(
    r"\b(?:"
    r"на\s*ху[йя]|по\s*ху[йя]|ху[йя]\s*ня|"
    r"бля\s*дь|бля\s*ть|пиз\s*дец|пиз\s*да|"
    r"за\s*ебал|на\s*ебал|у\s*ебок|долбо\s*еб|"
    r"су\s*ка|су\s*чка|му\s*дак|пи\s*дор|"
    r"ко\s*так\s*бас|ше\s*шең|сі\s*гей|"
    r"[а-яәғқңөұүіa-z]*\*[а-яәғқңөұүіa-z*]+"
    r")\b",
    re.IGNORECASE
)


def find_swears_in_text(text: str) -> List[str]:
    if not text:
        return []
    found = []
    # 1. По словам
    for token in re.findall(r"[А-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүІіA-Za-z0-9*]+", text):
        if is_bad(token):
            found.append(token)
    # 2. Разорванные формы
    norm_text = normalize_ru_kz(text)
    for m in SPLIT_BAD_REGEX.finditer(norm_text):
        val = m.group(0).strip()
        if val and not any(val.lower() in f.lower() for f in found):
            found.append(val)
    return found


# ---------- Хранилище проектов ----------
PROJECTS = {}
PROJECTS_LOCK = threading.Lock()


def load_projects():
    global PROJECTS
    if os.path.exists(PROJECTS_DB):
        try:
            with open(PROJECTS_DB, "r", encoding="utf-8") as f:
                PROJECTS = json.load(f)
        except Exception:
            PROJECTS = {}


def save_projects():
    try:
        with PROJECTS_LOCK:
            with open(PROJECTS_DB, "w", encoding="utf-8") as f:
                json.dump(PROJECTS, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("save_projects error:", e)


load_projects()


# ---------- Groq Whisper large-v3 ----------
def get_groq_keys() -> List[str]:
    raw = os.environ.get("GROQ_API_KEYS") or os.environ.get("GROQ_API_KEY") or ""
    keys = [k.strip() for k in re.split(r"[,\n;]+", raw) if k.strip()]
    return keys


def groq_transcribe_file(audio_path: str, offset: float = 0.0) -> List[dict]:
    keys = get_groq_keys()
    if not keys:
        raise RuntimeError("GROQ_API_KEY не задан. Добавьте его в файл .env в корне проекта.")

    with open(audio_path, "rb") as f:
        audio_bytes = f.read()

    last_err = None
    for idx, key in enumerate(keys):
        headers = {"Authorization": f"Bearer {key}"}
        data = {
            "model": "whisper-large-v3",
            "language": "ru",
            "prompt": PROMPT,
            "response_format": "verbose_json",
            "temperature": "0",
            "timestamp_granularities[]": ["word", "segment"],
        }
        files = {"file": (os.path.basename(audio_path), audio_bytes, "audio/mpeg")}
        try:
            r = requests.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers=headers,
                data=data,
                files=files,
                timeout=240
            )
            if r.status_code == 200:
                return parse_groq_response(r.json(), offset)
            last_err = f"Groq HTTP {r.status_code}: {r.text[:300]}"
            print(last_err)
        except Exception as e:
            last_err = f"Groq request error: {e}"
            print(last_err)

    raise RuntimeError(last_err or "Не удалось получить ответ от Groq")


def parse_groq_response(data: dict, offset: float) -> List[dict]:
    markers = []
    seen = set()

    def add_marker(word_text: str, start: float, end: float):
        word_clean = word_text.strip()
        if not word_clean:
            return
        st = max(0.0, float(start) + offset)
        en = max(st + 0.05, float(end) + offset)
        key = (round(st, 2), round(en, 2), word_clean.lower())
        if key in seen:
            return
        # Если почти такой же маркер уже есть в пределах 0.4с — сливаем интервалы
        for m in markers:
            if abs(m["start"] - st) < 0.4 and m["word"].lower() == word_clean.lower():
                m["end"] = max(m["end"], en)
                return
        seen.add(key)
        markers.append({
            "word": word_clean,
            "start": round(st, 3),
            "end": round(en, 3),
            "mode": "beep",
            "source": "auto"
        })

    for seg in data.get("segments", []) or []:
        seg_start = float(seg.get("start", 0.0))
        seg_end = float(seg.get("end", seg_start + 0.5))
        words = seg.get("words") or []
        if words:
            for w in words:
                wt = w.get("word", "") or ""
                if is_bad(wt):
                    add_marker(
                        wt,
                        float(w.get("start", seg_start)),
                        float(w.get("end", seg_end))
                    )
        seg_text = seg.get("text", "") or ""
        if seg_text:
            for bad_token in find_swears_in_text(seg_text):
                already = False
                for m in markers:
                    if m["start"] >= seg_start - 0.3 and m["end"] <= seg_end + 0.3:
                        if bad_token.lower()[:3] in m["word"].lower():
                            already = True
                            break
                if not already:
                    add_marker(bad_token, seg_start, seg_end)

    markers.sort(key=lambda x: x["start"])
    return markers

def get_media_duration(path: str) -> float:
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            stderr=subprocess.DEVNULL
        ).decode().strip()
        return float(out)
    except Exception:
        return 0.0


def transcribe_sync(file_path: str) -> List[dict]:
    # Сжимаем звук в лёгкий MP3 16кГц моно 32kbps — 1 час ~ 14 МБ, влезает в лимит Groq 25 МБ
    base_tmp = os.path.join(UPLOAD_DIR, f"{uuid.uuid4()}_audio")
    temp_mp3 = base_tmp + ".mp3"
    subprocess.run(
        ["ffmpeg", "-y", "-threads", "2", "-i", file_path,
         "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", temp_mp3],
        capture_output=True
    )
    if not os.path.exists(temp_mp3) or os.path.getsize(temp_mp3) == 0:
        raise RuntimeError("ffmpeg не смог извлечь аудио из видео")

    duration = get_media_duration(temp_mp3)
    size_mb = os.path.getsize(temp_mp3) / (1024 * 1024)

    # Если файл > 22 МБ или длиннее 30 минут — режем на куски по 20 минут
    if size_mb > 22 or duration > 1800:
        chunk_pattern = base_tmp + "_chunk_%03d.mp3"
        subprocess.run(
            ["ffmpeg", "-y", "-i", temp_mp3, "-f", "segment",
             "-segment_time", "1200", "-c", "copy", chunk_pattern],
            capture_output=True
        )
        chunk_files = sorted(
            os.path.join(UPLOAD_DIR, fn) for fn in os.listdir(UPLOAD_DIR)
            if fn.startswith(os.path.basename(base_tmp) + "_chunk_")
        )
        all_markers = []
        for i, cf in enumerate(chunk_files):
            offset = i * 1200.0
            try:
                part = groq_transcribe_file(cf, offset=offset)
                all_markers.extend(part)
            finally:
                try:
                    os.remove(cf)
                except Exception:
                    pass
        try:
            os.remove(temp_mp3)
        except Exception:
            pass
        all_markers.sort(key=lambda x: x["start"])
        return all_markers
    else:
        try:
            return groq_transcribe_file(temp_mp3, offset=0.0)
        finally:
            try:
                os.remove(temp_mp3)
            except Exception:
                pass


async def run_transcription(project_id: str, path: str):
    if project_id in PROJECTS:
        PROJECTS[project_id]["status"] = "processing"
        PROJECTS[project_id]["error"] = ""
        save_projects()
    try:
        markers = await asyncio.to_thread(transcribe_sync, path)
        if project_id in PROJECTS:
            PROJECTS[project_id]["markers"] = markers
            PROJECTS[project_id]["status"] = "ready"
            save_projects()
    except Exception as e:
        print("Ошибка транскрибации:", e)
        if project_id in PROJECTS:
            PROJECTS[project_id]["status"] = "error"
            PROJECTS[project_id]["error"] = str(e)
            save_projects()


# ---------- FastAPI ----------
app = FastAPI(title="ПРЕИСПОДНЯ BUTIK")


def create_token(data: dict) -> str:
    t = data.copy()
    t.update({"exp": datetime.utcnow() + timedelta(days=7)})
    return jwt.encode(t, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except Exception:
        return None


def validate_user(payload: Optional[dict]) -> Optional[dict]:
    if not payload:
        return None
    username = payload.get("username")
    if not username:
        return None
    conn = sqlite3.connect(DB_PATH, timeout=30)
    c = conn.cursor()
    c.execute("SELECT role, expires_at FROM users WHERE username=?", (username,))
    row = c.fetchone()
    conn.close()
    if not row:
        return None
    role, expires_at = row
    if expires_at:
        try:
            if datetime.fromisoformat(expires_at) < datetime.utcnow():
                conn = sqlite3.connect(DB_PATH, timeout=30)
                c = conn.cursor()
                c.execute("DELETE FROM users WHERE username=?", (username,))
                conn.commit()
                conn.close()
                return None
        except Exception:
            pass
    return {"username": username, "role": role}


def get_current_user(request: Request) -> Optional[dict]:
    token = None
    auth = request.headers.get("Authorization")
    if auth and auth.startswith("Bearer "):
        token = auth.split(" ", 1)[1]
    if not token:
        token = request.cookies.get("access_token")
    if not token:
        token = request.query_params.get("token")
    if not token:
        return None
    return validate_user(decode_token(token))


def cleanup_expired():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    c = conn.cursor()
    c.execute("SELECT username, expires_at FROM users WHERE expires_at IS NOT NULL AND expires_at != ''")
    rows = c.fetchall()
    now = datetime.utcnow()
    to_delete = []
    for u, e in rows:
        try:
            if datetime.fromisoformat(e) < now:
                to_delete.append(u)
        except Exception:
            pass
    for u in to_delete:
        c.execute("DELETE FROM users WHERE username=?", (u,))
    conn.commit()
    conn.close()


@app.on_event("startup")
async def startup_event():
    async def loop():
        while True:
            try:
                cleanup_expired()
            except Exception:
                pass
            await asyncio.sleep(60)
    asyncio.create_task(loop())


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
async def get_index():
    with open("index.html", "r", encoding="utf-8") as f:
        return f.read()


@app.get("/api/me")
async def get_me(request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    return user


@app.post("/api/login")
async def login(username: str = Form(...), password: str = Form(...)):
    conn = sqlite3.connect(DB_PATH, timeout=30)
    c = conn.cursor()
    c.execute(
        "SELECT username, role, expires_at FROM users WHERE username=? AND password=?",
        (username, password)
    )
    user = c.fetchone()
    conn.close()
    if not user:
        raise HTTPException(status_code=400, detail="Неверный логин или пароль")
    if user[2]:
        try:
            if datetime.fromisoformat(user[2]) < datetime.utcnow():
                conn = sqlite3.connect(DB_PATH, timeout=30)
                c = conn.cursor()
                c.execute("DELETE FROM users WHERE username=?", (username,))
                conn.commit()
                conn.close()
                raise HTTPException(status_code=400, detail="Срок действия аккаунта истёк")
        except HTTPException:
            raise
        except Exception:
            pass
    token = create_token({"username": user[0], "role": user[1]})
    resp = JSONResponse({
        "status": "ok",
        "token": token,
        "username": user[0],
        "role": user[1]
    })
    resp.set_cookie(key="access_token", value=token, httponly=False, samesite="lax", path="/")
    return resp


@app.post("/api/logout")
async def logout():
    resp = JSONResponse({"status": "ok"})
    resp.delete_cookie("access_token", path="/")
    return resp


@app.get("/api/users")
async def list_users(request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in (ROLE_SUPER, ROLE_ADMIN):
        raise HTTPException(status_code=403)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    c = conn.cursor()
    c.execute("SELECT username, role, expires_at FROM users")
    rows = c.fetchall()
    conn.close()
    return [{"username": r[0], "role": r[1], "expires_at": r[2] or ""} for r in rows]


@app.post("/api/users")
async def add_user(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    role: str = Form(ROLE_24H)
):
    user = get_current_user(request)
    if not user or user["role"] != ROLE_SUPER:
        raise HTTPException(status_code=403, detail="Только superadmin может создавать аккаунты")
    if role not in (ROLE_SUPER, ROLE_ADMIN, ROLE_1H, ROLE_24H):
        role = ROLE_24H
    expires_at = ""
    if role in ROLE_DURATIONS:
        expires_at = (datetime.utcnow() + timedelta(hours=ROLE_DURATIONS[role])).isoformat()
    conn = sqlite3.connect(DB_PATH, timeout=30)
    c = conn.cursor()
    try:
        c.execute(
            "INSERT INTO users (username,password,role,expires_at) VALUES (?,?,?,?)",
            (username, password, role, expires_at)
        )
        conn.commit()
    except Exception:
        conn.close()
        raise HTTPException(status_code=400, detail="Пользователь уже существует")
    conn.close()
    return {"status": "ok"}


@app.delete("/api/users/{username}")
async def delete_user(username: str, request: Request):
    user = get_current_user(request)
    if not user or user["role"] != ROLE_SUPER:
        raise HTTPException(status_code=403)
    if username == "admin":
        raise HTTPException(status_code=400, detail="Нельзя удалить главного admin")
    conn = sqlite3.connect(DB_PATH, timeout=30)
    c = conn.cursor()
    c.execute("DELETE FROM users WHERE username=?", (username,))
    conn.commit()
    conn.close()
    return {"status": "ok"}


@app.post("/api/upload")
async def upload_videos(
    request: Request,
    files: List[UploadFile] = File(...)
):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    created = []
    for file in files:
        pid = str(uuid.uuid4())
        safe_name = re.sub(r"[^\w.\-]+", "_", file.filename or "video.mp4")
        path = os.path.join(UPLOAD_DIR, f"{pid}_{safe_name}")
        with open(path, "wb") as buf:
            shutil.copyfileobj(file.file, buf)
        proj = {
            "id": pid,
            "filename": safe_name,
            "path": path,
            "markers": [],
            "owner": user["username"],
            "status": "processing",
            "error": "",
            "settings": dict(DEFAULT_SETTINGS)
        }
        PROJECTS[pid] = proj
        save_projects()
        asyncio.create_task(run_transcription(pid, path))
        created.append(proj)
    return created


@app.get("/api/projects")
async def get_projects(request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    return [p for p in PROJECTS.values() if p.get("owner") == user["username"]]


@app.get("/api/projects/{project_id}")
async def get_project(project_id: str, request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404)
    return PROJECTS[project_id]


@app.post("/api/projects/{project_id}")
async def update_project(project_id: str, data: dict, request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404)
    if "markers" in data:
        PROJECTS[project_id]["markers"] = data["markers"]
    if "settings" in data:
        s = dict(DEFAULT_SETTINGS)
        s.update(data["settings"] or {})
        PROJECTS[project_id]["settings"] = s
    save_projects()
    return {"status": "ok"}


@app.delete("/api/projects/{project_id}")
async def delete_project(project_id: str, request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404)
    proj = PROJECTS[project_id]
    if proj.get("owner") != user["username"] and user["role"] not in (ROLE_SUPER, ROLE_ADMIN):
        raise HTTPException(status_code=403)
    for p in (proj.get("path"), os.path.join(OUTPUT_DIR, f"rendered_{project_id}.mp4")):
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except Exception:
            pass
    PROJECTS.pop(project_id, None)
    save_projects()
    return {"status": "ok"}


@app.post("/api/reanalyze/{project_id}")
async def reanalyze_project(project_id: str, request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404)
    path = PROJECTS[project_id]["path"]
    asyncio.create_task(run_transcription(project_id, path))
    return {"status": "processing"}


# ---------- Range-стриминг видео (важно для iPhone/Safari) ----------
def serve_file_range(path: str, request: Request, media_type: str = "video/mp4", download_name: Optional[str] = None):
    file_size = os.path.getsize(path)
    range_header = request.headers.get("Range")
    extra_headers = {}
    if download_name:
        extra_headers["Content-Disposition"] = f'attachment; filename="{download_name}"'

    if not range_header:
        return FileResponse(path, media_type=media_type, headers=extra_headers)

    m = re.match(r"bytes=(\d*)-(\d*)", range_header)
    if not m:
        return FileResponse(path, media_type=media_type, headers=extra_headers)
    start_s, end_s = m.groups()
    if start_s == "":
        start = max(0, file_size - int(end_s))
        end = file_size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else file_size - 1
    end = min(end, file_size - 1)
    if start > end:
        raise HTTPException(status_code=416)

    length = end - start + 1

    def iterfile():
        with open(path, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
        **extra_headers
    }
    return StreamingResponse(iterfile(), status_code=206, headers=headers, media_type=media_type)


@app.get("/api/video/{project_id}")
async def get_video_file(project_id: str, request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404)
    return serve_file_range(PROJECTS[project_id]["path"], request)


# ---------- Рендер аудио (чанками, чтобы не жрать RAM) ----------
def process_wav_chunked(in_wav: str, out_wav: str, markers: list, freq: float, vol: float, pad: float, pulse_hz: float = 0.0):
    with wave.open(in_wav, "rb") as wf:
        fr = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        nframes = wf.getnframes()
        with wave.open(out_wav, "wb") as out:
            out.setnchannels(nch)
            out.setsampwidth(sw)
            out.setframerate(fr)
            chunk_frames = fr * 2
            pos = 0
            while pos < nframes:
                read_n = min(chunk_frames, nframes - pos)
                raw = wf.readframes(read_n)
                if not raw:
                    break
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                if nch == 2:
                    arr = arr.reshape(-1, 2)
                else:
                    arr = arr.reshape(-1, 1)

                t_start = pos / fr
                t_end = (pos + read_n) / fr
                t_arr = np.arange(pos, pos + read_n) / fr

                # Генерация пика
                sine = np.sin(2 * np.pi * freq * t_arr)
                if pulse_hz and pulse_hz > 0.1:
                    # Пульсирующий пик (прерывистый сигнал со скоростью pulse_hz)
                    gate = (np.sin(2 * np.pi * pulse_hz * t_arr) > -0.15).astype(np.float32)
                    sine = sine * gate
                sine_int = (vol * 32767 * sine).astype(np.int16)

                if nch == 2:
                    beep = np.column_stack((sine_int, sine_int)).astype(np.float32)
                else:
                    beep = sine_int.astype(np.float32).reshape(-1, 1)

                for mk in markers:
                    ms = max(t_start, mk["start"] - pad)
                    me = min(t_end, mk["end"] + pad)
                    if me <= ms:
                        continue
                    i0 = max(0, int((ms - t_start) * fr))
                    i1 = min(read_n, int((me - t_start) * fr))
                    if i1 <= i0:
                        continue
                    if mk.get("mode") == "mute":
                        arr[i0:i1, :] = 0
                    else:
                        arr[i0:i1, :] = beep[i0:i1, :]

                out.writeframes(arr.astype(np.int16).tobytes())
                pos += read_n


def render_to_file(project_id: str, progress_cb=None) -> str:
    proj = PROJECTS[project_id]
    in_video = proj["path"]
    settings = proj.get("settings") or dict(DEFAULT_SETTINGS)
    freq = float(settings.get("freq", 1000))
    pulse_hz = float(settings.get("pulse_hz", 0))
    vol = float(settings.get("volume", 0.35))
    pad = float(settings.get("pad", 0.06))

    out_video = os.path.join(OUTPUT_DIR, f"rendered_{project_id}.mp4")
    temp_orig = os.path.join(OUTPUT_DIR, f"{project_id}_orig.wav")
    temp_proc = os.path.join(OUTPUT_DIR, f"{project_id}_proc.wav")

    def report(p):
        if progress_cb:
            try:
                progress_cb(int(p))
            except Exception:
                pass

    report(5)
    subprocess.run(
        ["ffmpeg", "-y", "-threads", "2", "-i", in_video,
         "-vn", "-acodec", "pcm_s16le", "-ac", "2", "-ar", "44100", temp_orig],
        capture_output=True
    )
    report(20)

    process_wav_chunked(temp_orig, temp_proc, proj["markers"], freq, vol, pad, pulse_hz)
    report(50)

    subprocess.run(
        ["ffmpeg", "-y", "-threads", "2", "-i", in_video, "-i", temp_proc,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-c:a", "aac", "-b:a", "192k",
         "-map", "0:v:0", "-map", "1:a:0",
         "-movflags", "+faststart", out_video],
        capture_output=True
    )
    report(90)

    for tmp in (temp_orig, temp_proc):
        try:
            os.remove(tmp)
        except Exception:
            pass

    report(100)
    
    return out_video
    
   @app.get("/api/progress/{project_id}")
async def get_progress(project_id: str):
    return {"progress": RENDER_PROGRESS.get(project_id, 0)}
 
@app.post("/api/preview/{project_id}")
async def preview_video(project_id: str, request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404)

    RENDER_PROGRESS[project_id] = 0

    def cb(p):
        RENDER_PROGRESS[project_id] = p

    out_video = await asyncio.to_thread(render_to_file, project_id, cb)
    token = request.query_params.get("token") or ""
    return {
        "status": "ok",
        "url": f"/api/rendered/{project_id}?t={int(datetime.utcnow().timestamp())}&token={token}"
    }

@app.post("/api/render/{project_id}")
async def render_video(project_id: str, request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404)

    RENDER_PROGRESS[project_id] = 0

    def cb(p):
        RENDER_PROGRESS[project_id] = p

    await asyncio.to_thread(render_to_file, project_id, cb)
    proj = PROJECTS[project_id]
    token = request.query_params.get("token") or ""
    return {
        "status": "ok",
        "url": f"/api/rendered/{project_id}?download=1&t={int(datetime.utcnow().timestamp())}&token={token}",
        "filename": f"censored_{proj['filename']}"
    }


@app.get("/api/rendered/{project_id}")
async def get_rendered_video(project_id: str, request: Request, download: int = 0):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404)
    out_video = os.path.join(OUTPUT_DIR, f"rendered_{project_id}.mp4")
    if not os.path.exists(out_video):
        out_video = await asyncio.to_thread(render_to_file, project_id)
    proj = PROJECTS[project_id]
    dl_name = f"censored_{proj['filename']}" if download else None
    return serve_file_range(out_video, request, media_type="video/mp4", download_name=dl_name)


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("APP_PORT") or os.environ.get("PORT") or 8000)
    uvicorn.run(app, host="0.0.0.0", port=port)
