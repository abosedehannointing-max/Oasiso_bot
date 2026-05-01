import asyncio
import os
import tempfile
import logging
from io import BytesIO
from pathlib import Path

from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    filters, ContextTypes
)
from PIL import Image
import img2pdf

# Setup logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Flask app for Render health checks
app = Flask(__name__)

@app.route('/')
@app.route('/health')
def health():
    return "OK", 200

# Bot Configuration
TOKEN = os.environ.get("BOT_TOKEN")
if not TOKEN:
    raise ValueError("No BOT_TOKEN found in environment variables")

# Store user images temporarily
user_images = {}

# Helper function to download image from Telegram
async def download_image(file_id, bot):
    """Download image from Telegram and return as PIL Image"""
    file = await bot.get_file(file_id)
    image_bytes = BytesIO()
    await file.download_to_memory(image_bytes)
    image_bytes.seek(0)
    
    img = Image.open(image_bytes)
    
    # Convert RGBA to RGB (for PNG with transparency)
    if img.mode in ('RGBA', 'LA', 'P'):
        rgb_img = Image.new('RGB', img.size, (255, 255, 255))
        rgb_img.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
        img = rgb_img
    elif img.mode != 'RGB':
        img = img.convert('RGB')
    
    return img

# Helper function to create PDF from images
def create_pdf_from_images(images, output_path):
    """Create PDF file from list of PIL Images"""
    image_bytes_list = []
    for img in images:
        img_byte_arr = BytesIO()
        img.save(img_byte_arr, format='JPEG', quality=95)
        image_bytes_list.append(img_byte_arr.getvalue())
    
    with open(output_path, 'wb') as f:
        f.write(img2pdf.convert(image_bytes_list))

# /start command
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    welcome_message = (
        "📸 *Welcome to Image to PDF Bot!*\n\n"
        "Send me one or more images, and I'll convert them into a single PDF file.\n\n"
        "*How to use:*\n"
        "1. Send me multiple images\n"
        "2. When done, click the \"📄 Generate PDF\" button\n"
        "3. I'll send you the combined PDF\n\n"
        "*Commands:*\n"
        "/start - Show this menu\n"
        "/clear - Clear all uploaded images\n"
        "/cancel - Cancel current operation"
    )
    await update.message.reply_text(welcome_message, parse_mode='Markdown')

# /clear command
async def clear(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id in user_images:
        user_images[user_id] = []
        await update.message.reply_text("✅ Cleared all your images! Send new images to create a PDF.")
    else:
        await update.message.reply_text("You don't have any images stored yet. Send me some images!")

# /cancel command
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id in user_images:
        user_images[user_id] = []
    await update.message.reply_text("❌ Cancelled. Your images have been cleared.")

# Handle image messages
async def handle_image(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    if update.message.photo:
        file_id = update.message.photo[-1].file_id
    elif update.message.document and update.message.document.mime_type.startswith('image/'):
        file_id = update.message.document.file_id
    else:
        await update.message.reply_text("Please send an image file (JPG, PNG, JPEG)")
        return
    
    if user_id not in user_images:
        user_images[user_id] = []
    
    user_images[user_id].append(file_id)
    
    keyboard = [
        [InlineKeyboardButton("📄 Generate PDF", callback_data="generate")],
        [InlineKeyboardButton("🗑 Clear All", callback_data="clear")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    count = len(user_images[user_id])
    await update.message.reply_text(
        f"✅ Image received! You have {count} image(s) ready.\n\n"
        f"Click 'Generate PDF' when you're done adding images.",
        reply_markup=reply_markup
    )

# Handle button callbacks
async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    action = query.data
    
    if action == "generate":
        if user_id not in user_images or not user_images[user_id]:
            await query.edit_message_text("⚠️ You haven't sent any images yet. Send me some images first!")
            return
        
        await query.edit_message_text("🔄 Processing your images... Please wait.")
        
        try:
            images = []
            for file_id in user_images[user_id]:
                img = await download_image(file_id, context.bot)
                images.append(img)
            
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                create_pdf_from_images(images, tmp.name)
                tmp_path = tmp.name
            
            with open(tmp_path, 'rb') as pdf_file:
                await context.bot.send_document(
                    chat_id=user_id,
                    document=pdf_file,
                    filename=f"converted_{user_id}.pdf",
                    caption=f"✅ Here's your PDF with {len(images)} page(s)!"
                )
            
            os.unlink(tmp_path)
            user_images[user_id] = []
            
        except Exception as e:
            logger.error(f"Error creating PDF: {e}")
            await context.bot.send_message(
                chat_id=user_id,
                text="❌ Sorry, an error occurred while creating your PDF. Please try again."
            )
    
    elif action == "clear":
        if user_id in user_images:
            user_images[user_id] = []
        await query.edit_message_text("🗑 All images cleared. Send me new images to create a PDF.")

# Handle plain text messages
async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Please send me images (photos or image files).\n\n"
        "Use /start to see available commands."
    )

# ========== FIXED MAIN FUNCTION FOR PYTHON 3.14 ==========
def main():
    """Start the bot with proper asyncio handling for Python 3.14"""
    # Create application
    application = Application.builder().token(TOKEN).build()
    
    # Add handlers
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("clear", clear))
    application.add_handler(CommandHandler("cancel", cancel))
    application.add_handler(MessageHandler(filters.PHOTO, handle_image))
    application.add_handler(MessageHandler(filters.Document.IMAGE, handle_image))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    application.add_handler(CallbackQueryHandler(handle_callback))
    
    # IMPORTANT: Use asyncio.run() with a new event loop for Python 3.14
    async def run_bot():
        # Initialize the application
        await application.initialize()
        await application.start()
        
        # Start polling
        await application.updater.start_polling()
        
        # Keep the bot running
        try:
            while True:
                await asyncio.sleep(3600)  # Sleep for an hour
        except asyncio.CancelledError:
            pass
        finally:
            await application.updater.stop()
            await application.stop()
            await application.shutdown()
    
    # Run the async function
    asyncio.run(run_bot())

if __name__ == "__main__":
    # Start Flask in a separate thread for health checks
    from threading import Thread
    
    def run_flask():
        port = int(os.environ.get("PORT", 5000))
        app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
    
    flask_thread = Thread(target=run_flask, daemon=True)
    flask_thread.start()
    
    # Start the bot
    main()
