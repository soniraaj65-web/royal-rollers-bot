import json t
import os
import re
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import telebot
from telebot.types import InlineKeyboardButton, InlineKeyboardMarkup

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable set karo!")

PORT = int(os.getenv("PORT", "10000"))
PAY_LINK = os.getenv("PAY_LINK", "https://example.com/qr-pay")
DB_PATH = os.getenv("DB_PATH", "ludo_empire.db").strip() or "ludo_empire.db"
BRAND_NAME = "KHATU SHYAM LUDO CLUB"
ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
} | {1087968824}

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")

db_dir = os.path.dirname(DB_PATH)
if db_dir:
    os.makedirs(db_dir, exist_ok=True)

conn = sqlite3.connect(DB_PATH, check_same_thread=False)
cursor = conn.cursor()
db_lock = threading.Lock()


def esc_html(text: str | None) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def display_name(user) -> str:
    full = " ".join(
        part.strip()
        for part in [getattr(user, "first_name", ""), getattr(user, "last_name", "")]
        if part and part.strip()
    )
    return full if full else "Player"


def get_username_for_id(user_id: int | None) -> str | None:
    if not user_id:
        return None
    with db_lock:
        cursor.execute("SELECT username FROM balances WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
    return row[0] if row and row[0] else None


def player_link(user_id: int | None, name: str | None, username: str | None = None) -> str:
    safe_name = esc_html(name or "Player")
    clean_uname = (username or get_username_for_id(user_id) or "").strip().lstrip("@")
    if clean_uname:
        return f'<a href="https://t.me/{esc_html(clean_uname)}">{safe_name}</a>'
    if user_id and user_id > 0:
        return f'<a href="tg://user?id={user_id}">{safe_name}</a>'
    return f"<b>{safe_name}</b>"


def is_group_admin(chat_id: int, user_id: int) -> bool:
    if not user_id:
        return False
    if user_id in ADMIN_IDS:
        return True
    try:
        admins = bot.get_chat_administrators(chat_id)
        return any(
            getattr(adm, "user", None) and adm.user.id == user_id
            for adm in admins
        )
    except Exception:
        return False


def init_db():
    with db_lock:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS matches (
                match_id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                rule_text TEXT NOT NULL,
                creator_id INTEGER NOT NULL,
                creator_name TEXT NOT NULL,
                opponent_id INTEGER,
                opponent_name TEXT,
                status TEXT DEFAULT 'OPEN',
                winner_id INTEGER,
                winner_name TEXT
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS balances (
                user_id INTEGER PRIMARY KEY,
                player_name TEXT,
                username TEXT,
                balance INTEGER DEFAULT 0,
                wins INTEGER DEFAULT 0,
                losses INTEGER DEFAULT 0
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pinned_sheets (
                chat_id INTEGER PRIMARY KEY,
                message_id INTEGER NOT NULL
            )
        """)
        cursor.execute("PRAGMA table_info(balances)")
        b_cols = [r[1] for r in cursor.fetchall()]
        if "username" not in b_cols:
            cursor.execute("ALTER TABLE balances ADD COLUMN username TEXT")

        cursor.execute("PRAGMA table_info(matches)")
        m_cols = [r[1] for r in cursor.fetchall()]
        if "winner_name" not in m_cols:
            cursor.execute("ALTER TABLE matches ADD COLUMN winner_name TEXT")
        conn.commit()


def ensure_user(user):
    uid = user.id
    name = display_name(user)
    uname = (getattr(user, "username", None) or "").strip().lstrip("@").lower()
    with db_lock:
        cursor.execute(
            "INSERT OR IGNORE INTO balances (user_id, player_name, username, balance) VALUES (?, ?, ?, 0)",
            (uid, name, uname or None),
        )
        cursor.execute(
            "UPDATE balances SET player_name = ?, username = COALESCE(?, username) WHERE user_id = ?",
            (name, uname or None, uid),
        )
        conn.commit()


def get_wallet(user_id: int):
    with db_lock:
        cursor.execute(
            "SELECT player_name, username, balance, wins, losses FROM balances WHERE user_id = ?",
            (user_id,),
        )
        row = cursor.fetchone()
    if row:
        return {
            "name": row[0] or "Player",
            "username": row[1],
            "balance": row[2] or 0,
            "wins": row[3] or 0,
            "losses": row[4] or 0,
        }
    return {"name": "Player", "username": None, "balance": 0, "wins": 0, "losses": 0}


def get_or_create_target(query: str):
    q = (query or "").strip()
    if not q:
        return None

    with db_lock:
        if q.isdigit():
            uid = int(q)
            cursor.execute(
                "SELECT user_id, player_name, username, balance FROM balances WHERE user_id = ?",
                (uid,),
            )
            row = cursor.fetchone()
            if row:
                return row
            cursor.execute(
                "INSERT OR IGNORE INTO balances (user_id, player_name, username, balance) VALUES (?, ?, NULL, 0)",
                (uid, f"Player {uid}"),
            )
            conn.commit()
            return (uid, f"Player {uid}", None, 0)

        uname = q.lstrip("@").lower()
        cursor.execute(
            "SELECT user_id, player_name, username, balance FROM balances WHERE LOWER(username) = ?",
            (uname,),
        )
        row = cursor.fetchone()
        if row:
            return row

        low = q.lower()
        cursor.execute("SELECT user_id, player_name, username, balance FROM balances")
        rows = cursor.fetchall()
        for r in rows:
            if r[1] and r[1].lower() == low:
                return r
        for r in rows:
            if r[1] and low in r[1].lower():
                return r

        synth_id = -abs(hash(uname) % 900_000_000 + 100_000_000)
        cursor.execute(
            "SELECT user_id, player_name, username, balance FROM balances WHERE user_id = ?",
            (synth_id,),
        )
        existing = cursor.fetchone()
        if existing:
            return existing

        clean_name = q.lstrip("@")
        cursor.execute(
            "INSERT OR IGNORE INTO balances (user_id, player_name, username, balance) VALUES (?, ?, ?, 0)",
            (synth_id, clean_name, uname),
        )
        conn.commit()
        return (synth_id, clean_name, uname, 0)


def parse_target_and_amount(text: str):
    parts = text.strip().split()
    if len(parts) < 3 or not parts[-1].isdigit():
        return None, None
    return " ".join(parts[1:-1]).strip(), int(parts[-1])


def extract_mentions_and_amount(parts: list[str]):
    amt_idx = next((i for i in range(1, len(parts)) if parts[i].isdigit()), None)
    if amt_idx is None:
        return None, [], ""
    amount = int(parts[amt_idx])
    middle = " ".join(parts[1:amt_idx]).strip()
    rule_text = " ".join(parts[amt_idx + 1 :]).strip() or "Standard Ludo Rules"

    mentions = re.findall(r"@?[A-Za-z0-9_]+", middle) if middle else []
    targets = [get_or_create_target(m) for m in mentions[:2]]
    return amount, targets, rule_text


def build_table_card(
    match_id: int,
    amount: int,
    rule_text: str,
    p1_name: str,
    p2_name: str | None = None,
    status: str = "OPEN",
    winner_name: str | None = None,
    p1_id: int | None = None,
    p2_id: int | None = None,
    winner_id: int | None = None,
):
    p1_linked = player_link(p1_id, p1_name)
    p1_disp = f"{p1_linked} ✅" if (winner_name and winner_name == p1_name) else p1_linked
    if p2_name:
        p2_linked = player_link(p2_id, p2_name)
        p2_disp = f"{p2_linked} ✅" if (winner_name and winner_name == p2_name) else p2_linked
        slot_state = f"<code>{amount}</code> ✅ <b>full</b>"
    else:
        p2_disp = "<i>Waiting...</i>"
        slot_state = f"<code>{amount}</code> 🟢 <b>open</b>"

    if status == "CLOSED":
        slot_state = f"<code>{amount}</code> 🔒 <b>closed</b>"

    win_line = f"\n👑 <b>Winner:</b> {player_link(winner_id, winner_name)} ✅" if winner_name else ""

    return (
        f"🎲 <b>{esc_html(BRAND_NAME)}</b>  <code>#{match_id}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"(1). {p1_disp}\n"
        f"(2). {p2_disp}\n"
        f"{slot_state}\n"
        f"<i>{esc_html(rule_text)}</i>"
        f"{win_line}"
    )


def build_table_markup_payload(
    match_id: int,
    p1_name: str,
    p2_name: str | None = None,
    status: str = "OPEN",
):
    if status == "CLOSED":
        return {"inline_keyboard": []}, InlineKeyboardMarkup()

    rows = []
    fallback = InlineKeyboardMarkup()

    if status == "OPEN" and not p2_name:
        rows.append([{"text": "⚔️ Join Table", "callback_data": f"join:{match_id}"}])
        fallback.add(InlineKeyboardButton("⚔️ Join Table", callback_data=f"join:{match_id}"))

    rows.append([
        {
            "text": "🛑 Cancel This Table",
            "callback_data": f"cancel:{match_id}",
            "style": "danger",
        }
    ])
    fallback.add(InlineKeyboardButton("🛑 Cancel This Table", callback_data=f"cancel:{match_id}"))

    w1_label = f"🏆 W1: {p1_name[:10]}"
    w2_label = f"🏆 W2: {p2_name[:10]}" if p2_name else "🏆 W2..."
    rows.append([
        {"text": w1_label, "callback_data": f"win_slot:{match_id}:1", "style": "success"},
        {"text": w2_label, "callback_data": f"win_slot:{match_id}:2", "style": "success"},
    ])
    fallback.row(
        InlineKeyboardButton(w1_label, callback_data=f"win_slot:{match_id}:1"),
        InlineKeyboardButton(w2_label, callback_data=f"win_slot:{match_id}:2"),
    )

    return {"inline_keyboard": rows}, fallback


def send_table_message(chat_id: int, reply_to_id: int, text: str, match_id: int, p1_name: str, p2_name: str | None, status: str):
    payload, fallback = build_table_markup_payload(match_id, p1_name, p2_name, status)
    try:
        return bot._post(
            "sendMessage",
            {
                "chat_id": chat_id,
                "reply_to_message_id": reply_to_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": json.dumps(payload),
            },
        )
    except Exception:
        return bot.send_message(
            chat_id,
            text,
            reply_to_message_id=reply_to_id,
            reply_markup=fallback,
            disable_web_page_preview=True,
        )


def edit_table_message(chat_id: int, message_id: int, text: str, match_id: int, p1_name: str, p2_name: str | None, status: str):
    payload, fallback = build_table_markup_payload(match_id, p1_name, p2_name, status)
    try:
        return bot._post(
            "editMessageText",
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": json.dumps(payload),
            },
        )
    except Exception:
        return bot.edit_message_text(
            text,
            chat_id=chat_id,
            message_id=message_id,
            reply_markup=fallback if status != "CLOSED" else None,
            disable_web_page_preview=True,
        )


def build_sheet_text_and_markup():
    with db_lock:
        conn.commit()
        cursor.execute(
            "SELECT player_name, username, balance, wins, losses FROM balances ORDER BY balance DESC, wins DESC"
        )
        rows = cursor.fetchall()

    kb = InlineKeyboardMarkup()
    if not rows:
        kb.add(InlineKeyboardButton("🔄 REFRESH", callback_data="refresh_sheet"))
        return "📭 Sheet abhi khali hai! <code>/add @user 500</code> se shuru karo.", kb

    lines = [f"<b>{esc_html(BRAND_NAME)}</b>", ""]
    for i, (pname, uname, bal, w, l) in enumerate(rows, 1):
        handle = f"@{esc_html(uname)}" if uname else (esc_html(pname) or "Player")
        amt = float(bal or 0)
        lines.append(f"{i}. {handle} -- ₹{amt:,.2f}")
    lines.append("")
    lines.append(f"Total Members: {len(rows)}")

    kb.add(InlineKeyboardButton("💰 CHECK YOUR BALANCE", callback_data="wallet"))
    kb.row(
        InlineKeyboardButton("🔀 SWITCH INLINE", switch_inline_query_current_chat="sheet"),
        InlineKeyboardButton("👤 MY ACCOUNT", callback_data="sheet_pop"),
    )
    kb.add(InlineKeyboardButton("🔄 REFRESH", callback_data="refresh_sheet"))
    return "\n".join(lines), kb


def sync_pinned_sheet(chat_id: int, force_new: bool = False, reply_to_message=None):
    msg, kb = build_sheet_text_and_markup()
    chunk = msg[:3900]

    with db_lock:
        cursor.execute("SELECT message_id FROM pinned_sheets WHERE chat_id = ?", (chat_id,))
        row = cursor.fetchone()
    existing_msg_id = row[0] if row else None

    if existing_msg_id and not force_new:
        try:
            bot.edit_message_text(
                chunk,
                chat_id=chat_id,
                message_id=existing_msg_id,
                reply_markup=kb,
                disable_web_page_preview=True,
            )
            return
        except Exception:
            pass

    try:
        if reply_to_message is not None:
            sent = bot.reply_to(reply_to_message, chunk, reply_markup=kb, disable_web_page_preview=True)
        else:
            sent = bot.send_message(chat_id, chunk, reply_markup=kb, disable_web_page_preview=True)
    except Exception as e:
        bot.send_message(chat_id, f"⚠️ Sheet send error: <code>{esc_html(str(e))}</code>")
        return

    with db_lock:
        cursor.execute(
            "INSERT OR REPLACE INTO pinned_sheets (chat_id, message_id) VALUES (?, ?)",
            (chat_id, sent.message_id),
        )
        conn.commit()

    try:
        chat = bot.get_chat(chat_id)
        if getattr(chat, "type", "") in ("group", "supergroup"):
            try:
                bot.unpin_all_chat_messages(chat_id)
            except Exception:
                pass
            try:
                bot.pin_chat_message(chat_id, sent.message_id, disable_notification=True)
            except Exception:
                bot.send_message(
                    chat_id,
                    "📌 <i>Auto-pin ke liye bot ko group mein Pin Messages permission de do.</i>",
                )
    except Exception:
        pass


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"KHATU SHYAM LUDO CLUB OK")

    def log_message(self, format, *args):
        return


def run_health_server():
    ThreadingHTTPServer(("0.0.0.0", PORT), HealthHandler).serve_forever()


@bot.message_handler(commands=["start", "help"])
def cmd_start(message):
    u = message.from_user
    ensure_user(u)
    w = get_wallet(u.id)
    text = (
        f"🌈👑💖 <b>{esc_html(BRAND_NAME)}</b> 💖👑🌈\n"
        f"✨🔥 Welcome, <b>{esc_html(w['name'])}</b>! 🔥✨\n"
        f"💚💰 <b>Wallet:</b> <code>₹{w['balance']}</code>  |  🏆 <code>{w['wins']}W</code> / 💔 <code>{w['losses']}L</code>\n\n"
        f"🎮🌈 <b>Quick Commands:</b>\n"
        f"• 🩵 <code>/table 100</code> — Open table\n"
        f"• 💜 <code>/table @user1 100</code> — 1 player table (2nd join karega)\n"
        f"• ❤️ <code>/table @user1 @user2 100</code> — W1 & W2 dono ka table\n"
        f"• 💳 <code>/wallet</code> — Apna balance\n"
        f"• 💙 <code>/sheets</code> — Live leaderboard (Auto-Pin)\n"
        f"• 🩷 <code>/matches</code> — Active & recent tables\n"
        f"• 💚 <code>/add @user 500</code> | 🧡 <code>/cut @user 200</code>\n"
        f"• 💎 <code>/win 1</code> (reply) ya <code>w 1</code> / <code>w 2</code>"
    )
    kb = InlineKeyboardMarkup()
    kb.add(
        InlineKeyboardButton("💳 Wallet", callback_data="wallet"),
        InlineKeyboardButton("📊 Sheet", callback_data="sheet_pop"),
        InlineKeyboardButton("📲 QR / Pay", url=PAY_LINK),
    )
    bot.reply_to(message, text, reply_markup=kb)


@bot.message_handler(commands=["wallet"])
def cmd_wallet(message):
    u = message.from_user
    ensure_user(u)
    w = get_wallet(u.id)
    tag = f" <code>@{esc_html(w['username'])}</code>" if w["username"] else ""
    text = (
        f"💳🌈✨ <b>{esc_html(BRAND_NAME)} WALLET</b> ✨🌈💳\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🧡👤 <b>Player:</b> <b>{esc_html(w['name'])}</b>{tag}\n"
        f"💚💰 <b>Balance:</b> <code>₹{w['balance']}</code>\n"
        f"🏆✅ <b>Wins:</b> <code>{w['wins']}</code>   |   💔❌ <b>Losses:</b> <code>{w['losses']}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━"
    )
    bot.reply_to(message, text)


@bot.message_handler(commands=["sheets"])
def cmd_sheets(message):
    sync_pinned_sheet(message.chat.id, force_new=True, reply_to_message=message)
def settle_match_winner(chat_id: int, reply_to_msg_id: int, match_id: int, winner_id: int, winner_name: str):
    with db_lock:
        cursor.execute(
            "SELECT amount, creator_id, creator_name, opponent_id, opponent_name, rule_text, status FROM matches WHERE match_id = ?",
            (match_id,),
        )
        row = cursor.fetchone()
    if not row:
        bot.send_message(chat_id, "❌ Table ID nahi mila.", reply_to_message_id=reply_to_msg_id)
        return
    amount, c_id, c_name, opp_id, opp_name, rule_text, status = row
    if status == "CLOSED":
        bot.send_message(chat_id, "⚠️ Yeh match pehle hi close ho chuka hai.", reply_to_message_id=reply_to_msg_id)
        return

    pool = amount * 2
    commission = max(1, round(pool * 0.10))
    payout = pool - commission

    with db_lock:
        cursor.execute(
            "UPDATE balances SET balance = balance + ?, wins = wins + 1 WHERE user_id = ?",
            (payout, winner_id),
        )
        loser_id = opp_id if winner_id == c_id else c_id
        if loser_id and loser_id != winner_id:
            cursor.execute("UPDATE balances SET losses = losses + 1 WHERE user_id = ?", (loser_id,))
        cursor.execute(
            "UPDATE matches SET status = 'CLOSED', winner_id = ?, winner_name = ? WHERE match_id = ?",
            (winner_id, winner_name, match_id),
        )
        conn.commit()

    result_msg = (
        f"🏆🌈💛 <b>{esc_html(BRAND_NAME)} — RESULT #<code>{match_id}</code></b> 💛🌈🏆\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🧡 <b>W1:</b> {player_link(c_id, c_name)}  🆚  💜 <b>W2:</b> {player_link(opp_id, opp_name or 'Player 2')}\n"
        f"👑💚 <b>Winner:</b> {player_link(winner_id, winner_name)} ✅\n"
        f"💵💚 <b>Payout:</b> <code>₹{payout}</code>\n"
        f"🏦🧡 <b>Commission (10%):</b> <code>₹{commission}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━"
    )
    bot.send_message(chat_id, result_msg, reply_to_message_id=reply_to_msg_id, disable_web_page_preview=True)
    sync_pinned_sheet(chat_id, force_new=False)


@bot.message_handler(commands=["matches"])
def cmd_matches(message):
    with db_lock:
        cursor.execute(
            """
            SELECT match_id, amount, creator_id, creator_name, opponent_id, opponent_name, status, winner_id, winner_name
            FROM matches
            WHERE status IN ('OPEN', 'LIVE', 'CLOSED')
            ORDER BY match_id DESC LIMIT 15
            """
        )
        rows = cursor.fetchall()
    if not rows:
        bot.reply_to(message, "🎲🌈 Koi table nahi hai. <code>/table 100</code> se lagao!")
        return

    lines = [f"🔥🌈 <b>TABLES & WINNERS</b> 🌈🔥", "━━━━━━━━━━━━━━━━━━━━━━"]
    for mid, amt, c_id, c_name, opp_id, opp_name, st, win_id, win_name in rows:
        p1_l = player_link(c_id, c_name)
        p1_txt = f"{p1_l} ✅" if (win_name and win_name == c_name) else p1_l
        if opp_name:
            p2_l = player_link(opp_id, opp_name)
            p2_txt = f"{p2_l} ✅" if (win_name and win_name == opp_name) else p2_l
        else:
            p2_txt = "Waiting..."
        if st == "CLOSED":
            dot = "🔒 CLOSED"
            extra = f"👑 {player_link(win_id, win_name or 'Player')} ✅"
        else:
            dot = "🟢 OPEN" if st == "OPEN" else "🟡 LIVE"
            extra = f"🏁 <code>/win {mid}</code>"
        lines.append(
            f"🎲 <b>TABLE #<code>{mid}</code></b> ({dot}) — 💎 <code>₹{amt}</code>\n"
            f"    🧡 {p1_txt} 🆚 💜 {p2_txt} | {extra}"
        )
    bot.reply_to(message, "\n".join(lines), disable_web_page_preview=True)


@bot.message_handler(commands=["qr"])
def cmd_qr(message):
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("📲🌈 Open QR / Pay", url=PAY_LINK))
    bot.reply_to(
        message,
        f"🌈📲💎 <b>{esc_html(BRAND_NAME)} PAYMENT</b> 💎📲🌈\n🔗 <a href='{esc_html(PAY_LINK)}'>Tap to Pay / QR Redirect</a>",
        reply_markup=kb,
    )


@bot.message_handler(commands=["table", "challenge"])
def cmd_table(message):
    u = message.from_user
    ensure_user(u)
    w = get_wallet(u.id)

    parts = message.text.split()
    amount, targets, rule_text = extract_mentions_and_amount(parts)
    if amount is None:
        bot.reply_to(
            message,
            "⚠️ Likho: <code>/table 100</code>, <code>/table @user1 100</code>, ya <code>/table @user1 @user2 100</code>",
        )
        return

    if len(targets) >= 2:
        p1_id, p1_name = targets[0][0], targets[0][1]
        p2_id, p2_name = targets[1][0], targets[1][1]
        if p2_id == p1_id or (p2_name or "").strip().lower() == (p1_name or "").strip().lower():
            bot.reply_to(message, "⚠️ Ek hi player W1 aur W2 dono nahi ho sakta. Doosra @username ya naam do.")
            return
        status = "LIVE"
    elif len(targets) == 1:
        p1_id, p1_name = targets[0][0], targets[0][1]
        p2_id, p2_name = None, None
        status = "OPEN"
    else:
        p1_id, p1_name = u.id, w["name"]
        p2_id, p2_name = None, None
        status = "OPEN"

    with db_lock:
        cursor.execute(
            """
            INSERT INTO matches (chat_id, amount, rule_text, creator_id, creator_name, opponent_id, opponent_name, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (message.chat.id, amount, rule_text, p1_id, p1_name, p2_id, p2_name, status),
        )
        conn.commit()
        match_id = cursor.lastrowid

    card = build_table_card(
        match_id, amount, rule_text, p1_name, p2_name, status=status, p1_id=p1_id, p2_id=p2_id
    )
    send_table_message(message.chat.id, message.message_id, card, match_id, p1_name, p2_name, status)


@bot.message_handler(commands=["add", "cut"])
def cmd_balance(message):
    is_add = message.text.strip().startswith("/add")

    if message.reply_to_message:
        parts = message.text.split()
        if len(parts) < 2 or not parts[1].isdigit():
            bot.reply_to(message, f"⚠️ Reply karke likho: <code>{'/add' if is_add else '/cut'} 500</code>")
            return
        amount = int(parts[1])
        target = message.reply_to_message.from_user
        ensure_user(target)
        uid, pname, uname, curr_bal = (
            target.id,
            display_name(target),
            target.username,
            get_wallet(target.id)["balance"],
        )
    else:
        name_query, amount = parse_target_and_amount(message.text)
        if not name_query or amount is None:
            bot.reply_to(
                message,
                f"⚠️ Likho: <code>{'/add' if is_add else '/cut'} @user 500</code> ya <code>Name 500</code>",
            )
            return
        uid, pname, uname, curr_bal = get_or_create_target(name_query)

    new_bal = (curr_bal or 0) + amount if is_add else (curr_bal or 0) - amount
    with db_lock:
        cursor.execute("UPDATE balances SET balance = ? WHERE user_id = ?", (new_bal, uid))
        conn.commit()

    badge = "💚✨ <b>ADDED</b>" if is_add else "🧡✂️ <b>CUT</b>"
    tag = f" <code>@{esc_html(uname)}</code>" if uname else ""
    bot.reply_to(
        message,
        f"{badge} <code>₹{amount}</code> — <b>{esc_html(pname)} ✅</b>{tag}\n"
        f"💰🌈 <b>New Balance:</b> <code>₹{new_bal}</code>",
    )
    sync_pinned_sheet(message.chat.id, force_new=False)


@bot.message_handler(func=lambda m: bool(m.text and re.fullmatch(r"(?i)w\s*[12]", m.text.strip())))
def cmd_w_shortcut(message):
    if not is_group_admin(message.chat.id, message.from_user.id):
        bot.reply_to(message, "⛔ Sirf Admin hi W1 / W2 result laga sakta hai.")
        return

    slot = int(re.findall(r"[12]", message.text.strip())[0])
    with db_lock:
        cursor.execute(
            """
            SELECT match_id, creator_id, creator_name, opponent_id, opponent_name
            FROM matches
            WHERE chat_id = ? AND status IN ('OPEN', 'LIVE')
            ORDER BY match_id DESC LIMIT 1
            """,
            (message.chat.id,),
        )
        row = cursor.fetchone()
    if not row:
        bot.reply_to(message, "⚠️ Koi active table nahi mila.")
        return
    match_id, c_id, c_name, opp_id, opp_name = row
    if slot == 1:
        winner_id, winner_name = c_id, c_name
    else:
        if not opp_id or not opp_name:
            bot.reply_to(message, "⚠️ W2 abhi join nahi hua hai.")
            return
        winner_id, winner_name = opp_id, opp_name

    settle_match_winner(message.chat.id, message.message_id, match_id, winner_id, winner_name)


@bot.callback_query_handler(func=lambda call: True)
def on_callback(call):
    data = call.data
    user = call.from_user
    ensure_user(user)

    if data == "wallet":
        w = get_wallet(user.id)
        bot.answer_callback_query(call.id, f"💚 {w['name']} — Wallet: ₹{w['balance']}", show_alert=True)
        return

    if data == "sheet_pop":
        w = get_wallet(user.id)
        bot.answer_callback_query(
            call.id,
            f"👤 {w['name']} | Bal: ₹{w['balance']} | {w['wins']}W/{w['losses']}L",
            show_alert=True,
        )
        return

    if data == "refresh_sheet":
        sync_pinned_sheet(call.message.chat.id, force_new=False)
        bot.answer_callback_query(call.id, "🔄 Sheet updated!")
        return

    if data.startswith("join:"):
        match_id = int(data.split(":")[1])
        with db_lock:
            cursor.execute(
                "SELECT creator_id, creator_name, opponent_id, opponent_name, amount, rule_text, status FROM matches WHERE match_id = ?",
                (match_id,),
            )
            row = cursor.fetchone()
        if not row:
            bot.answer_callback_query(call.id, "Table nahi mila.", show_alert=True)
            return
        c_id, c_name, opp_id, opp_name, amount, rule_text, status = row
        if status != "OPEN":
            bot.answer_callback_query(call.id, "Table ab OPEN nahi hai.", show_alert=True)
            return

        w_user = get_wallet(user.id)
        p2_name = w_user["name"]
        if user.id == c_id or p2_name.strip().lower() == (c_name or "").strip().lower():
            bot.answer_callback_query(call.id, "⚠️ Same player apne hi table ko join nahi kar sakta.", show_alert=True)
            return

        with db_lock:
            cursor.execute(
                "UPDATE matches SET opponent_id = ?, opponent_name = ?, status = 'LIVE' WHERE match_id = ?",
                (user.id, p2_name, match_id),
            )
            conn.commit()

        live_card = build_table_card(
            match_id, amount, rule_text, c_name, p2_name, status="LIVE", p1_id=c_id, p2_id=user.id
        )
        edit_table_message(call.message.chat.id, call.message.message_id, live_card, match_id, c_name, p2_name, "LIVE")
        bot.answer_callback_query(call.id, f"🔥 {p2_name} joined! Table LIVE.")
        return

    if data.startswith("win_slot:"):
        if not is_group_admin(call.message.chat.id, user.id):
            bot.answer_callback_query(call.id, "⛔ Sirf Admin hi W1 / W2 result laga sakta hai!", show_alert=True)
            return

        _, mid_s, slot_s = data.split(":")
        match_id, slot = int(mid_s), int(slot_s)
        with db_lock:
            cursor.execute(
                "SELECT creator_id, creator_name, opponent_id, opponent_name, amount, rule_text, status FROM matches WHERE match_id = ?",
                (match_id,),
            )
            row = cursor.fetchone()
        if not row:
            bot.answer_callback_query(call.id, "Table nahi mila.", show_alert=True)
            return
        c_id, c_name, opp_id, opp_name, amount, rule_text, status = row
        if status == "CLOSED":
            bot.answer_callback_query(call.id, "Table pehle hi close hai.", show_alert=True)
            return

        winner_id, winner_name = (c_id, c_name) if slot == 1 else (opp_id, opp_name)
        if not winner_id:
            bot.answer_callback_query(call.id, "W2 abhi set nahi hai.", show_alert=True)
            return

        settle_match_winner(call.message.chat.id, call.message.message_id, match_id, winner_id, winner_name)
        closed_card = build_table_card(
            match_id,
            amount,
            rule_text,
            c_name,
            opp_name,
            status="CLOSED",
            winner_name=winner_name,
            p1_id=c_id,
            p2_id=opp_id,
            winner_id=winner_id,
        )
        edit_table_message(call.message.chat.id, call.message.message_id, closed_card, match_id, c_name, opp_name, "CLOSED")
        bot.answer_callback_query(call.id, f"{winner_name} ✅")
        return

    if data.startswith("cancel:"):
        if not is_group_admin(call.message.chat.id, user.id):
            bot.answer_callback_query(call.id, "⛔ Sirf Admin hi table cancel kar sakta hai!", show_alert=True)
            return

        match_id = int(data.split(":")[1])
        with db_lock:
            cursor.execute(
                "SELECT status FROM matches WHERE match_id = ?",
                (match_id,),
            )
            row = cursor.fetchone()
        if not row:
            bot.answer_callback_query(call.id, "Table nahi mila.", show_alert=True)
            return
        if row[0] == "CLOSED":
            bot.answer_callback_query(call.id, "Table pehle hi close hai.", show_alert=True)
            return

        with db_lock:
            cursor.execute("UPDATE matches SET status = 'CANCELLED' WHERE match_id = ?", (match_id,))
            conn.commit()
        try:
            bot.edit_message_text(
                f"🛑 <b>{esc_html(BRAND_NAME)}</b> — Table <code>#{match_id}</code> cancel ho gaya.",
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
            )
        except Exception:
            pass
        bot.answer_callback_query(call.id, "Cancelled.")


@bot.message_handler(commands=["win"])
def cmd_win(message):
    if not is_group_admin(message.chat.id, message.from_user.id):
        bot.reply_to(message, "⛔ Sirf Admin hi /win laga sakta hai.")
        return

    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit() or not message.reply_to_message:
        bot.reply_to(message, "⚠️ Winner ke message par reply karke <code>/win 1</code> bhejo (ya <code>w 1</code> / <code>w 2</code>).")
        return

    match_id = int(parts[1])
    winner = message.reply_to_message.from_user
    ensure_user(winner)
    settle_match_winner(message.chat.id, message.message_id, match_id, winner.id, display_name(winner))


def prepare_polling():
    try:
        bot.remove_webhook()
    except Exception:
        pass
    try:
        updates = bot.get_updates(timeout=1)
        if updates:
            bot.get_updates(offset=updates[-1].update_id + 1, timeout=1)
    except Exception:
        pass


def main():
    init_db()
    threading.Thread(target=run_health_server, daemon=True).start()
    prepare_polling()
    while True:
        try:
            bot.infinity_polling(skip_pending=True, timeout=30, long_polling_timeout=25)
            break
        except Exception as exc:
            err = str(exc)
            if "409" in err or "Conflict" in err:
                time.sleep(8)
                prepare_polling()
            else:
                time.sleep(4)


if __name__ == "__main__":
    main()
