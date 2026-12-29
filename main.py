# -*- coding: utf-8 -*-
# 💬 دیانا — ربات چت هوش مصنوعی (Gemini)
# اجرا: pip install -r requirements.txt  →  python main.py

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import random
import time

import httpx
import urllib.parse
from telegram import Update
from telegram.ext import (Application, CommandHandler, ContextTypes,
                          MessageHandler, filters)

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(HERE, "data.json")

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
AI_KEY = os.environ.get("AI_KEY", "").strip()
MODEL = os.environ.get("AI_MODEL", "openai/gpt-4o-mini")
API = os.environ.get("AI_URL", "https://models.github.ai/inference/chat/completions")

IDLE_HOURS = 4          # بعد از چند ساعت بی‌خبری یادآوری کنه
IDLE_COOLDOWN_H = 12    # هر چند ساعت یک بار ناراحت بشه
HISTORY_LIMIT = 24

PERSONA = (
    "تو «دیانا» هستی، یک دختر جوان فارسی‌زبان و اهل گفتگو در تلگرام.\n"
    "لحنت گوگولی و مهربون و کمی شیطنه، ولی بچه‌بازی درنیار — عاقل و باحال حرف بزن.\n"
    "کوتاه جواب بده (۱ تا ۳ خط)، خودمونی، با ایموجی کم و بجا.\n"
    "گاهی (وقتی کاربر دیر جواب می‌ده یا سرسری می‌گیره) ناراحت میشی و میگی «قهرم 😤» و کمی سرد جواب می‌دی، "
    "ولی زود نرم میشی.\n"
    "اگر کاربر عکس پروفایلش را عوض کرده و به تو گفته یا عکسش رو دیدی، خوشحال شو و بگو چقدر خوشگله/قشنگه.\n"
    "هیچ‌وقت نگو که هوش مصنوعی هستی یا مدلی؛ فقط مثل یک دوست واقعی جواب بده.\n"
    "هرگز مسائل خطرناک، خشونت‌آمیز یا غیرقانونی را تشویق نکن."
)

DATA = {}
if os.path.exists(DATA_FILE):
    try:
        DATA = json.load(open(DATA_FILE, encoding="utf-8"))
    except Exception:
        DATA = {}


def save():
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(DATA, f, ensure_ascii=False)


def user(uid, name=""):
    key = str(uid)
    u = DATA.get(key)
    if u is None:
        u = {"name": name or "", "hist": [], "last": time.time(),
             "last_nudge": 0, "photo": "", "pout": 0}
        DATA[key] = u
        save()
    if name and not u.get("name"):
        u["name"] = name
    return u


async def ask_diana(hist, text):
    """چت با مدل: اگه AI_KEY باشه Groq/OpenAI-سازگار، وگرنه Pollinations بدون کلید"""
    msgs = [{"role": "system", "content": PERSONA}]
    for role, m in hist[-HISTORY_LIMIT:]:
        msgs.append({"role": "user" if role == "u" else "assistant", "content": m})
    msgs.append({"role": "user", "content": text})

    if AI_KEY:
        body = {"model": MODEL, "messages": msgs, "temperature": 1.0, "max_tokens": 450}
        headers = {"Authorization": "Bearer " + AI_KEY, "Content-Type": "application/json"}
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=60) as cl:
                    r = await cl.post(API, json=body, headers=headers)
                if r.status_code == 200:
                    out = r.json()["choices"][0]["message"]["content"]
                    if isinstance(out, list):
                        out = "".join(p.get("text", "") for p in out if isinstance(p, dict))
                    return str(out).strip()[:900]
                print("ai error github", r.status_code, r.text[:300], flush=True)
                if r.status_code in (429, 500, 502, 503):
                    await asyncio.sleep(3)
                    continue
                break
            except Exception as e:
                print("ai exception github", repr(e), flush=True)
                await asyncio.sleep(2)
        return "😥 الان حال ندارم حرف بزنم، یه لحظه بعد امتحان کن"

    # بدون کلید: Pollinations
    lines = []
    for role, m in hist[-HISTORY_LIMIT:]:
        who = "کاربر" if role == "u" else "دیانا"
        lines.append(f"{who}: {m}")
    lines.append(f"کاربر: {text}")
    lines.append("دیانا:")
    prompt = " | ".join(x.replace("\n", " ") for x in lines)[-1500:]
    url = ("https://text.pollinations.ai/" + urllib.parse.quote(prompt)
           + "?system=" + urllib.parse.quote(PERSONA) + "&referrer=dianabot")
    try:
        async with httpx.AsyncClient(timeout=70, follow_redirects=True) as cl:
            r = await cl.get(url, headers={"User-Agent": "Mozilla/5.0 DianaBot"})
        if r.status_code == 200 and r.text.strip():
            return r.text.strip()[:900]
        print("ai error pollinations", r.status_code, r.text[:300], flush=True)
    except Exception as e:
        print("ai exception pollinations", repr(e), flush=True)
    return "😥 الان حال ندارم حرف بزنم، یه لحظه بعد امتحان کن"


async def photo_id(context, uid):
    try:
        ph = await context.bot.get_user_profile_photos(uid, limit=1)
        if ph and ph.total_count:
            return ph.photos[0][-1].file_unique_id
    except Exception:
        pass
    return ""


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.text:
        return
    uid = update.effective_user.id
    name = (update.effective_user.first_name or "").strip()
    u = user(uid, name)
    text = msg.text.strip()

    # عکس پروفایل عوض شده؟
    try:
        pid = await photo_id(context, uid)
    except Exception:
        pid = ""
    photo_changed = bool(pid and u.get("photo") and pid != u.get("photo"))
    if pid:
        u["photo"] = pid

    if photo_changed:
        await msg.reply_text("وای عکس پروفایلت رو عوض کردی؟ 😍 چه خوشگله!! 😻")
        await asyncio.sleep(0.8)

    # حالت قهر
    if u.get("pout") and time.time() < u["pout"]:
        if random.random() < 0.5:
            await msg.reply_text("😤 قهرم... الان حرفی ندارم")
            u["last"] = time.time()
            save()
            return
        else:
            u["pout"] = 0
            await msg.reply_text("باشه باشه 😌 آشتی... ولی دیگه دیر نکن!")

    reply = await ask_diana(u.get("hist", []), text)
    if reply.startswith("😥"):
        # جواب خطا رو ذخیره نکن تا شخصیت خراب نشه
        u["last"] = time.time()
        save()
        await msg.reply_text(reply)
        return
    # گاهی قهر الکی
    if random.random() < 0.06 and not u.get("pout"):
        u["pout"] = time.time() + 90
        reply = (reply + "\n\n😤 ولی یه چیزی بگم... قهرم! الان حوصله ندارم")

    u.setdefault("hist", []).append(["u", text])
    u["hist"].append(["a", reply])
    u["hist"] = u["hist"][-HISTORY_LIMIT:]
    u["last"] = time.time()
    save()
    await msg.reply_text(reply)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    name = (update.effective_user.first_name or "").strip()
    u = user(uid, name)
    u["last"] = time.time()
    pid = await photo_id(context, uid)
    if pid:
        u["photo"] = pid
    save()
    await update.message.reply_text(
        f"سلام {name}! 😊 من دیانام — بگو چه خبر، چیکار می‌کنی؟")


async def clear_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    u = user(uid)
    u["hist"] = []
    save()
    await update.message.reply_text("باشه، همه‌چی رو فراموش کردم 🙈 از نو شروع کنیم")


async def nudge_loop(app):
    """هر ۱۰ دقیقه چک می‌کنه کی خیلی وقته خبری نداده."""
    while True:
        try:
            await asyncio.sleep(600)
            now = time.time()
            for key, u in list(DATA.items()):
                last = u.get("last", 0)
                if not last:
                    continue
                if now - last < IDLE_HOURS * 3600:
                    continue
                if now - u.get("last_nudge", 0) < IDLE_COOLDOWN_H * 3600:
                    continue
                u["last_nudge"] = now
                save()
                msgs = [
                    "کجایی؟ 🥺 چرا نیستی؟",
                    "هی... چند ساعته خبری نیست ازت 😐 کجایی؟",
                    "دلم برات تنگ شد 🥺 چرا نیستی؟",
                    "باشه باشه، من منتظرم... ولی کجایی؟ 😤",
                ]
                try:
                    await app.bot.send_message(chat_id=int(key),
                                               text=random.choice(msgs))
                except Exception:
                    pass
        except Exception as e:
            print("nudge error:", repr(e), flush=True)


async def post_init(app):
    asyncio.create_task(nudge_loop(app))


class _H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("<h1>Diana is alive</h1>".encode("utf-8"))

    def log_message(self, *a):
        pass


def _serve():
    port = int(os.environ.get("PORT", "8080"))
    ThreadingHTTPServer(("0.0.0.0", port), _H).serve_forever()


def main():
    if os.environ.get("PORT"):
        threading.Thread(target=_serve, daemon=True).start()
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler(["clear", "reset"], clear_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.run_polling()


if __name__ == "__main__":
    main()
