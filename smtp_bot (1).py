import logging
import sqlite3
import requests
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)

# ==================== CONFIG ====================
BOT_TOKEN = "9172533842:AAEKN3Cvi4tuYdl1lBXENf3h8ZDubaLHYvQ"
NOWPAYMENTS_API_KEY = "Q15Z4F7-78FM306-HGBVNTQ-EWDG9K4"
IPN_SECRET = "Ld8VGk86DXn2lXkMrTQPR/Vcr/dHMXOl"
ADMIN_ID = 5756404880
BOT_USERNAME = "Glumstorebot"

PRICES = {
    "GMX": 2.00,
    "GMAIL": 3.14
}

# ==================== DATABASE ====================
def init_db():
    conn = sqlite3.connect("smtps.db")
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS smtps (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        type TEXT, host TEXT, port TEXT, username TEXT, password TEXT,
        sold INTEGER DEFAULT 0, created_at TEXT
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER, smtp_ids TEXT, payment_id TEXT,
        total REAL, status TEXT DEFAULT 'waiting', created_at TEXT
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        balance REAL DEFAULT 0,
        purchases INTEGER DEFAULT 0
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS topups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        amount REAL,
        order_id TEXT,
        status TEXT DEFAULT 'pending',
        created_at TEXT
    )""")
    conn.commit()
    conn.close()

init_db()

def get_user(user_id):
    conn = sqlite3.connect("smtps.db")
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
    c.execute("SELECT balance, purchases FROM users WHERE user_id = ?", (user_id,))
    row = c.fetchone()
    conn.commit()
    conn.close()
    return row

def add_balance(user_id, amount):
    conn = sqlite3.connect("smtps.db")
    c = conn.cursor()
    c.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, user_id))
    conn.commit()
    conn.close()

# ==================== NOWPayments ====================
def create_payment(amount, order_id, description):
    url = "https://api.nowpayments.io/v1/invoice"
    headers = {"x-api-key": NOWPAYMENTS_API_KEY}
    data = {
        "price_amount": amount,
        "price_currency": "usd",
        "order_id": str(order_id),
        "order_description": description,
        "success_url": f"https://t.me/{BOT_USERNAME}",
        "cancel_url": f"https://t.me/{BOT_USERNAME}"
    }
    r = requests.post(url, json=data, headers=headers)
    return r.json()

def check_topup_by_order(order_id):
    """List payments and find one matching our order_id"""
    url = "https://api.nowpayments.io/v1/payment/"
    headers = {"x-api-key": NOWPAYMENTS_API_KEY}
    params = {"limit": 50, "sortBy": "created_at", "orderBy": "desc"}
    try:
        r = requests.get(url, headers=headers, params=params)
        data = r.json()
        payments = data.get("data", []) if isinstance(data, dict) else []
        for p in payments:
            if str(p.get("order_id")) == str(order_id):
                return p
    except Exception as e:
        logger.error(f"List payments failed: {e}")
    return None

# ==================== BOT ====================
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

user_carts = {}
awaiting_qty = {}
awaiting_topup = {}

def main_menu(user_id):
    balance, purchases = get_user(user_id)
    text = (
        "🛡 Welcome to the bot!\n\n"
        f"🆔 ID: {user_id}\n\n"
        f"🏦 Balance: {balance:.2f}$\n\n"
        f"💼 Purchases made: {purchases}"
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("💳 Check Payment ID", callback_data="check_pid")],
        [InlineKeyboardButton("🔄 Refresh Balance", callback_data="refresh")],
        [InlineKeyboardButton("🛒 Catalog", callback_data="catalog")],
        [InlineKeyboardButton("💰 Top up balance", callback_data="topup"),
         InlineKeyboardButton("🏷 History", callback_data="history")],
        [InlineKeyboardButton("📖 Referral system", callback_data="referral"),
         InlineKeyboardButton("🎁 Promo code", callback_data="promo")],
        [InlineKeyboardButton("⚙️ Settings", callback_data="settings"),
         InlineKeyboardButton("✍️ Create IAM", callback_data="iam")],
        [InlineKeyboardButton("📤 Turnkey Newsletter Service", callback_data="newsletter")],
        [InlineKeyboardButton("🔥 MAILER", callback_data="mailer"),
         InlineKeyboardButton("🤖 Support", callback_data="support")]
    ])
    return text, keyboard

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text, keyboard = main_menu(user_id)
    if update.message:
        await update.message.reply_text(text, reply_markup=keyboard)
    else:
        await update.callback_query.edit_message_text(text, reply_markup=keyboard)

awaiting_pid = {}

async def button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = query.from_user.id

    if data == "refresh":
        conn = sqlite3.connect("smtps.db")
        c = conn.cursor()
        c.execute("SELECT id, amount, order_id FROM topups WHERE user_id = ? AND status = 'pending'", (user_id,))
        pending = c.fetchall()
        
        if not pending:
            balance, _ = get_user(user_id)
            await query.edit_message_text(
                f"No pending top-ups found.\n\nCurrent balance: **${balance:.2f}**",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back", callback_data="back")]]),
                parse_mode="Markdown"
            )
            conn.close()
            return

        credited = 0
        debug_info = ""
        for tid, amount, order_ref in pending:
            payment = None
            try:
                url = "https://api.nowpayments.io/v1/payment/"
                headers = {"x-api-key": NOWPAYMENTS_API_KEY}
                r = requests.get(url, headers=headers, params={"limit": 50})
                data = r.json()
                payments = data.get("data", []) if isinstance(data, dict) else []
                
                debug_info += f"Looking for order: {order_ref}\nAPI returned {len(payments)} payments\n"
                
                for p in payments:
                    if str(p.get("order_id")) == str(order_ref):
                        payment = p
                        break
            except Exception as e:
                debug_info += f"API error: {e}\n"
                continue

            if payment:
                pay_status = str(payment.get("payment_status", "unknown")).lower()
                debug_info += f"Found: {pay_status}\n"
                if pay_status in ("finished", "confirmed", "sending", "paid"):
                    c.execute("UPDATE topups SET status = 'paid' WHERE id = ?", (tid,))
                    c.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, user_id))
                    credited += amount
            else:
                debug_info += "Not found in recent payments\n"
        
        conn.commit()
        conn.close()

        balance, _ = get_user(user_id)
        msg = f"🔄 Refresh complete\n\nBalance: **${balance:.2f}**"
        if credited > 0:
            msg += f"\n✅ Credited: ${credited:.2f}"
        if debug_info:
            msg += f"\n\nDebug:\n{debug_info}"
        
        await query.edit_message_text(
            msg,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back", callback_data="back")]]),
            parse_mode="Markdown"
        )

    elif data == "check_pid":
        awaiting_pid[user_id] = True
        await query.edit_message_text("Send the Payment ID from NOWPayments\n\nExample: 6439887318")

    elif data == "topup":
        awaiting_topup[user_id] = True
        await query.edit_message_text("💰 Enter amount to top up (minimum $1):\n\nExample: 10 or 25.50")

    elif data == "catalog":
        keyboard = [
            [InlineKeyboardButton("GMX SMTP — $2.00", callback_data="cat_GMX")],
            [InlineKeyboardButton("Gmail SMTP — $3.14", callback_data="cat_GMAIL")],
            [InlineKeyboardButton("◀️ Back", callback_data="back")]
        ]
        await query.edit_message_text("📚 Categories:", reply_markup=InlineKeyboardMarkup(keyboard))

    elif data.startswith("cat_"):
        typ = data.split("_", 1)[1]
        conn = sqlite3.connect("smtps.db")
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM smtps WHERE type=? AND sold=0", (typ,))
        count = c.fetchone()[0]
        conn.close()
        price = PRICES.get(typ, 0)
        keyboard = [
            [InlineKeyboardButton(f"Buy {typ} (${price}) — {count} left", callback_data=f"select_{typ}")],
            [InlineKeyboardButton("◀️ Back", callback_data="catalog")]
        ]
        await query.edit_message_text(f"{typ} SMTP\nPrice: ${price}\nIn stock: {count}", reply_markup=InlineKeyboardMarkup(keyboard))

    elif data.startswith("select_"):
        typ = data.split("_", 1)[1]
        awaiting_qty[user_id] = typ
        await query.edit_message_text(f"How many {typ} do you want?\nSend a number:")

    elif data == "history":
        conn = sqlite3.connect("smtps.db")
        c = conn.cursor()
        c.execute("SELECT id, status, total FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 8", (user_id,))
        rows = c.fetchall()
        conn.close()
        text = "🏷 Your orders:\n\n" + ("\n".join([f"#{r[0]} | {r[1]} | ${r[2]:.2f}" for r in rows]) or "No orders yet.")
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back", callback_data="back")]]))

    elif data == "clear":
        user_carts.pop(user_id, None)
        await query.edit_message_text("Cart cleared.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back", callback_data="back")]]))

    elif data == "back":
        user_carts.pop(user_id, None)  # clear cart on back
        text, keyboard = main_menu(user_id)
        await query.edit_message_text(text, reply_markup=keyboard)

    else:
        await query.edit_message_text("Coming soon.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back", callback_data="back")]]))

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text = update.message.text.strip()

    # Check by Payment ID
    if user_id in awaiting_pid:
        awaiting_pid.pop(user_id)
        pid = text.strip()
        try:
            url = f"https://api.nowpayments.io/v1/payment/{pid}"
            headers = {"x-api-key": NOWPAYMENTS_API_KEY}
            r = requests.get(url, headers=headers)
            payment = r.json()
            
            if isinstance(payment, dict) and payment.get("payment_id"):
                status = str(payment.get("payment_status", "")).lower()
                amount = float(payment.get("price_amount", 0))
                if status in ("finished", "confirmed", "sending", "paid"):
                    add_balance(user_id, amount)
                    balance, _ = get_user(user_id)
                    await update.message.reply_text(f"✅ Credited ${amount:.2f}\nNew balance: ${balance:.2f}")
                else:
                    await update.message.reply_text(f"Payment status: {status}\nNot finished yet.")
            else:
                await update.message.reply_text("Payment ID not found or invalid.")
        except Exception as e:
            await update.message.reply_text(f"Error: {e}")
        return

    # Top-up amount
    if user_id in awaiting_topup:
        awaiting_topup.pop(user_id)
        try:
            amount = float(text)
            if amount < 1 or amount > 1000:
                raise ValueError
        except:
            await update.message.reply_text("Invalid amount. Enter a number between 1 and 1000.")
            awaiting_topup[user_id] = True
            return

        order_ref = f"topup_{user_id}_{int(datetime.now().timestamp())}"
        payment = create_payment(amount, order_ref, "Balance Top-up")
        if "invoice_url" in payment:
            conn = sqlite3.connect("smtps.db")
            c = conn.cursor()
            c.execute("INSERT INTO topups (user_id, amount, order_id, created_at) VALUES (?,?,?,?)",
                      (user_id, amount, order_ref, datetime.now().isoformat()))
            conn.commit()
            conn.close()

            keyboard = [[InlineKeyboardButton("💳 Pay Now", url=payment["invoice_url"])]]
            await update.message.reply_text(
                f"Top up **${amount:.2f}**\n\nAfter paying, go back to the bot and tap **🔄 Refresh Balance**.",
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode="Markdown"
            )
        else:
            await update.message.reply_text("Failed to create payment. Try again later.")
        return

    # Quantity
    if user_id in awaiting_qty:
        typ = awaiting_qty.pop(user_id)
        try:
            qty = int(text)
            if qty < 1 or qty > 100:
                raise ValueError
        except:
            await update.message.reply_text("Please send a valid number (1-100).")
            awaiting_qty[user_id] = typ
            return

        conn = sqlite3.connect("smtps.db")
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM smtps WHERE type=? AND sold=0", (typ,))
        available = c.fetchone()[0]
        conn.close()

        if qty > available:
            await update.message.reply_text(f"Only {available} available.")
            awaiting_qty[user_id] = typ
            return

        if user_id not in user_carts:
            user_carts[user_id] = {}
        user_carts[user_id][typ] = user_carts[user_id].get(typ, 0) + qty

        total = sum(PRICES.get(t, 0) * q for t, q in user_carts[user_id].items())
        msg = "Cart:\n" + "\n".join([f"• {t} x{q}" for t, q in user_carts[user_id].items()]) + f"\n\nTotal: ${total:.2f}"
        keyboard = [
            [InlineKeyboardButton("✅ Checkout (pay with balance or crypto)", callback_data="checkout")],
            [InlineKeyboardButton("❌ Clear cart", callback_data="clear")],
            [InlineKeyboardButton("◀️ Back", callback_data="catalog")]
        ]
        await update.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(keyboard))
        return

    # Admin bulk upload
    if user_id == ADMIN_ID and "|" in text:
        lines = [l.strip() for l in text.splitlines() if "|" in l]
        success = 0
        conn = sqlite3.connect("smtps.db")
        c = conn.cursor()
        for line in lines:
            parts = [p.strip() for p in line.split("|")]
            if len(parts) == 5:
                typ = parts[0].upper()
                if typ in PRICES:
                    c.execute("INSERT INTO smtps (type,host,port,username,password,created_at) VALUES (?,?,?,?,?,?)",
                              (typ, parts[1], parts[2], parts[3], parts[4], datetime.now().isoformat()))
                    success += 1
        conn.commit()
        conn.close()
        await update.message.reply_text(f"✅ Uploaded {success} SMTPs")

def main():
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    logger.info("Bot started")
    app.run_polling()

if __name__ == "__main__":
    main()
