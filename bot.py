import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import telebot
from telebot.types import InlineKeyboardButton, InlineKeyboardMarkup

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable set karo!")

PORT = int(os.getenv("PORT", "10000"))
PAY_LINK = os.getenv("PAY_LINK", "https://example.com/qr-pay")
BRAND_NAME = "THE LUDO EMPIRE"

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")

conn = sqlite3.connect("ludo_empire.db", check_same_thread=False)
cursor = conn.cursor()


def display_name(user) -> str:
    full = " ".join(
        part.strip()
        for part in [getattr(user, "first_name", ""), getattr(user, "last_name", "")]
        if part and part.strip()
    )
    return full if full else "Player"


def init_db():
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
    """Resolve @username, user_id, name, or auto-create a virtual entry so /add never fails."""
    q = (query or "").strip()
    if not q:
        return None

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


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"THE LUDO EMPIRE OK")

    def log_message(self, format, *args):
        return


def run_health_server():
    ThreadingHTTPServer(("0.0.0.0", PORT), HealthHandler).serve_forever()


def build_table_card(match_id: int, amount: int, rule_text: str, host_name: str, target_label: str | None = None):
    target_line = f"🎯💜 <b>Target:</b> <b>{target_label}</b>\n" if target_label else ""
    return (
        f"🌈✨💖 <b>{BRAND_NAME}</b> 💖✨🌈\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🎲💎 <b>TABLE #<code>{match_id}</code></b>  |  🟢 <b>OPEN</b>\n"
        f"💚💰 <b>Entry Fee:</b> <code>₹{amount}</code>\n"
        f"📜🩵 <b>Rules:</b> <i>{rule_text}</i>\n"
        f"🧡👑 <b>Host:</b> <b>{host_name}</b>\n"
        f"{target_line}"
        f"🏁🩷 <b>Win Cmd:</b> <code>/win {match_id}</code> (winner msg par reply)\n"
        f"📲💛 <b>QR / Pay:</b> <a href='{PAY_LINK}'>Tap to Pay</a>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━"
    )


@bot.message_handler(commands=["start", "help"])
def cmd_start(message):
    u = message.from_user
    ensure_user(u)
    w = get_wallet(u.id)
    text = (
        f"🌈👑💖 <b>{BRAND_NAME}</b> 💖👑🌈\n"
        f"✨🔥 Welcome, <b>{w['name']}</b>! 🔥✨\n"
        f"💚💰 <b>Wallet:</b> <code>₹{w['balance']}</code>  |  🏆 <code>{w['wins']}W</code> / 💔 <code>{w['losses']}L</code>\n\n"
        f"🎮🌈 <b>All-in-One Commands:</b>\n"
        f"• 💚 <code>/add @user 500</code> ya <code>/add Raj 500</code> (reply <code>/add 500</code>)\n"
        f"• 🧡 <code>/cut @user 200</code> ya <code>/cut Raj 200</code>\n"
        f"• 🩵 <code>/table 100</code> — Open table\n"
        f"• 💜 <code>/table @user 100</code> ya <code>/table Raj 100</code> — Named/user table\n"
        f"• ❤️ <code>/challenge @user 100</code> ya <code>/challenge Raj 100</code>\n"
        f"• 💙 <code>/sheets</code> — Full sheet (Auto-Pin!)\n"
        f"• 🩷 <code>/matches</code> — Active & recent tables\n"
        f"• 💎 <code>/win 1</code> — Winner msg par reply (naam ke baju ✅ tick)"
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
    tag = f" <code>@{w['username']}</code>" if w["username"] else ""
    text = (
        f"💳🌈✨ <b>{BRAND_NAME} WALLET</b> ✨🌈💳\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🧡👤 <b>Player:</b> <b>{w['name']}</b>{tag}\n"
        f"💚💰 <b>Balance:</b> <code>₹{w['balance']}</code>\n"
        f"🏆✅ <b>Wins:</b> <code>{w['wins']}</code>   |   💔❌ <b>Losses:</b> <code>{w['losses']}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━"
    )
    bot.reply_to(message, text)


@bot.message_handler(commands=["sheets"])
def cmd_sheets(message):
    cursor.execute(
        "SELECT player_name, username, balance, wins, losses FROM balances ORDER BY balance DESC, wins DESC"
    )
    rows = cursor.fetchall()
    if not rows:
        bot.reply_to(message, "📭🌈 Sheet abhi khali hai! <code>/add Raj 500</code> se shuru karo.")
        return

    lines = [
        f"📊🌈👑 <b>{BRAND_NAME} — LIVE SHEET</b> 👑🌈📊",
        "━━━━━━━━━━━━━━━━━━━━━━",
    ]
    for i, (pname, uname, bal, w, l) in enumerate(rows, 1):
        handle = f" <code>@{uname}</code>" if uname else ""
        medal = "👑🥇" if i == 1 else ("🥈💎" if i == 2 else ("🥉🔥" if i == 3 else "🩵🔹"))
        lines.append(
            f"{medal} <b>#{i}</b> <b>{pname or 'Player'}</b>{handle}\n"
            f"    💚 <code>₹{bal or 0}</code>  •  🏆 <code>{w or 0}W</code>  •  💔 <code>{l or 0}L</code>"
        )

    msg = "\n".join(lines)
    sent = None
    for start in range(0, len(msg), 3800):
        sent = bot.reply_to(message, msg[start : start + 3800])

    if sent and message.chat.type in ("group", "supergroup"):
        try:
            bot.pin_chat_message(message.chat.id, sent.message_id, disable_notification=True)
        except Exception:
            bot.send_message(
                message.chat.id,
                "📌 <i>Auto-pin ke liye bot ko group mein Pin Messages permission de do.</i>",
            )
@bot.message_handler(commands=["matches"])
def cmd_matches(message):
    cursor.execute(
        """
        SELECT match_id, amount, creator_name, opponent_name, status, winner_name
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
    for mid, amt, c_name, opp_name, st, win_name in rows:
        if st == "OPEN":
            dot = "🟢 OPEN"
            extra = f"🏁 <code>/win {mid}</code>"
        elif st == "LIVE":
            dot = "🟡 LIVE"
            extra = f"🏁 <code>/win {mid}</code>"
        else:
            dot = "🔒 CLOSED"
            extra = f"👑 Winner: <b>{win_name or 'Player'} ✅</b>"
        vs = f" 🆚 <b>{opp_name}</b>" if opp_name else ""
        lines.append(
            f"🎲 <b>TABLE #<code>{mid}</code></b> ({dot}) — 💎 <code>₹{amt}</code>\n"
            f"    🧡 <b>{c_name}</b>{vs}  |  {extra}"
        )
    bot.reply_to(message, "\n".join(lines))


@bot.message_handler(commands=["qr"])
def cmd_qr(message):
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("📲🌈 Open QR / Pay", url=PAY_LINK))
    bot.reply_to(
        message,
        f"🌈📲💎 <b>{BRAND_NAME} PAYMENT</b> 💎📲🌈\n🔗 <a href='{PAY_LINK}'>Tap to Pay / QR Redirect</a>",
        reply_markup=kb,
    )


@bot.message_handler(commands=["table"])
def cmd_table(message):
    u = message.from_user
    ensure_user(u)
    w = get_wallet(u.id)

    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "⚠️ Likho: <code>/table 100</code> ya <code>/table @raj 100</code>")
        return

    target_label = None
    opp_id = None
    opp_name = None

    if parts[1].isdigit():
        amount = int(parts[1])
        rule_text = " ".join(parts[2:]).strip() or "Standard Ludo Rules"
    else:
        amt_idx = next((i for i in range(2, len(parts)) if parts[i].isdigit()), None)
        if amt_idx is None:
            bot.reply_to(message, "⚠️ Amount number mein likho: <code>/table Raj 100</code>")
            return
        amount = int(parts[amt_idx])
        target_query = " ".join(parts[1:amt_idx]).strip()
        rule_text = " ".join(parts[amt_idx + 1 :]).strip() or "Standard Ludo Rules"
        found = get_or_create_target(target_query)
        opp_id, opp_name = found[0], found[1]
        target_label = f"{found[1]} (@{found[2]})" if found[2] else found[1]

    cursor.execute(
        """
        INSERT INTO matches (chat_id, amount, rule_text, creator_id, creator_name, opponent_id, opponent_name, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'OPEN')
        """,
        (message.chat.id, amount, rule_text, u.id, w["name"], opp_id, opp_name),
    )
    conn.commit()
    match_id = cursor.lastrowid

    card = build_table_card(match_id, amount, rule_text, w["name"], target_label)
    kb = InlineKeyboardMarkup()
    kb.add(
        InlineKeyboardButton("⚔️💚 Join Table", callback_data=f"join:{match_id}"),
        InlineKeyboardButton("🛑❤️ Cancel", callback_data=f"cancel:{match_id}"),
    )
    bot.reply_to(message, card, reply_markup=kb, disable_web_page_preview=True)


@bot.message_handler(commands=["challenge"])
def cmd_challenge(message):
    u = message.from_user
    ensure_user(u)
    w = get_wallet(u.id)

    if message.reply_to_message:
        parts = message.text.split(maxsplit=2)
        if len(parts) < 2 or not parts[1].isdigit():
            bot.reply_to(message, "⚠️ Reply karke likho: <code>/challenge 100</code>")
            return
        amount = int(parts[1])
        rule_text = parts[2] if len(parts) == 3 else "Private Challenge"
        target = message.reply_to_message.from_user
        ensure_user(target)
        opp_id, opp_name = target.id, display_name(target)
        opp_handle = f" <code>@{target.username}</code>" if target.username else ""
    else:
        parts = message.text.split()
        amt_idx = next((i for i in range(2, len(parts)) if parts[i].isdigit()), None)
        if len(parts) < 3 or amt_idx is None:
            bot.reply_to(message, "⚠️ Likho: <code>/challenge @raj 100</code> ya <code>/challenge Raj 100</code>")
            return
        amount = int(parts[amt_idx])
        name_query = " ".join(parts[1:amt_idx]).strip()
        rule_text = " ".join(parts[amt_idx + 1 :]).strip() or "Private Challenge"
        found = get_or_create_target(name_query)
        opp_id, opp_name = found[0], found[1]
        opp_handle = f" <code>@{found[2]}</code>" if found[2] else ""

    cursor.execute(
        """
        INSERT INTO matches (chat_id, amount, rule_text, creator_id, creator_name, opponent_id, opponent_name, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'OPEN')
        """,
        (message.chat.id, amount, rule_text, u.id, w["name"], opp_id, opp_name),
    )
    conn.commit()
    match_id = cursor.lastrowid

    card = (
        f"💜🔥🌈 <b>{BRAND_NAME} PRIVATE CHALLENGE</b> 🌈🔥💜\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🎲💎 <b>TABLE #<code>{match_id}</code></b>  |  🟡 <b>PENDING</b>\n"
        f"💚💰 <b>Entry Fee:</b> <code>₹{amount}</code>\n"
        f"📜🩵 <b>Rules:</b> <i>{rule_text}</i>\n"
        f"🧡👑 <b>Host:</b> <b>{w['name']}</b>\n"
        f"⚔️🩷 <b>Opponent:</b> <b>{opp_name}</b>{opp_handle}\n"
        f"🏁💛 <b>Win Cmd:</b> <code>/win {match_id}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━"
    )
    kb = InlineKeyboardMarkup()
    kb.add(
        InlineKeyboardButton("⚔️💜 Accept Challenge", callback_data=f"join:{match_id}"),
        InlineKeyboardButton("🛑❤️ Cancel", callback_data=f"cancel:{match_id}"),
    )
    bot.reply_to(message, card, reply_markup=kb)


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
                f"⚠️ Likho: <code>{'/add' if is_add else '/cut'} @raj 500</code> ya <code>Raj 500</code>",
            )
            return
        uid, pname, uname, curr_bal = get_or_create_target(name_query)

    new_bal = (curr_bal or 0) + amount if is_add else (curr_bal or 0) - amount
    cursor.execute("UPDATE balances SET balance = ? WHERE user_id = ?", (new_bal, uid))
    conn.commit()

    badge = "💚✨ <b>ADDED</b>" if is_add else "🧡✂️ <b>CUT</b>"
    tag = f" <code>@{uname}</code>" if uname else ""
    bot.reply_to(
        message,
        f"{badge} <code>₹{amount}</code> — <b>{pname} ✅</b>{tag}\n"
        f"💰🌈 <b>New Balance:</b> <code>₹{new_bal}</code>",
    )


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
        cursor.execute("SELECT player_name, balance FROM balances ORDER BY balance DESC LIMIT 5")
        top = cursor.fetchall()
        summary = " | ".join(f"{n or 'P'}: ₹{b or 0}" for n, b in top) or "Empty"
        bot.answer_callback_query(call.id, f"📊 Top: {summary}", show_alert=True)
        return

    if data.startswith("join:"):
        match_id = int(data.split(":")[1])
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
        p2 = w_user["name"] if user.id != c_id else (opp_name or "Player 2")
        cursor.execute(
            "UPDATE matches SET opponent_id = ?, opponent_name = ?, status = 'LIVE' WHERE match_id = ?",
            (user.id, p2, match_id),
        )
        conn.commit()

        live_card = (
            f"🔥🌈💛 <b>{BRAND_NAME} — TABLE #<code>{match_id}</code></b> 💛🌈🔥\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🟡⚡ <b>Status:</b> <code>LIVE</code>\n"
            f"💚💎 <b>Entry Fee:</b> <code>₹{amount}</code>\n"
            f"📜🩵 <b>Rules:</b> <i>{rule_text}</i>\n"
            f"🧡👑 <b>{c_name}</b>  🆚  💜👑 <b>{p2}</b>\n"
            f"🏁🩷 <b>Win Cmd:</b> <code>/win {match_id}</code> (winner msg par reply)\n"
            f"━━━━━━━━━━━━━━━━━━━━━━"
        )
        try:
            bot.edit_message_text(live_card, chat_id=call.message.chat.id, message_id=call.message.message_id)
        except Exception:
            pass
        bot.answer_callback_query(call.id, "🔥 Table LIVE ho gaya!")
        return

    if data.startswith("cancel:"):
        match_id = int(data.split(":")[1])
        cursor.execute("UPDATE matches SET status = 'CANCELLED' WHERE match_id = ?", (match_id,))
        conn.commit()
        try:
            bot.edit_message_text(
                f"🛑💜❤️ <b>{BRAND_NAME}</b> — Table <code>#{match_id}</code> cancel ho gaya.",
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
            )
        except Exception:
            pass
        bot.answer_callback_query(call.id, "Cancelled.")


@bot.message_handler(commands=["win"])
def cmd_win(message):
    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit() or not message.reply_to_message:
        bot.reply_to(message, "⚠️ Winner ke message par reply karke <code>/win 1</code> ya <code>/win 2</code> bhejo.")
        return

    match_id = int(parts[1])
    winner = message.reply_to_message.from_user
    ensure_user(winner)
    winner_name = display_name(winner)

    cursor.execute("SELECT amount, creator_id, opponent_id, status FROM matches WHERE match_id = ?", (match_id,))
    row = cursor.fetchone()
    if not row:
        bot.reply_to(message, "❌ Table ID nahi mila.")
        return
    if row[3] == "CLOSED":
        bot.reply_to(message, "⚠️ Yeh match pehle hi close ho chuka hai.")
        return

    amount, creator_id, opponent_id, _ = row
    commission = max(1, round(amount * 0.10))
    payout = (amount * 2) - commission

    cursor.execute(
        "UPDATE balances SET balance = balance + ?, wins = wins + 1 WHERE user_id = ?",
        (payout, winner.id),
    )
    loser_id = opponent_id if winner.id == creator_id else creator_id
    if loser_id and loser_id != winner.id:
        cursor.execute("UPDATE balances SET losses = losses + 1 WHERE user_id = ?", (loser_id,))
    cursor.execute(
        "UPDATE matches SET status = 'CLOSED', winner_id = ?, winner_name = ? WHERE match_id = ?",
        (winner.id, winner_name, match_id),
    )
    conn.commit()

    result_msg = (
        f"🏆🌈💛 <b>{BRAND_NAME} — RESULT #<code>{match_id}</code></b> 💛🌈🏆\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👑💚 <b>Winner:</b> <b>{winner_name} ✅</b>\n"
        f"💵💚 <b>Payout:</b> <code>₹{payout}</code>\n"
        f"🏦🧡 <b>Commission (10%):</b> <code>₹{commission}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━"
    )
    bot.reply_to(message, result_msg)


def main():
    init_db()
    threading.Thread(target=run_health_server, daemon=True).start()
    bot.infinity_polling(skip_pending=True, timeout=30, long_polling_timeout=25)


if __name__ == "__main__":
    main()
