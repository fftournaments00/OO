import asyncio
import logging
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
import os
import re
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes

# Only print critical/important warnings to keep the terminal perfectly clean
logging.basicConfig(format='%(asctime)s - %(levelname)s - %(message)s', level=logging.WARNING)

# Configured Credentials
BOT_TOKEN = "8300643776:AAE6yL4dVQCEDNJKVKg5yyTbYSYmf1A7S60"
CHANNEL_ID = -1003777354316  
CHANNEL_USERNAME = "petwal_extracts_official" 

# --- RENDER/TRANGER BUSTER: WEB SERVER TO KEEP ALIVE ---
class HealthCheckServer(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/html")
        self.end_headers()
        self.wfile.write(b"Petwal Extracts Bot is Alive and Running 24/7!")

def run_health_server():
    port = int(os.environ.get("PORT", 8000))
    server = HTTPServer(("0.0.0.0", port), HealthCheckServer)
    print(f"📡 Health Server started on port {port}")
    server.serve_forever()

# --- DEVELOPER DATABASE ARCHITECTURE (WAL MODE) ---
def get_db_connection():
    conn = sqlite3.connect("bot_data.db", timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS videos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            search_key TEXT,
            variant_key TEXT,
            file_id TEXT,
            file_size TEXT,
            full_title TEXT,
            UNIQUE(search_key, variant_key) ON CONFLICT REPLACE
        )
    """)
    conn.commit()
    conn.close()
    print("💾 Database System Initialized with WAL Mode Optimization.")

def save_video_to_db(search_key, variant_key, file_id, file_size, full_title):
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            INSERT OR REPLACE INTO videos (search_key, variant_key, file_id, file_size, full_title)
            VALUES (?, ?, ?, ?, ?)
        """, (search_key.lower().strip(), variant_key, file_id, file_size, full_title.strip()))
        conn.commit()
    except Exception as e:
        print(f"❌ DB Write Error: {e}")
    finally:
        conn.close()

# ADVANCED SEPARATED WORDS SEARCH SYSTEM
def search_videos_from_db(user_query):
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        # Fetching row ID too to avoid text-payload bugs in inline buttons
        cursor.execute("SELECT id, search_key, variant_key, file_id, file_size, full_title FROM videos")
        rows = cursor.fetchall()
    except Exception as e:
        print(f"❌ DB Read Error: {e}")
        rows = []
    finally:
        conn.close()
    
    matches = []
    query_words = [w for w in re.split(r'[\s\-/\\|._]+', user_query.lower().strip()) if w]
    
    if not query_words:
        return matches

    for row in rows:
        db_id, db_key, variant_key, file_id, file_size, full_title = row
        
        # Checking word by word
        all_words_match = True
        for word in query_words:
            if word not in db_key:
                all_words_match = False
                break
                
        if all_words_match:
            matches.append({
                "id": db_id,
                "search_key": db_key,
                "variant_key": variant_key,
                "file_id": file_id,
                "size": file_size,
                "full_title": full_title
            })
    return matches

def get_video_by_id(video_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT file_id, full_title, file_size FROM videos WHERE id = ?", (video_id,))
        row = cursor.fetchone()
    except Exception as e:
        print(f"❌ DB Fetch Error by ID: {e}")
        row = None
    finally:
        conn.close()
    return row

def get_readable_file_size(size_in_bytes) -> str:
    if not size_in_bytes:
        return "Unknown"
    if isinstance(size_in_bytes, str):
        return size_in_bytes
    try:
        size_float = float(size_in_bytes)
        for unit in ['Bytes', 'KB', 'MB', 'GB']:
            if size_float < 1024.0:
                return f"{size_float:.1f} {unit}"
            size_float /= 1024.0
        return f"{size_float:.1f} GB"
    except Exception:
        return "Unknown"

def process_and_index_caption(raw_caption, file_id, file_size_bytes):
    if not raw_caption:
        return
    first_line = raw_caption.split('\n')[0].strip()
    if not first_line:
        return
        
    search_target = first_line.lower()
    readable_size = get_readable_file_size(file_size_bytes)
    
    resolution = "HD"
    for quality in ["720p", "1080p", "2k", "4k", "blu-ray", "bluray"]:
        if quality in first_line.lower():
            resolution = quality.upper()
            break
            
    variant_key = f"{resolution}_{readable_size.replace(' ', '')}"
    save_video_to_db(search_target, variant_key, file_id, readable_size, first_line)

# --- AUTO-DELETION MANAGEMENT SYSTEMS ---
async def system_message_purger(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int, delay: int = 120):
    await asyncio.sleep(delay)
    try:
        await context.bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        pass

async def video_file_purger(context: ContextTypes.DEFAULT_TYPE, chat_id: int, video_msg_id: int):
    await asyncio.sleep(120)
    try:
        await context.bot.delete_message(chat_id=chat_id, message_id=video_msg_id)
        alert = await context.bot.send_message(
            chat_id=chat_id,
            text="⏳ *Notice:* The movie link/file has been removed automatically for security and copyright protection. Search again to request access.",
            parse_mode="Markdown"
        )
        asyncio.create_task(system_message_purger(context, chat_id, alert.message_id, delay=30))
    except Exception:
        pass

# Subscription Gateway Check
async def is_user_subscribed(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> bool:
    try:
        member = await context.bot.get_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
        if member.status in ['creator', 'administrator', 'member']:
            return True
        return False
    except Exception:
        return False

# Welcome Interface Core Layout
async def send_welcome_menu(context: ContextTypes.DEFAULT_TYPE, chat_id: int):
    caption_text = "✨ *Welcome to Petwal Extracts!* ✨\n\n🍿 Type the correct name of any movie or web series below to get your download links instantly.\n\n👉 *Example:* `Pushpa 2` or `Avatar`"
    try:
        msg = await context.bot.copy_message(
            chat_id=chat_id,
            from_chat_id=CHANNEL_ID,
            message_id=10,
            caption=caption_text,
            parse_mode="Markdown"
        )
        asyncio.create_task(system_message_purger(context, chat_id, msg.message_id))
    except Exception:
        msg = await context.bot.send_message(chat_id=chat_id, text=caption_text, parse_mode="Markdown")
        asyncio.create_task(system_message_purger(context, chat_id, msg.message_id))

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    
    if await is_user_subscribed(context, user_id):
        await send_welcome_menu(context, chat_id)
    else:
        keyboard = [
            [InlineKeyboardButton(text="📢 Join Official Channel", url=f"https://t.me/{CHANNEL_USERNAME}")],
            [InlineKeyboardButton(text="🔄 Click to Verify", callback_data="verify_sub")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        msg = await update.message.reply_text(
            text="⚠️ *Access Restricted!*\n\nTo download movies, you must join our official updates channel first. Please join and click verify.",
            reply_markup=reply_markup,
            parse_mode="Markdown"
        )
        asyncio.create_task(system_message_purger(context, chat_id, msg.message_id))

# SILENT INDEPENDENT HISTORICAL SYNCHRONIZER
async def sync_historical_messages(ptb_application):
    print("⏳ System background historical synchronization running silently... Please wait.")
    bot_instance = ptb_application.bot
    
    for msg_id in range(1, 1500):
        try:
            forwarded_payload = await bot_instance.forward_message(
                chat_id=CHANNEL_ID, 
                from_chat_id=CHANNEL_ID, 
                message_id=msg_id,
                disable_notification=True
            )
            if forwarded_payload.video and forwarded_payload.caption:
                process_and_index_caption(
                    raw_caption=forwarded_payload.caption,
                    file_id=forwarded_payload.video.file_id,
                    file_size_bytes=forwarded_payload.video.file_size
                )
            await bot_instance.delete_message(chat_id=CHANNEL_ID, message_id=forwarded_payload.message_id)
            await asyncio.sleep(0.15)
        except Exception:
            continue
            
    print("📁 SUCCESS: Local background cache synchronization completed flawlessly!")

async def handle_callback_queries(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    
    if query.data == "verify_sub":
        if await is_user_subscribed(context, user_id):
            try:
                await query.delete_message()
            except Exception:
                pass
            await send_welcome_menu(context, chat_id)
        else:
            alert_msg = await context.bot.send_message(
                chat_id=chat_id,
                text="❌ Verification Failed! It seems you haven't joined the channel yet. Please click 'Join Official Channel' and try again."
            )
            asyncio.create_task(system_message_purger(context, chat_id, alert_msg.message_id, delay=10))
            
    elif query.data.startswith("dl|"):
        if not await is_user_subscribed(context, user_id):
            msg = await context.bot.send_message(chat_id=chat_id, text="⚠️ Please join our official channel to resume downloads.")
            asyncio.create_task(system_message_purger(context, chat_id, msg.message_id))
            return
            
        _, video_db_id = query.data.split("|")
        target_data = get_video_by_id(int(video_db_id))
        
        if target_data:
            file_id, full_title, file_size = target_data
            await query.edit_message_text(text="⚡ *Preparing your file... Please wait.*", parse_mode="Markdown")
            sent_video = await context.bot.send_video(
                chat_id=chat_id,
                video=file_id,
                caption=f"🎬 *Movie:* {full_title}\n📦 *Size:* {file_size}\n\n⚠️ *Important:* Forward this file to your 'Saved Messages' or another chat immediately! It will be deleted from this screen in 2 minutes for copyright protection.",
                parse_mode="Markdown"
            )
            asyncio.create_task(video_file_purger(context, chat_id, sent_video.message_id))
        else:
            msg = await query.edit_message_text(text="❌ Error: File link expired or no longer available.")
            asyncio.create_task(system_message_purger(context, chat_id, msg.message_id))

async def handle_user_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    
    if not await is_user_subscribed(context, user_id):
        keyboard = [
            [InlineKeyboardButton(text="📢 Join Official Channel", url=f"https://t.me/{CHANNEL_USERNAME}")],
            [InlineKeyboardButton(text="🔄 Click to Verify", callback_data="verify_sub")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        msg = await update.message.reply_text(
            text="⚠️ Please join our official updates channel before searching for movies.",
            reply_markup=reply_markup
        )
        asyncio.create_task(system_message_purger(context, chat_id, msg.message_id))
        return

    user_query = update.message.text.lower().strip()
    if user_query.startswith("bot "):
        user_query = user_query.replace("bot ", "", 1).strip()
        
    matched_results = search_videos_from_db(user_query)
    
    if not matched_results:
        msg = await update.message.reply_text("😔 *Sorry, movie not found!* \n\nPlease check the spelling or type just the main keyword (e.g., instead of 'Pushpa part 2 full movie', try just 'Pushpa').", parse_mode="Markdown")
        asyncio.create_task(system_message_purger(context, chat_id, msg.message_id))
        return
        
    keyboard = []
    for item in matched_results:
        # Using secure row primary key ID to map file distribution smoothly
        callback_payload = f"dl|{item['id']}"
        
        clean_title = item['full_title']
        if len(clean_title) > 30:
            clean_title = clean_title[:30] + "..."
            
        button_text = f"📥 [{item['size']}] 📁 {clean_title}"
        keyboard.append([InlineKeyboardButton(text=button_text, callback_data=callback_payload)])
        
    reply_markup = InlineKeyboardMarkup(keyboard)
    msg = await update.message.reply_text(
        text="🍿 *Movie files found! Select your preferred version below to start streaming/downloading:*",
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )
    asyncio.create_task(system_message_purger(context, chat_id, msg.message_id))

async def track_live_uploads(update: Update, context: ContextTypes.DEFAULT_TYPE):
    channel_post = update.channel_post
    if channel_post.video and channel_post.caption:
        process_and_index_caption(
            raw_caption=channel_post.caption,
            file_id=channel_post.video.file_id,
            file_size_bytes=channel_post.video.file_size
        )

async def start_bot_app():
    init_db()
    
    threading.Thread(target=run_health_server, daemon=True).start()
    
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(handle_callback_queries))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_user_search))
    app.add_handler(MessageHandler(filters.ChatType.CHANNEL, track_live_uploads))
    
    await app.initialize()
    asyncio.create_task(sync_historical_messages(app))
    
    print("✨ Petwal Extracts: System running smoothly on master professional mode.")
    await app.start()
    await app.updater.start_polling()
    
    while True:
        await asyncio.sleep(3600)

if __name__ == "__main__":
    try:
        asyncio.run(start_bot_app())
    except (KeyboardInterrupt, SystemExit):
        print("\n🛑 Bot stopped successfully.")