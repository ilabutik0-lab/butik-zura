# -*- coding: utf-8 -*-
import os
import re
import sqlite3
import uuid
import wave
import subprocess
import shutil
import asyncio
from datetime import datetime, timedelta
from typing import List, Optional

import numpy as np
from fastapi import FastAPI, Request, Form, File, UploadFile, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, StreamingResponse
import jwt
from faster_whisper import WhisperModel

SECRET_KEY = "preispodnya_butik_secret_jwt_2026"
ALGORITHM = "HS256"
DB_PATH = "studio_users.db"
UPLOAD_DIR = "web_uploads"
OUTPUT_DIR = "web_outputs"

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

ROLE_SUPER = "superadmin"
ROLE_ADMIN = "admin"
ROLE_1H = "user_1h"
ROLE_24H = "user_24h"
ROLE_DURATIONS = {ROLE_1H: 1, ROLE_24H: 24}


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

# ================= РУССКИЕ МАТЫ =================
BAD_ROOTS = [
    "хуй","хуе","хуя","хуи","хул","хуем","хуйн","хуесо","хуев","ахуе","охуе","поху",
    "пизд","пезд","пизж","пзд","пизда","пизде","пиздо","пизди","пиздюк","пизден",
    "ебат","ебан","ебал","ебл","ебу","ебн","ебо","уеб","заеб","наеб","выеб","проеб",
    "подъеб","доеб","разъе","отъеб","съеб","перееб","ибат","ибан","ёбан","ёбат","ебись","ебло",
    "бляд","блят","бляц","блядс","бляди","блядь","блять",
    "мудак","мудил","гондон","гандон","пидор","пидар","педор","педар","пидорас",
    "залуп","мандо","манда","манде","долбое","долбоя","шлюх","ебуч",
    "хер","херн","херов","херня","нахер","нахрен",
    "суч","сучк","сучка","сучон","сучонок",
    "мраз","мразь","тварь","твар","козел","козёл","козлина",
    "ублюд","ублюдок","выбляд","выблядок",
    "манд","мандюк",
    "жоп","жопа","жопой","жопу",
    "еблан","ебла","ебланище",
    "хуесос","хуесосина","пидрил","пидрила","пидрило",
    "блядина","блядины","блядский","блядская","блядское",
    "пиздеж","пиздёж","пиздатый","пиздатая","пиздатое",
    "хуевый","хуёвый","хуевая","хуёвая","хуевое","хуёвое",
    "ебучий","ёбучий","ебучая","ёбучая","ебучее","ёбучее",
    "залупа","залупой","залупу",
    "долбоеб","долбоёб","долбоебы",
    "ебанутый","ебанутая","ебанутое",
    "мудацкий","мудацкая",
    "пидорский","пидорская",
    "сучий","сучья","сучье",
    "мрази","мразей",
    "твари","тварей",
    "ублюдки","ублюдков",
    "гандонов",
    "шлюхи","шлюхой",
    "жопе",
    "мандавошка","мандавошк"
]

EXACT_BAD_WORDS = {
    "бля","бл","сука","сук","сучка","нах","пох","хер","хера",
    "даун","дебил","дурак","идиот","кретин"
}

SAFE_WORDS = {
    "хрен","хрена","хреново","блин","капец","пипец",
    "фиг","фига","нафиг","пофиг"
}

BAD_SKELETONS = [
    "пзд","пздец","пздц","пзда","пздт",
    "нхй","нхуй",
    "хй","хуй","хуя","хуе",
    "бл","бля","блят","блять","блдь",
    "еб","ебат","ебал","ебан","ебн",
    "муд","мдк","мдак",
    "гнд","ганд",
    "пдр","пдар","пидр",
    "суч","сучк","сучка",
    "мнд","манд",
    "жп","жоп",
    "ебл","еблан",
    "блд","блдн","блдск",
    "пзж","пздн",
    "хув","хв",
    "ебч","ебнт",
    "длб","длбб",
    "мдц",
    "пдрск",
    "сч","счй",
    "мрз","мрзй",
    "твр","тврй",
    "блдк","блдв",
    "гндн",
    "шлх",
    "жпй",
    "мндвшк"
]

PROMPT = (
    "Разговорная речь со стрима, эмоции, маты, ненормативная лексика. "
    "Часто звучат слова: блядь, блять, бля, сука, сучка, пиздец, пизда, пиздабол, "
    "нахуй, хуй, хуя, хуевый, охуел, похуй, ахуеть, ебать, ебанный, ебал, заебал, "
    "мудак, пидор, пидорас, гандон, долбоеб, хуесос, пидрила, ублюдок, выблядок, "
    "мразь, шлюха, мандюк, жопа, нахер, сучонок."
)

CORRECTIONS = {
    "песдец": "пиздец", "пиздец": "пиздец", "пздец": "пиздец", "пизде": "пиздец",
    "нахй": "нахуй", "наху": "нахуй", "нахуй": "нахуй",
    "хуй": "хуй", "хуя": "хуя", "хуе": "хуе",
    "блят": "блять", "блядь": "блядь", "блдь": "блядь",
    "ебан": "ебаный", "ебанный": "ебаный", "ебал": "ебал", "еблан": "еблан",
    "сука": "сука", "сучка": "сучка", "мудак": "мудак", "мдк": "мудак",
    "гандон": "гандон", "гондон": "гандон",
    "пидор": "пидор", "пидар": "пидор", "пдар": "пидор", "пдр": "пидор",
    "хуесос": "хуесос", "пидрила": "пидрила",
    "ублюдок": "ублюдок", "выблядок": "выблядок", "мразь": "мразь",
    "шлюха": "шлюха", "жопа": "жопа", "манда": "манда", "мандюк": "мандюк",
    "сучонок": "сучонок", "нахер": "нахер", "похуй": "похуй",
    "охуел": "охуел", "ахуеть": "ахуеть", "заебал": "заебал",
}


def correct_text(word: str) -> str:
    w = re.sub(r"[^а-яёa-z]", "", word.lower()).replace("ё", "е")
    return CORRECTIONS.get(w, word)


def is_bad(txt: str) -> bool:
    if "*" in txt:
        return True
    c = re.sub(r"[^а-яёa-z]", "", txt.lower()).replace("ё", "е")
    if not c or c in SAFE_WORDS:
        return False
    if c in EXACT_BAD_WORDS:
        return True
    if any(r in c for r in BAD_ROOTS):
        return True
    skeleton = re.sub(r"[аеёиоуыэюя]", "", c)
    if any(sk in skeleton for sk in BAD_SKELETONS):
        return True
    return False


WHISPER_MODEL_NAME = os.environ.get("WHISPER_MODEL", "medium")
print(f"🧠 Загрузка faster-whisper ({WHISPER_MODEL_NAME})...")
try:
    whisper_model = WhisperModel(WHISPER_MODEL_NAME, device="cpu", compute_type="int8")
    print("✅ Модель загружена")
except Exception as e:
    print("⚠️ Ошибка загрузки, пробуем small:", e)
    whisper_model = WhisperModel("small", device="cpu", compute_type="int8")
    print("✅ Загружена small")

app = FastAPI(title="ПРЕИСПОДНЯ BUTIK")


def create_token(data: dict) -> str:
    t = data.copy()
    t.update({"exp": datetime.utcnow() + timedelta(days=7)})
    return jwt.encode(t, SECRET_KEY, algorithm=ALGORITHM)


def _decode_token(token: str) -> Optional[dict]:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except Exception:
        return None


def _validate_user(payload: Optional[dict]) -> Optional[dict]:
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
    return _validate_user(_decode_token(token))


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


PROJECTS = {}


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


# ================= ИИ-АНАЛИЗ ГОЛОСА =================
def detect_loud_segments(wav_path: str, threshold_db: float = -14.0) -> list:
    with wave.open(wav_path, "rb") as wf:
        fr = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if sw != 2:
        return []
    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    if nch == 2:
        arr = arr.reshape(-1, 2).mean(axis=1)
    win = max(1, int(fr * 0.5))
    step = win
    segments = []
    for i in range(0, len(arr) - win, step):
        chunk = arr[i:i + win]
        rms = np.sqrt(np.mean(chunk ** 2))
        db = 20 * np.log10(max(rms, 1e-6) / 32768.0)
        if db > threshold_db:
            segments.append((i / fr, (i + win) / fr, db))
    merged = []
    for s, e, db in segments:
        if merged and s - merged[-1][1] < 0.7:
            merged[-1] = (merged[-1][0], e, max(merged[-1][2], db))
        else:
            merged.append((s, e, db))
    return merged


def transcribe_sync(file_path: str) -> list:
    temp = os.path.join(UPLOAD_DIR, f"{uuid.uuid4()}_16k.wav")
    subprocess.run(
        ["ffmpeg", "-y", "-threads", "2", "-i", file_path,
         "-vn", "-acodec", "pcm_s16le", "-ac", "1", "-ar", "16000", temp],
        capture_output=True
    )

    segments, info = whisper_model.transcribe(
        temp,
        language="ru",
        word_timestamps=True,
        initial_prompt=PROMPT,
        vad_filter=False,
        beam_size=5,
        condition_on_previous_text=False,
        no_speech_threshold=0.6,
        log_prob_threshold=-1.0,
        compression_ratio_threshold=2.4
    )

    raw_markers = []

    def add_raw(word_text: str, start: float, end: float):
        word_text = correct_text(word_text)
        if end - start < 0.25:
            end = start + 0.25
        raw_markers.append({
            "word": word_text.strip(),
            "start": float(start),
            "end": float(end),
            "mode": "beep",
            "source": "auto"
        })

    for seg in segments:
        words = getattr(seg, "words", None) or []
        for w in words:
            word_text = getattr(w, "word", "") or ""
            if is_bad(word_text):
                add_raw(
                    word_text,
                    float(getattr(w, "start", seg.start)),
                    float(getattr(w, "end", seg.end))
                )

        seg_text = getattr(seg, "text", "") or ""
        for token in re.findall(r"[А-Яа-яЁёA-Za-z]+", seg_text):
            if is_bad(token):
                add_raw(token, float(seg.start), float(seg.end))

    merged = []
    for m in sorted(raw_markers, key=lambda x: x["start"]):
        if merged and m["start"] - merged[-1]["end"] < 1.2 and m["word"].lower() == merged[-1]["word"].lower():
            merged[-1]["end"] = max(merged[-1]["end"], m["end"])
        else:
            merged.append(m)

    try:
        loud = detect_loud_segments(temp, threshold_db=-14.0)
    except Exception:
        loud = []

    for s, e, db in loud:
        if any(not (e < m["start"] or s > m["end"]) for m in merged):
            continue
        if e - s < 0.3:
            continue
        merged.append({
            "word": "подозрительно",
            "start": float(s),
            "end": float(e),
            "mode": "beep",
            "source": "suspicious"
        })

    try:
        os.remove(temp)
    except Exception:
        pass
    return merged


async def run_transcription(project_id: str, path: str):
    try:
        markers = await asyncio.to_thread(transcribe_sync, path)
        if project_id in PROJECTS:
            PROJECTS[project_id]["markers"] = markers
            PROJECTS[project_id]["status"] = "ready"
    except Exception as e:
        print("Ошибка транскрибации:", e)
        if project_id in PROJECTS:
            PROJECTS[project_id]["status"] = "error"
            PROJECTS[project_id]["error"] = str(e)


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
            "settings": {"freq": 1000, "volume": 0.35, "pad": 0.06}
        }
        PROJECTS[pid] = proj
        asyncio.create_task(run_transcription(pid, path))
        created.append(proj)
    return created


@app.get("/api/projects")
async def get_projects(request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    return [p for p in PROJECTS.values() if p["owner"] == user["username"]]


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
        PROJECTS[project_id]["settings"] = data["settings"]
    return {"status": "ok"}


def serve_file_range(path: str, request: Request):
    file_size = os.path.getsize(path)
    range_header = request.headers.get("Range")
    media_type = "video/mp4"
    if not range_header:
        return FileResponse(path, media_type=media_type)

    m = re.match(r"bytes=(\d*)-(\d*)", range_header)
    if not m:
        return FileResponse(path, media_type=media_type)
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


def process_wav_chunked(in_wav: str, out_wav: str, markers: list, freq: float, vol: float, pad: float):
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
                sine = (vol * 32767 * np.sin(2 * np.pi * freq * t_arr)).astype(np.int16)
                if nch == 2:
                    beep = np.column_stack((sine, sine)).astype(np.float32)
                else:
                    beep = sine.astype(np.float32).reshape(-1, 1)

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


def render_to_file(project_id: str) -> str:
    proj = PROJECTS[project_id]
    in_video = proj["path"]
    settings = proj.get("settings") or {"freq": 1000, "volume": 0.35, "pad": 0.06}
    freq = float(settings.get("freq", 1000))
    vol = float(settings.get("volume", 0.35))
    pad = float(settings.get("pad", 0.06))

    out_video = os.path.join(OUTPUT_DIR, f"final_{project_id}.mp4")
    temp_orig = os.path.join(OUTPUT_DIR, f"{project_id}_orig.wav")
    temp_proc = os.path.join(OUTPUT_DIR, f"{project_id}_proc.wav")

    subprocess.run(
        ["ffmpeg", "-y", "-threads", "2", "-i", in_video,
         "-vn", "-acodec", "pcm_s16le", "-ac", "2", "-ar", "44100", temp_orig],
        capture_output=True
    )
    process_wav_chunked(temp_orig, temp_proc, proj["markers"], freq, vol, pad)
    subprocess.run(
        ["ffmpeg", "-y", "-threads", "2", "-i", in_video, "-i", temp_proc,
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
         "-map", "0:v:0", "-map", "1:a:0", out_video],
        capture_output=True
    )
    try:
        os.remove(temp_orig)
        os.remove(temp_proc)
    except Exception:
        pass
    return out_video


@app.post("/api/render/{project_id}")
async def render_video(project_id: str, request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404)
    out_video = await asyncio.to_thread(render_to_file, project_id)
    proj = PROJECTS[project_id]
    return FileResponse(out_video, media_type="video/mp4", filename=f"censored_{proj['filename']}")


@app.post("/api/preview/{project_id}")
async def preview_video(project_id: str, request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401)
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404)
    out_video = await asyncio.to_thread(render_to_file, project_id)
    return FileResponse(out_video, media_type="video/mp4")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
