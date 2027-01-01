import os
import sqlite3
import threading
import time
from datetime import datetime
import pytz
import telebot
from telebot import types
import schedule
import yt_dlp

TOKEN = os.getenv("BOT_TOKEN", "9235451011:AAEb8gRNNCn5pePlPJnMx4i1sBCFZS60yK8")
ADMIN_ID = int(os.getenv("ADMIN_ID", "6850090983"))
PLAYLIST_URL = "https://youtube.com/playlist?list=PLtiV9MPnLtWeMiM050N4_SEGMxCVrrAd8&si=aGMqD5QDG5Ltn45m"
TZ = pytz.timezone("Asia/Yangon")

bot = telebot.TeleBot(TOKEN, parse_mode="HTML")

conn = sqlite3.connect("jp_study_bot.db", check_same_thread=False)
cur = conn.cursor()

cur.execute("""
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    student_id TEXT UNIQUE,
    full_name TEXT,
    day_index INTEGER DEFAULT 0,
    completed_playlist INTEGER DEFAULT 0,
    pending_handwriting INTEGER DEFAULT 0,
    quiz_index INTEGER DEFAULT 0,
    quiz_score INTEGER DEFAULT 0,
    quiz_total INTEGER DEFAULT 0,
    quiz_mode TEXT DEFAULT NULL,
    last_quiz_day INTEGER DEFAULT 0,
    created_at TEXT
)
""")

cur.execute("""
CREATE TABLE IF NOT EXISTS playlist_videos (
    idx INTEGER PRIMARY KEY,
    video_id TEXT,
    title TEXT,
    url TEXT
)
""")

cur.execute("""
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    student_id TEXT,
    day_index INTEGER,
    photo_file_id TEXT,
    status TEXT DEFAULT 'pending',
    created_at TEXT
)
""")
conn.commit()

# DB schema migration safety
cur.execute("PRAGMA table_info(users)")
existing_cols = {row[1] for row in cur.fetchall()}
if "last_quiz_day" not in existing_cols:
    cur.execute("ALTER TABLE users ADD COLUMN last_quiz_day INTEGER DEFAULT 0")
    conn.commit()

KANA_BASICS = [
    ("あ (a)", "အာ", "အခြေခံသရ - ပါးစပ်ကို ပုံမှန်ဖွင့်ပြီး အသံထွက်ပါ"),
    ("い (i)", "အီ", "အခြေခံသရ - နှုတ်ခမ်းကို အနည်းငယ်ဆွဲပြီး အသံထွက်ပါ"),
    ("う (u)", "အူ", "အခြေခံသရ - နှုတ်ခမ်းကို အနည်းငယ်စုပါ"),
    ("え (e)", "အေ", "အခြေခံသရ - အေ သံထွက်ပါ"),
    ("お (o)", "အို", "အခြေခံသရ - အို သံထွက်ပါ"),
]

MCQ_BANK = [
    {
        "q": "ဂျပန်အခြေခံသရ 'あ' ရဲ့ အသံထွက်က ဘာလဲ?",
        "options": ["a (အာ)", "i (အီ)", "u (အူ)", "o (အို)"],
        "answer": 0
    },
    {
        "q": "'い' ကို ဘယ်လိုအသံထွက်လဲ?",
        "options": ["e (အေ)", "i (အီ)", "a (အာ)", "o (အို)"],
        "answer": 1
    },
    {
        "q": "'う' ရေးတဲ့အခါ ဘာကို သတိထားရမလဲ?",
        "options": ["နှုတ်ခမ်းကို ဝိုင်းလွန်းမစုရ", "စက်လုံးအရင်ဆွဲရ", "အစက် ၃ စက်ထည့်ရ", "ဘယ်ဘက်ကနေ ညာကိုဆွဲရ"],
        "answer": 0
    },
    {
        "q": "'え' ရဲ့ Romaji က ဘာလဲ?",
        "options": ["o", "ka", "e", "sa"],
        "answer": 2
    },
    {
        "q": "'お' ကို ဘယ်လိုဖတ်လဲ?",
        "options": ["o (အို)", "u (အူ)", "i (အီ)", "n (အန်)"],
        "answer": 0
    },
    {
        "q": "Hiragana မှာ stroke order မှန်ကန်ဖို့ ဘာကြောင့် အရေးကြီးလဲ?",
        "options": ["ပုံပန်းသဏ္ဌာန်နဲ့ ဟန်ချက်ညီဖို့", "စာလုံးအရေအတွက် လျော့ဖို့", "ဖတ်ရုံသက်သက်မို့ မလိုပါ", "Kanji ဖြစ်သွားဖို့"],
        "answer": 0
    }
]

def sync_playlist():
    ydl_opts = {"extract_flat": True, "quiet": True, "no_warnings": True}
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(PLAYLIST_URL, download=False)
            entries = info.get("entries") or []
            rows = []
            idx = 1
            for e in entries:
                vid = e.get("id")
                title = e.get("title") or f"Lesson {idx}"
                if vid:
                    url = f"https://www.youtube.com/watch?v={vid}"
                    rows.append((idx, vid, title, url))
                    idx += 1
            if rows:
                cur.execute("DELETE FROM playlist_videos")
                cur.executemany(
                    "INSERT INTO playlist_videos (idx, video_id, title, url) VALUES (?, ?, ?, ?)",
                    rows
                )
                conn.commit()
            return len(rows)
    except Exception as ex:
        print("Playlist sync error:", ex)
        return 0

def get_video_count():
    cur.execute("SELECT COUNT(*) FROM playlist_videos")
    return cur.fetchone()[0]

def get_video(idx):
    cur.execute("SELECT idx, title, url FROM playlist_videos WHERE idx = ?", (idx,))
    return cur.fetchone()

def generate_student_id(user_id):
    return f"JP27-{user_id % 100000:05d}"

def ensure_user(message):
    uid = message.from_user.id
    name = message.from_user.first_name or "Student"
    cur.execute("SELECT user_id, student_id FROM users WHERE user_id = ?", (uid,))
    row = cur.fetchone()
    if not row:
        sid = generate_student_id(uid)
        now = datetime.now(TZ).isoformat()
        cur.execute("""
            INSERT INTO users (user_id, student_id, full_name, created_at)
            VALUES (?, ?, ?, ?)
        """, (uid, sid, name, now))
        conn.commit()
        return sid
    return row[1]

def main_menu():
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add(
        types.KeyboardButton("🌸 ယနေ့ သင်ခန်းစာ"),
        types.KeyboardButton("✍️ လက်ရေးပုံ ပို့မယ်"),
        types.KeyboardButton("📝 Quiz / Task ဖြေမယ်"),
        types.KeyboardButton("🪪 ငါ့ ID & Progress")
    )
    return kb

def send_daily_lesson(user_id, manual=False):
    cur.execute("""
        SELECT student_id, day_index, completed_playlist, last_quiz_day
        FROM users WHERE user_id = ?
    """, (user_id,))
    row = cur.fetchone()
    if not row:
        return
    sid, day_idx, completed, last_quiz_day = row
    total_videos = get_video_count()
    if total_videos == 0:
        sync_playlist()
        total_videos = get_video_count()

    if day_idx > 0 and day_idx % 6 == 0 and last_quiz_day != day_idx and not manual:
        cur.execute("UPDATE users SET last_quiz_day = ? WHERE user_id = ?", (day_idx, user_id))
        conn.commit()
        start_quiz(user_id, mode="weekly")
        return

    next_day = day_idx + 1

    if total_videos > 0 and next_day > total_videos:
        cur.execute("UPDATE users SET completed_playlist = 1 WHERE user_id = ?", (user_id,))
        conn.commit()
        start_quiz(user_id, mode="final")
        return

    kana = KANA_BASICS[(next_day - 1) % len(KANA_BASICS)]
    vid = get_video(next_day)

    cur.execute("UPDATE users SET day_index = ?, pending_handwriting = 1 WHERE user_id = ?", (next_day, user_id))
    conn.commit()

    if vid:
        video_line = f"🎬 <b>Video ({next_day}/{total_videos}):</b> <a href='{vid[2]}'>{vid[1]}</a>"
    else:
        video_line = f"🎬 <b>Playlist:</b> <a href='{PLAYLIST_URL}'>YouTube Playlist ကို ဒီမှာကြည့်ပါ</a>"

    text = (
        f"✨ <b>စာလုပ်ချိန်ရောက်ပြီ! (Day {next_day})</b> ✨\n"
        f"🪪 ID: <code>{sid}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🇯🇵 <b>အခြေခံသရ:</b> {kana[0]} — <b>{kana[1]}</b>\n"
        f"💡 <i>{kana[2]}</i>\n\n"
        f"{video_line}\n\n"
        f"✍️ <b>လက်ရေးစစ်ဆေးချက်:</b>\n"
        f"အထက်ပါသရနဲ့ ဗီဒီယိုထဲက စာလုံးတွေကို စာရွက်ပေါ်မှာ ရေးပြီး "
        f"<b>✍️ လက်ရေးပုံ ပို့မယ်</b> ကိုနှိပ်၍ ဓာတ်ပုံပို့ပေးပါ။"
    )
    bot.send_message(user_id, text, reply_markup=main_menu(), disable_web_page_preview=False)

def start_quiz(user_id, mode="weekly"):
    limit = 6 if mode == "weekly" else len(MCQ_BANK)
    cur.execute("""
        UPDATE users
        SET quiz_mode = ?, quiz_index = 0, quiz_score = 0, quiz_total = ?
        WHERE user_id = ?
    """, (mode, limit, user_id))
    conn.commit()

    header = "📚 <b>၇ ရက်ပြည့် (၆ ရက်စာ) စာမေးပွဲ Quiz</b>" if mode == "weekly" else "🏆 <b>Playlist ပြီးဆုံးခြင်း Final Task</b>"
    bot.send_message(user_id, f"{header}\nရွေးချယ်စနစ် (MCQ) နဲ့ စတင်ပါပြီ!")
    send_mcq_question(user_id, 0)

def send_mcq_question(user_id, q_idx):
    q = MCQ_BANK[q_idx % len(MCQ_BANK)]
    kb = types.InlineKeyboardMarkup(row_width=1)
    for i, opt in enumerate(q["options"]):
        kb.add(types.InlineKeyboardButton(opt, callback_data=f"mcq|{q_idx}|{i}"))
    bot.send_message(user_id, f"❓ <b>မေးခွန်း {q_idx + 1}:</b>\n{q['q']}", reply_markup=kb)

@bot.callback_query_handler(func=lambda c: c.data.startswith("mcq|"))
def handle_mcq(call):
    _, q_idx_s, choice_s = call.data.split("|")
    q_idx = int(q_idx_s)
    choice = int(choice_s)
    uid = call.from_user.id

    q = MCQ_BANK[q_idx % len(MCQ_BANK)]
    correct = (choice == q["answer"])

    cur.execute("SELECT quiz_score, quiz_total, quiz_mode FROM users WHERE user_id = ?", (uid,))
    row = cur.fetchone()
    if not row:
        bot.answer_callback_query(call.id, "Session expired. /start နှိပ်ပါ။")
        return
    score, total, mode = row
    if correct:
        score += 1
        feedback = "✅ <b>မှန်ပါတယ်!</b> အရမ်းတော်တယ် 👏"
    else:
        right_text = q["options"][q["answer"]]
        feedback = f"❌ <b>မှားပါတယ်!</b> အဖြေမှန်က <b>{right_text}</b> ပါ။"

    next_q = q_idx + 1
    cur.execute("UPDATE users SET quiz_score = ?, quiz_index = ? WHERE user_id = ?", (score, next_q, uid))
    conn.commit()

    bot.edit_message_text(f"{call.message.text}\n\n{feedback}", call.message.chat.id, call.message.message_id)

    limit = total or (6 if mode == "weekly" else len(MCQ_BANK))
    if next_q < limit:
        send_mcq_question(uid, next_q)
    else:
        cur.execute("UPDATE users SET quiz_mode = NULL WHERE user_id = ?", (uid,))
        conn.commit()
        label = "၆ ရက်စာ Quiz" if mode == "weekly" else "Final Task"
        bot.send_message(
            uid,
            f"🎉 <b>{label} ပြီးပါပြီ!</b>\n"
            f"ရမှတ်: <b>{score} / {limit}</b>\n"
            f"ဆက်လက်ကြိုးစားပါနော် 💪",
            reply_markup=main_menu()
        )
    bot.answer_callback_query(call.id)

@bot.message_handler(commands=["start"])
def cmd_start(message):
    sid = ensure_user(message)
    if get_video_count() == 0:
        sync_playlist()
    bot.send_message(
        message.chat.id,
        f"🌸 <b>KanaFlow 2027 — ဂျပန်စာသင် Bot</b> 🌸\n"
        f"သင့် Student ID: <code>{sid}</code>\n\n"
        f"• နေ့စဉ် <b>ည 7:30 နာရီ</b> တိုင်း စသင်ဖို့ သတိပေးမယ်\n"
        f"• Playlist ထဲက ဗီဒီယို ၁ ရက် ၁ ပုဒ် ပို့မယ်\n"
        f"• ၇ ရက်ပြည့်တိုင်း ၆ ရက်စာ MCQ Quiz စစ်မယ်\n"
        f"• လက်ရေးပုံပို့ရင် Admin/သင့်ဆီ ပို့ပေးပြီး ID မှတ်တမ်းတင်မယ်",
        reply_markup=main_menu()
    )

@bot.message_handler(commands=["sync"])
def cmd_sync(message):
    if message.from_user.id != ADMIN_ID:
        return
    count = sync_playlist()
    bot.reply_to(message, f"Playlist synced: <b>{count}</b> videos.")

@bot.message_handler(func=lambda m: m.text == "🌸 ယနေ့ သင်ခန်းစာ")
def ui_lesson(message):
    ensure_user(message)
    send_daily_lesson(message.from_user.id, manual=True)

@bot.message_handler(func=lambda m: m.text == "✍️ လက်ရေးပုံ ပို့မယ်")
def ui_photo_prompt(message):
    sid = ensure_user(message)
    cur.execute("UPDATE users SET pending_handwriting = 1 WHERE user_id = ?", (message.from_user.id,))
    conn.commit()
    bot.send_message(
        message.chat.id,
        f"📸 <b>လက်ရေးပုံ ပို့ပါ</b> (ID: <code>{sid}</code>)\n"
        f"ရေးထားတဲ့ ဂျပန်စာရွက် ဓာတ်ပုံကို အခုပဲ ပို့လိုက်ပါ။"
    )

@bot.message_handler(content_types=["photo"])
def handle_photo(message):
    uid = message.from_user.id
    sid = ensure_user(message)
    cur.execute("SELECT day_index FROM users WHERE user_id = ?", (uid,))
    day_idx = cur.fetchone()[0]

    file_id = message.photo[-1].file_id
    now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")

    cur.execute("""
        INSERT INTO submissions (user_id, student_id, day_index, photo_file_id, created_at)
        VALUES (?, ?, ?, ?, ?)
    """, (uid, sid, day_idx, file_id, now))
    cur.execute("UPDATE users SET pending_handwriting = 0 WHERE user_id = ?", (uid,))
    conn.commit()

    caption = (
        f"✍️ <b>လက်ရေးပုံ လက်ခံရရှိပါပြီ!</b>\n"
        f"🪪 ID: <code>{sid}</code>\n"
        f"📅 Day: {day_idx} | 🕒 {now}"
    )
    bot.send_message(uid, f"{caption}\n\nသင့်ပုံကို မှတ်တမ်းတင်ပြီးပါပြီ ✅", reply_markup=main_menu())

    if ADMIN_ID and ADMIN_ID != uid:
        bot.send_photo(ADMIN_ID, file_id, caption=caption)
    else:
        bot.send_photo(uid, file_id, caption=f"[Copy] {caption}")

@bot.message_handler(func=lambda m: m.text == "📝 Quiz / Task ဖြေမယ်")
def ui_quiz(message):
    ensure_user(message)
    cur.execute("SELECT completed_playlist FROM users WHERE user_id = ?", (message.from_user.id,))
    completed = cur.fetchone()[0]
    start_quiz(message.from_user.id, mode="final" if completed else "weekly")

@bot.message_handler(func=lambda m: m.text == "🪪 ငါ့ ID & Progress")
def ui_status(message):
    sid = ensure_user(message)
    cur.execute("SELECT day_index, completed_playlist, quiz_score FROM users WHERE user_id = ?", (message.from_user.id,))
    day_idx, completed, score = cur.fetchone()
    total_videos = get_video_count()
    bot.send_message(
        message.chat.id,
        f"🪪 <b>Student ID:</b> <code>{sid}</code>\n"
        f"📖 <b>Day Progress:</b> {day_idx} / {total_videos or '?'} videos\n"
        f"🏆 <b>Playlist Completed:</b> {'Yes' if completed else 'No'}\n"
        f"⭐ <b>Last Quiz Score:</b> {score}",
        reply_markup=main_menu()
    )

def reminder_job():
    cur.execute("SELECT user_id FROM users")
    users = [r[0] for r in cur.fetchall()]
    for uid in users:
        try:
            bot.send_message(
                uid,
                "⏰ <b>ည ၇:၃၀ နာရီ ဖြစ်ပါပြီ!</b>\n"
                "ဂျပန်စာ သင်ခန်းစာ စတင်လိုက်ကြရအောင် 🌸"
            )
            send_daily_lesson(uid, manual=False)
            time.sleep(0.3)
        except Exception as e:
            print("Notify error:", uid, e)

def run_scheduler():
    schedule.every().day.at("19:30").do(reminder_job)
    schedule.every().day.at("04:00").do(sync_playlist)
    while True:
        schedule.run_pending()
        time.sleep(15)

if __name__ == "__main__":
    sync_playlist()
    t = threading.Thread(target=run_scheduler, daemon=True)
    t.start()
    print("JP Study Bot is running 24/7...")
    bot.infinity_polling(skip_pending=True)
