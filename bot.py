import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import telebot
from telebot.types import InlineKeyboardButton, InlineKeyboardMarkup

BOT_TOKEN = os.getenv("BOT_TOKEN", "9011260716:AAH-B3VjNKMrKpnl8GPf7d_-tYBL8bOpafk")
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
            winner_id INTEGER
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS balances (
            user_id INTEGER PRIMARY KEY,
            player_name TEXT,
            balance INTEGER DEFAULT 0,
            wins INTEGER DEFAULT 0,
            losses INTEGER DEFAULT 0
        )
    """)
    conn.commit()

def ensure_user(user_id: int, name: str):
    clean_name = (name or "Player").strip()
    cursor.execute(
        "INSERT OR IGNORE INTO balances (user_id, player_name, balance) VALUES (?, ?, 0)",
        (user_id, clean_name),
    )
    cursor.execute(
        "UPDATE balances SET player_name = ? WHERE user_id = ?",
        (clean_name, user_id),
    )
    conn.commit()

def get_wallet(user_id: int):
    cursor.execute("SELECT player_name, balance, wins, losses FROM balances WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    if row:
        return {"name": row[0], "balance": row[1], "wins": row[2], "losses": row[3]}
    return None

def find_user_by_name(name_query: str):
    name_clean = name_query.strip().lower()
    cursor.execute("SELECT user_id, player_name, balance FROM balances")
    for uid, pname, bal in cursor.fetchall():
        if pname and pname.lower() == name_clean:
            return uid, pname, bal
    return None, None, None

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"THE LUDO EMPIRE OK")
    def log_message(self, format, *args):
        return

def run_health_server():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), HealthHandler)
    server.serve_forever()
@bot.message_handler(commands=["start", "help"])
def cmd_start(message):
    u = message.from_user
    name = display_name(u)
    ensure_user(u.id, name)
    w = get_wallet(u.id)
    text = (
        f"🌈👑 <b>{BRAND_NAME}</b> 👑🌈\n"
        f"🟩🟨🟧🟥🟪🟦🟩🟨🟧🟥\n"
        f"🎉 Swagat hai, <b>{name}</b>!\n"
        f"💰 <b>Wallet:</b> <code>₹{w['balance']}</code>\n\n"
        f"🎮 <b>Commands:</b>\n"
        f"• <code>/table 100</code> — Open table\n"
        f"• <code>/challenge OpponentName 100</code> — Direct challenge\n"
        f"• <code>/wallet</code> — Balance & stats\n"
        f"• <code>/sheets</code> — All players ledger\n"
        f"• <code>/qr</code> — Payment link\n"
        f"• <code>/win &lt;id&gt;</code> — Declare winner"
    )
    kb = InlineKeyboardMarkup()
    kb.add(
        InlineKeyboardButton("💳 Wallet", callback_data="wallet"),
        InlineKeyboardButton("🔗 QR Link", url=PAY_LINK),
    )
    bot.reply_to(message, text, reply_markup=kb)

@bot.message_handler(commands=["wallet"])
def cmd_wallet(message):
    u = message.from_user
    name = display_name(u)
    ensure_user(u.id, name)
    w = get_wallet(u.id)
    if not w:
        bot.reply_to(message, "⚠️ Wallet not found.")
        return
    text = (
        f"💳✨ <b>{BRAND_NAME} WALLET</b> ✨💳\n"
        f"🟪🟦🟩🟨🟪🟦🟩🟨🟪🟦\n"
        f"🧡 <b>Naam:</b> <b>{w['name']}</b>\n"
        f"💰 <b>Balance:</b> <code>₹{w['balance']}</code>\n"
        f"🏆 <b>Wins:</b> <code>{w['wins']}</code>  |  💀 <b>Losses:</b> <code>{w['losses']}</code>"
    )
    bot.reply_to(message, text)

@bot.message_handler(commands=["sheets"])
def cmd_sheets(message):
    cursor.execute("SELECT player_name, balance, wins, losses FROM balances ORDER BY balance DESC")
    rows = cursor.fetchall()
    if not rows:
        bot.reply_to(message, "📭 Leaderboard is empty.")
        return
    lines = [f"📊 <b>{BRAND_NAME} LEADERBOARD</b>", "━━━━━━━━━━━━━━━━━━"]
    for i, (pname, bal, w, l) in enumerate(rows, 1):
        lines.append(f"{i}. <b>{pname}</b> — <code>₹{bal}</code> (W:{w}/L:{l})")
    bot.reply_to(message, "\n".join(lines))

@bot.message_handler(commands=["qr"])
def cmd_qr(message):
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("📲 Open QR / Pay", url=PAY_LINK))
    bot.reply_to(
        message,
        f"🌈📲 <b>{BRAND_NAME} Payment</b>\n🔗 Redirect: <code>{PAY_LINK}</code>",
        reply_markup=kb,
    )

@bot.message_handler(commands=["table"])
def cmd_table(message):
    parts = message.text.split(maxsplit=2)
    if len(parts) < 2 or not parts[1].isdigit():
        bot.reply_to(message, "⚠️ Sahi format: <code>/table 100</code>")
        return
    amount = int(parts[1])
    if amount <= 0:
        bot.reply_to(message, "⚠️ Entry fee must be &gt; 0.")
        return
    u = message.from_user
    ensure_user(u.id, display_name(u))
    w = get_wallet(u.id)
    if w["balance"] < amount:
        bot.reply_to(message, f"❌ <b>Balance Insufficient!</b>\nYour balance: <code>₹{w['balance']}</code>\nRequired: <code>₹{amount}</code>")
        return

    rule_text = parts[2] if len(parts) == 3 else "Standard Ludo Rules"
    cursor.execute("""
        INSERT INTO matches (chat_id, amount, rule_text, creator_id, creator_name, status)
        VALUES (?, ?, ?, ?, ?, 'OPEN')
    """, (message.chat.id, amount, rule_text, u.id, display_name(u)))
    conn.commit()
    match_id = cursor.lastrowid

    card = (
        f"🌈✨ <b>{BRAND_NAME}</b> ✨🌈\n"
        f"🟦🟪🟦🟪🟦🟪🟦🟪🟦🟪\n"
        f"🎲 <b>TABLE #<code>{match_id}</code></b>  |  🟢 <b>OPEN</b>\n"
        f"💎 <b>Entry Fee:</b> <code>₹{amount}</code>\n"
        f"📜 <b>Rules:</b> <i>{rule_text}</i>\n"
        f"🧡 <b>Host Name:</b> <b>{display_name(u)}</b>\n"
        f"🟦🟪🟦🟪🟦🟪🟦🟪🟦🟪\n"
        f"📲 <b>QR / Payment:</b> <a href='{PAY_LINK}'>Tap to Pay</a>"
    )
    kb = InlineKeyboardMarkup()
    kb.add(
        InlineKeyboardButton("⚔️ Join Table", callback_data=f"join:{match_id}"),
        InlineKeyboardButton("🛑 Cancel", callback_data=f"cancel:{match_id}"),
    )
    bot.reply_to(message, card, reply_markup=kb, disable_web_page_preview=True)

@bot.message_handler(commands=["challenge"])
def cmd_challenge(message):
    parts = message.text.split(maxsplit=3)
    if len(parts) < 3 or not parts[2].isdigit():
        bot.reply_to(message, "⚠️ Usage: <code>/challenge OpponentName 100</code>")
        return
    opp_name = parts[1]
    amount = int(parts[2])
    rule_text = parts[3] if len(parts) == 4 else "Private Challenge"

    u = message.from_user
    ensure_user(u.id, display_name(u))
    w = get_wallet(u.id)
    if w["balance"] < amount:
        bot.reply_to(message, f"❌ <b>Balance Insufficient!</b> Need <code>₹{amount}</code>")
        return

    opp_uid, opp_pname, opp_bal = find_user_by_name(opp_name)
    if not opp_uid:
        bot.reply_to(message, f"<b>{opp_name}</b> ka account nahi mila. Pehle unhe <code>/start</code> karne ko kaho.")
        return
    if opp_uid == u.id:
        bot.reply_to(message, " ko challenge nahi kar sakte.")
        return
    if opp_bal < amount:
        bot.reply_to(message, f"❌ Khelne wale player (<b>{opp_pname}</b>) ke paas <code>₹{amount}</code> ka balance nahi hai.")
        return

    cursor.execute("""
        INSERT INTO matches (chat_id, amount, rule_text, creator_id, creator_name, opponent_id, opponent_name, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'OPEN')
    """, (message.chat.id, amount, rule_text, u.id, display_name(u), opp_uid, opp_pname))
    conn.commit()
    match_id = cursor.lastrowid

    card = (
        f"🔒🔥 <b>{BRAND_NAME} PRIVATE CHALLENGE</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎲 <b>TABLE #<code>{match_id}</code></b>\n"
        f"💎 <b>Entry Fee:</b> <code>₹{amount}</code>\n"
        f"📜 <b>Rules:</b> <i>{rule_text}</i>\n"
        f" Host:</b> <b>{display_name(u)}</b>\n"
        f"⚔️ <b>Challenged:</b> <b>{opp_pname}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ Sirf challenged player hi join kar sakta hai."
    )
    kb = InlineKeyboardMarkup()
    kb.add(
        InlineKeyboardButton("⚔️ Accept Challenge", callback_data=f"join:{match_id}"),
        InlineKeyboardButton("🛑 Cancel", callback_data=f"cancel:{match_id}"),
    )
    bot.reply_to(message, card, reply_markup=kb)

@bot.message_handler(commands=["add", "cut"])
def cmd_balance_mod(message):
    parts = message.text.split(maxsplit=3)
    if len(parts) < 3 or not parts[2].isdigit():
        cmd_name = parts[0]
        bot.reply_to(message, f"⚠️ Usage: <code>{cmd_name} PlayerName 100</code>")
        return
    target_query = parts[1]
    amount = int(parts[2])
    is_add = parts[0] == "/add"

    uid, pname, curr_bal = find_user_by_name(target_query)
    if not uid:
        bot.reply_to(message, " not found. Ask player to type <code>/start</code> first.")
        return

    if not is_add and curr_bal < amount:
        bot.reply_to(message, f"❌ Cant cut <code>₹{amount}</code>. Current balance is only <code>₹{curr_bal}</code>.")
        return

    new_bal = curr_bal + amount if is_add else curr_bal - amount
    cursor.execute("UPDATE balances SET balance = ? WHERE user_id = ?", (new_bal, uid))
    conn.commit()

    action_text = "✅ <b>Added</b>" if is_add else "✂️ <b>Deducted</b>"
    bot.reply_to(
        message,
        f"{action_text} <code>₹{amount}</code> to <b>{pname}</b>'s wallet!\n"
        f"💰 New Balance: <code>₹{new_bal}</code>"
    )

@bot.callback_query_handler(func=lambda call: True)
def on_callback(call):
    data = call.data
    user = call.from_user

    if data == "wallet":
        w = get_wallet(user.id)
        if w:
            bot.answer_callback_query(call.id, f"{w['name']} — Wallet: ₹{w['balance']}", show_alert=True)
        return

    if data.startswith("join:"):
        match_id = int(data.split(":")[1])
        cursor.execute("""
            SELECT creator_id, creator_name, opponent_id, opponent_name, amount, status
            FROM matches WHERE match_id = ?
        """, (match_id,))
        row = cursor.fetchone()
        if not row:
            bot.answer_callback_query(call.id, "Table nahi mila.", show_alert=True)
            return
        c_id, c_name, opp_id, opp_name, amount, status = row
        if status != "OPEN":
            bot.answer_callback_query(call.id, "Yeh table ab OPEN nahi hai.", show_alert=True)
            return

        # Check if private challenge
        if opp_id and opp_id != user.id:
            bot.answer_callback_query(call.id, "Yeh challenge private hai, sirf challenged player hi aa sakta hai.", show_alert=True)
            return
        if not opp_id and c_id == user.id:
            bot.answer_callback_query(call.id, "Apna hi table join nahi kar sakte.", show_alert=True)
            return

        w_user = get_wallet(user.id)
        if not w_user or w_user["balance"] < amount:
            bot.answer_callback_query(call.id, f"❌ Balance kam hai! Required: ₹{amount}", show_alert=True)
            return

        ensure_user(user.id, display_name(user))
        cursor.execute("""
            UPDATE matches
            SET opponent_id = ?, opponent_name = ?, status = 'LIVE'
            WHERE match_id = ?
        """, (user.id, display_name(user), match_id))
        conn.commit()

        p1 = c_name
        p2 = opp_name or display_name(user)
        live_card = (
            f"🔥🌈 <b>{BRAND_NAME} — MATCH #<code>{match_id}</code></b> 🌈🔥\n"
            f"🟥🟧🟨🟩🟦🟪🟥🟧🟨🟩\n"
            f"🟡 <b>Status:</b> <code>LIVE</code>\n"
            f"💎 <b>Entry Fee:</b> <code>₹{amount}</code>\n"
            f"⚔️ <b>Players:</b> <b>{p1}</b>  🆚  <b>{p2}</b>\n"
            f"🟥🟧🟨🟩🟦🟪🟥🟧🟨🟩\n"
            f"🏁 Result ke liye winner ke msg par <code>/win {match_id}</code> reply karein."
        )
        try:
            bot.edit_message_text(live_card, chat_id=call.message.chat.id, message_id=call.message.message_id)
        except Exception:
            pass
        bot.answer_callback_query(call.id, f"{display_name(user)} joined! Match LIVE.")
        return

    if data.startswith("cancel:"):
        match_id = int(data.split(":")[1])
        cursor.execute("SELECT creator_id, status FROM matches WHERE match_id = ?", (match_id,))
        row = cursor.fetchone()
        if not row:
            bot.answer_callback_query(call.id, "Table nahi mila.", show_alert=True)
            return
        creator_id, status = row
        if user.id != creator_id:
            bot.answer_callback_query(call.id, "Sirf host table cancel kar sakta hai.", show_alert=True)
            return
        if status != "OPEN":
            bot.answer_callback_query(call.id, "LIVE match cancel nahi ho sakta.", show_alert=True)
            return
        cursor.execute("UPDATE matches SET status = 'CANCELLED' WHERE match_id = ?", (match_id,))
        conn.commit()
        try:
            bot.edit_message_text(
                f"🛑💜 <b>{BRAND_NAME}</b> — Table <code>#{match_id}</code> cancel ho gaya.",
                chat_id=call.message.chat.id, message_id=call.message.message_id,
            )
        except Exception:
            pass
        bot.answer_callback_query(call.id, "Table cancelled.")

@bot.message_handler(commands=["win"])
def cmd_win(message):
    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit():
        bot.reply_to(message, "⚠️ Usage: winner ke message par reply karke <code>/win 1</code>")
        return
    if not message.reply_to_message:
        bot.reply_to(message, "⚠️ Winner ke message par reply karke <code>/win &lt;id&gt;</code> bhejo.")
        return

    match_id = int(parts[1])
    winner = message.reply_to_message.from_user
    winner_name = display_name(winner)
    cursor.execute("""
        SELECT amount, creator_id, opponent_id, status FROM matches WHERE match_id = ?
    """, (match_id,))
    row = cursor.fetchone()
    if not row or row[3] == "CLOSED":
        bot.reply_to(message, "❌ Invalid ya already closed match.")
        return

    amount, creator_id, opponent_id, _ = row
    commission = max(1, round(amount * 0.10))
    payout = (amount * 2) - commission

    ensure_user(winner.id, winner_name)
    cursor.execute(
        "UPDATE balances SET balance = balance + ?, wins = wins + 1 WHERE user_id = ?",
        (payout, winner.id),
    )
    loser_id = opponent_id if winner.id == creator_id else creator_id
    if loser_id:
        cursor.execute(
            "UPDATE balances SET losses = losses + 1 WHERE user_id = ?",
            (loser_id,),
        )
    cursor.execute(
        "UPDATE matches SET status = 'CLOSED', winner_id = ? WHERE match_id = ?",
        (winner.id, match_id),
    )
    conn.commit()

    result_msg = (
        f"🏆🌈 <b>{BRAND_NAME} — RESULT #<code>{match_id}</code></b> 🌈🏆\n"
        f"🟨🟩🟦🟪🟨🟩🟦🟪🟨🟩\n"
        f"🥇 <b>Winner:</b> <b>{winner_name}</b>\n"
        f"💵 <b>Payout:</b> <code>₹{payout}</code>\n"
        f"🏦 <b>Commission (10%):</b> <code>₹{commission}</code>"
    )
    bot.reply_to(message, result_msg)

def main():
    init_db()
    threading.Thread(target=run_health_server, daemon=True).start()
    bot.infinity_polling(skip_pending=True, timeout=30, long_polling_timeout=25)

if __name__ == "__main__":
    main()
