import asyncio
import logging
import os

import asyncpg
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}
APP_NAME = "TA’LIM NAZORATI"

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("talim-nazorati")


class AdminFlow(StatesGroup):
    waiting_apk = State()
    waiting_apk_version = State()
    waiting_apk_notes = State()
    waiting_description = State()
    waiting_start_message = State()
    waiting_media = State()
    waiting_announcement = State()
    waiting_broadcast = State()


pool: asyncpg.Pool | None = None


async def init_db():
    global pool
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL environment variable is missing")
    db_url = DATABASE_URL.replace("postgres://", "postgresql://", 1)
    pool = await asyncpg.create_pool(
        db_url, min_size=1, max_size=5, command_timeout=30,
        ssl="require" if "localhost" not in db_url else None
    )
    async with pool.acquire() as con:
        await con.execute("""
        CREATE TABLE IF NOT EXISTS users (
            telegram_id BIGINT PRIMARY KEY, username TEXT, first_name TEXT,
            joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_seen TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS app_media (
            id BIGSERIAL PRIMARY KEY, file_id TEXT NOT NULL, media_type TEXT NOT NULL,
            caption TEXT DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE TABLE IF NOT EXISTS announcements (
            id BIGSERIAL PRIMARY KEY, text TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE TABLE IF NOT EXISTS app_releases (
            id BIGSERIAL PRIMARY KEY, version TEXT NOT NULL, notes TEXT DEFAULT '',
            file_id TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """)
        await con.execute(
            "INSERT INTO settings(key,value) VALUES('description',$1) ON CONFLICT(key) DO NOTHING",
            "TA’LIM NAZORATI — ta’lim markazlari uchun boshqaruv ilovasi."
        )
        await con.execute(
            "INSERT INTO settings(key,value) VALUES('version','1.0.0') ON CONFLICT(key) DO NOTHING"
        )
        await con.execute(
            "INSERT INTO settings(key,value) VALUES('welcome_text',$1) ON CONFLICT(key) DO NOTHING",
            "🌟 <b>TA’LIM NAZORATI</b>\\n\\nTa’lim markazingiz ish jarayonlarini zamonaviy boshqarishga yordam beruvchi ilova.\\n\\nQuyidagi menyudan kerakli bo‘limni tanlang 👇"
        )


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


async def get_setting(key: str, default: str = "") -> str:
    async with pool.acquire() as con:
        value = await con.fetchval("SELECT value FROM settings WHERE key=$1", key)
    return value if value is not None else default


async def set_setting(key: str, value: str):
    async with pool.acquire() as con:
        await con.execute(
            "INSERT INTO settings(key,value) VALUES($1,$2) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value",
            key, value
        )


def home_keyboard(admin: bool = False) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🟢 📲 Ilovani yuklab olish", callback_data="download")
    kb.button(text="🔵 ✨ Imkoniyatlar", callback_data="features")
    kb.button(text="🟣 🖼 Galereya", callback_data="gallery")
    kb.button(text="🟠 🆕 Yangiliklar", callback_data="news")
    kb.button(text="🔷 ℹ️ Ilova haqida", callback_data="about")
    kb.button(text="💬 Yordam markazi", callback_data="help")
    if admin:
        kb.button(text="⚙️ Admin panel", callback_data="admin")
    kb.adjust(1, 2, 2, 1, 1)
    return kb.as_markup()


def back_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Bosh menyu", callback_data="home")]
    ])


def admin_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="📤 APK yuklash / yangilash", callback_data="adm_apk")
    kb.button(text="📝 Ilova tavsifini o‘zgartirish", callback_data="adm_desc")
    kb.button(text="👋 Start xabarini sozlash", callback_data="adm_startmsg")
    kb.button(text="🖼 Rasm yoki video qo‘shish", callback_data="adm_media")
    kb.button(text="📢 E’lon joylash", callback_data="adm_announce")
    kb.button(text="✉️ Barchaga xabar yuborish", callback_data="adm_broadcast")
    kb.button(text="📊 Statistika", callback_data="adm_stats")
    kb.button(text="⬅️ Bosh menyu", callback_data="home")
    kb.adjust(1)
    return kb.as_markup()


async def register_user(message: Message):
    u = message.from_user
    async with pool.acquire() as con:
        await con.execute("""
        INSERT INTO users(telegram_id,username,first_name,last_seen) VALUES($1,$2,$3,NOW())
        ON CONFLICT(telegram_id) DO UPDATE SET username=EXCLUDED.username,
        first_name=EXCLUDED.first_name,last_seen=NOW()
        """, u.id, u.username, u.first_name)


async def send_home(target):
    admin = is_admin(target.from_user.id)
    body = await get_setting("welcome_text")
    if not body:
        body = f"🌟 <b>{APP_NAME}</b>\n\nTa’lim markazingiz ish jarayonlarini zamonaviy boshqarishga yordam beruvchi ilova.\n\nQuyidagi menyudan kerakli bo‘limni tanlang 👇"
    if isinstance(target, CallbackQuery):
        await target.message.edit_text(body, reply_markup=home_keyboard(admin))
        await target.answer()
    else:
        await target.answer(body, reply_markup=home_keyboard(admin))


async def start_handler(message: Message):
    await register_user(message)
    await send_home(message)


async def home_callback(call: CallbackQuery):
    await send_home(call)


async def download_callback(call: CallbackQuery):
    async with pool.acquire() as con:
        release = await con.fetchrow("SELECT version,notes,file_id FROM app_releases ORDER BY id DESC LIMIT 1")
    if not release:
        await call.answer("APK hali admin tomonidan joylanmagan.", show_alert=True)
        return
    caption = f"📲 <b>{APP_NAME}</b>\n🔖 Versiya: <code>{release['version']}</code>\n\n{release['notes'] or 'Ilovaning so‘nggi versiyasi.'}"
    await call.message.answer_document(release["file_id"], caption=caption, reply_markup=back_keyboard())
    await call.answer("APK yuborildi")


async def features_callback(call: CallbackQuery):
    await call.message.edit_text(
        "✨ <b>TA’LIM NAZORATI imkoniyatlari</b>\n\n"
        "👨‍🏫 Ustozlar va o‘quvchilarni boshqarish\n"
        "📚 Bilimni baholash va testlarni tekshirish\n"
        "📈 Rasch tahlili\n🗓 Davomat nazorati\n"
        "📝 Uy vazifalarini baholash\n💳 Oylik to‘lovlarni hisobga olish\n\n"
        "Funksiyalar ilovaning amaldagi versiyasiga bog‘liq.",
        reply_markup=back_keyboard()
    )
    await call.answer()


async def about_callback(call: CallbackQuery):
    desc = await get_setting("description")
    version = await get_setting("version", "—")
    await call.message.edit_text(
        f"ℹ️ <b>{APP_NAME}</b>\n\n{desc}\n\n🔖 E’lon qilingan versiya: <code>{version}</code>",
        reply_markup=back_keyboard()
    )
    await call.answer()


async def gallery_callback(call: CallbackQuery):
    async with pool.acquire() as con:
        media = await con.fetch("SELECT file_id,media_type,caption FROM app_media ORDER BY id DESC LIMIT 10")
    if not media:
        await call.answer("Galereyaga hali material qo‘shilmagan.", show_alert=True)
        return
    await call.message.answer("🖼 <b>Ilova galereyasi</b>")
    for item in reversed(media):
        if item["media_type"] == "photo":
            await call.message.answer_photo(item["file_id"], caption=item["caption"] or None)
        else:
            await call.message.answer_video(item["file_id"], caption=item["caption"] or None)
    await call.message.answer("Menyu:", reply_markup=back_keyboard())
    await call.answer()


async def news_callback(call: CallbackQuery):
    async with pool.acquire() as con:
        rows = await con.fetch("SELECT text,created_at FROM announcements ORDER BY id DESC LIMIT 8")
    body = "\n\n".join(f"📌 <b>{r['created_at'].strftime('%d.%m.%Y')}</b>\n{r['text']}" for r in rows)
    await call.message.edit_text(f"🆕 <b>Yangiliklar</b>\n\n{body or 'Hozircha yangiliklar yo‘q.'}", reply_markup=back_keyboard())
    await call.answer()


async def help_callback(call: CallbackQuery):
    await call.message.edit_text(
        "💬 <b>Yordam</b>\n\nSavolingizni bot adminiga yuborish uchun admin bilan bog‘laning.",
        reply_markup=back_keyboard()
    )
    await call.answer()


async def admin_callback(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Ruxsat yo‘q.", show_alert=True)
        return
    await call.message.edit_text("⚙️ <b>Admin panel</b>\nKerakli amalni tanlang:", reply_markup=admin_keyboard())
    await call.answer()


async def ask_state(call, state, new_state, prompt):
    if not is_admin(call.from_user.id):
        await call.answer("Ruxsat yo‘q.", show_alert=True)
        return
    await state.set_state(new_state)
    await call.message.answer(prompt, reply_markup=back_keyboard())
    await call.answer()


async def apk_start(call, state):
    await ask_state(call, state, AdminFlow.waiting_apk, "📤 APK faylini Document sifatida yuboring.")
async def description_start(call, state):
    await ask_state(call, state, AdminFlow.waiting_description, "📝 Yangi ilova tavsifini yuboring.")
async def start_message_start(call, state):
    await ask_state(call, state, AdminFlow.waiting_start_message, "👋 Yangi /start xabarini yuboring. HTML formatlash mumkin.")
async def media_start(call, state):
    await ask_state(call, state, AdminFlow.waiting_media, "🖼 Rasm yoki 🎬 videoni yuboring. Caption sifatida izoh yozishingiz mumkin.")
async def announcement_start(call, state):
    await ask_state(call, state, AdminFlow.waiting_announcement, "📢 E’lon matnini yuboring.")
async def broadcast_start(call, state):
    await ask_state(call, state, AdminFlow.waiting_broadcast, "✉️ Barcha bot foydalanuvchilariga yuboriladigan xabarni yuboring.")


async def receive_apk(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.document or not (message.document.file_name or "").lower().endswith(".apk"):
        await message.answer("Iltimos, .apk faylini Document sifatida yuboring.")
        return
    await state.update_data(file_id=message.document.file_id)
    await message.answer("🔖 APK versiyasini yuboring. Masalan: 1.0.1")
    await state.set_state(AdminFlow.waiting_apk_version)


async def receive_apk_version(message: Message, state: FSMContext):
    data = await state.get_data()
    if not data.get("file_id"):
        await message.answer("Avval APK faylini yuboring.")
        return
    await state.update_data(version=(message.text or "").strip()[:30])
    await message.answer("📝 Qisqa yangiliklar/izohni yuboring. Kerak bo‘lmasa — '-' yuboring.")
    await state.set_state(AdminFlow.waiting_apk_notes)


async def receive_apk_notes(message: Message, state: FSMContext):
    data = await state.get_data()
    if not data.get("file_id") or not data.get("version"):
        await message.answer("Avval APK fayli va versiyasini yuboring.")
        return
    notes = "" if (message.text or "").strip() == "-" else (message.text or "").strip()
    async with pool.acquire() as con:
        await con.execute("INSERT INTO app_releases(version,notes,file_id) VALUES($1,$2,$3)", data["version"], notes, data["file_id"])
        await con.execute("INSERT INTO settings(key,value) VALUES('version',$1) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value", data["version"])
    await state.clear()
    await message.answer("✅ APK muvaffaqiyatli yangilandi!", reply_markup=admin_keyboard())


async def receive_start_message(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    value = (message.text or "").strip()
    if not value:
        await message.answer("Start xabari bo‘sh bo‘lmasin. Matn yuboring.")
        return
    await set_setting("welcome_text", value[:4000])
    await state.clear()
    await message.answer("✅ /start xabari yangilandi.", reply_markup=admin_keyboard())


async def receive_description(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    await set_setting("description", (message.text or "").strip())
    await state.clear()
    await message.answer("✅ Ilova tavsifi yangilandi.", reply_markup=admin_keyboard())


async def receive_media(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.photo:
        file_id, kind = message.photo[-1].file_id, "photo"
    elif message.video:
        file_id, kind = message.video.file_id, "video"
    else:
        await message.answer("Faqat rasm yoki video yuboring.")
        return
    async with pool.acquire() as con:
        await con.execute("INSERT INTO app_media(file_id,media_type,caption) VALUES($1,$2,$3)", file_id, kind, message.caption or "")
    await state.clear()
    await message.answer("✅ Galereyaga qo‘shildi.", reply_markup=admin_keyboard())


async def receive_announcement(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    async with pool.acquire() as con:
        await con.execute("INSERT INTO announcements(text) VALUES($1)", (message.text or "").strip())
    await state.clear()
    await message.answer("✅ E’lon joylandi.", reply_markup=admin_keyboard())


async def receive_broadcast(message: Message, state: FSMContext, bot: Bot):
    if not is_admin(message.from_user.id):
        return
    async with pool.acquire() as con:
        ids = await con.fetch("SELECT telegram_id FROM users")
    sent, failed = 0, 0
    for row in ids:
        try:
            await bot.copy_message(chat_id=row["telegram_id"], from_chat_id=message.chat.id, message_id=message.message_id)
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            failed += 1
    await state.clear()
    await message.answer(f"📊 Yuborish yakunlandi.\n✅ Yetkazildi: {sent}\n⚠️ Yetkazilmadi: {failed}", reply_markup=admin_keyboard())


async def stats_callback(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Ruxsat yo‘q.", show_alert=True)
        return
    async with pool.acquire() as con:
        total = await con.fetchval("SELECT COUNT(*) FROM users")
        today = await con.fetchval("SELECT COUNT(*) FROM users WHERE joined_at::date=CURRENT_DATE")
        releases = await con.fetchval("SELECT COUNT(*) FROM app_releases")
    await call.message.edit_text(
        f"📊 <b>Bot statistikasi</b>\n\n👥 Jami foydalanuvchilar: <b>{total}</b>\n"
        f"🆕 Bugun qo‘shilganlar: <b>{today}</b>\n📦 APK versiyalari: <b>{releases}</b>",
        reply_markup=admin_keyboard()
    )
    await call.answer()


async def health(request):
    return web.json_response({"status": "ok", "service": "talim-nazorati-telegram-bot"})


async def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN environment variable is missing")
    await init_db()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.message.register(start_handler, CommandStart())
    dp.message.register(start_handler, Command("menu"))
    for data, handler in [
        ("home", home_callback), ("download", download_callback), ("features", features_callback),
        ("gallery", gallery_callback), ("news", news_callback), ("about", about_callback),
        ("help", help_callback), ("admin", admin_callback), ("adm_apk", apk_start),
        ("adm_desc", description_start), ("adm_startmsg", start_message_start), ("adm_media", media_start),
        ("adm_announce", announcement_start), ("adm_broadcast", broadcast_start),
        ("adm_stats", stats_callback)
    ]:
        dp.callback_query.register(handler, F.data == data)
    dp.message.register(receive_apk, AdminFlow.waiting_apk, F.document)
    dp.message.register(receive_apk_version, AdminFlow.waiting_apk_version, F.text)
    dp.message.register(receive_apk_notes, AdminFlow.waiting_apk_notes, F.text)
    dp.message.register(receive_description, AdminFlow.waiting_description, F.text)
    dp.message.register(receive_start_message, AdminFlow.waiting_start_message, F.text)
    dp.message.register(receive_media, AdminFlow.waiting_media)
    dp.message.register(receive_announcement, AdminFlow.waiting_announcement, F.text)
    dp.message.register(lambda m, s: receive_broadcast(m, s, bot), AdminFlow.waiting_broadcast)
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000")))
    await site.start()
    log.info("Bot and health endpoint started")
    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()
        await bot.session.close()
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
