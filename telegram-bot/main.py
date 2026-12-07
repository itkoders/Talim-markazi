import asyncio
import logging
from html import escape
import os
from urllib.parse import quote

import asyncpg
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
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
    waiting_help_username = State()
    waiting_channel = State()
    waiting_news_edit = State()
    waiting_media = State()
    waiting_announcement = State()
    waiting_broadcast = State()
    waiting_review = State()
    waiting_share_link = State()
    waiting_share_text = State()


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
        CREATE TABLE IF NOT EXISTS app_reviews (
            id BIGSERIAL PRIMARY KEY, telegram_id BIGINT NOT NULL, first_name TEXT DEFAULT '',
            review_type TEXT NOT NULL DEFAULT 'Tavsiya', body TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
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
            "🌟 <b>TA’LIM NAZORATI</b>\n\nTa’lim markazingiz ish jarayonlarini zamonaviy boshqarishga yordam beruvchi ilova.\n\nQuyidagi menyudan kerakli bo‘limni tanlang 👇"
        )


async def safe_callback_answer(call: CallbackQuery, *args, **kwargs):
    """Ignore expired Telegram callback queries instead of breaking the handler."""
    try:
        await call.answer(*args, **kwargs)
    except TelegramBadRequest as exc:
        if "query is too old" in str(exc).lower() or "query id is invalid" in str(exc).lower():
            log.debug("Ignoring expired callback query: %s", exc)
        else:
            raise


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
    # Asosiy amal alohida, qolgan bo‘limlar esa qulay juftliklarda.
    kb.button(text="📲 Ilovani yuklab olish", callback_data="download")
    kb.button(text="✨ Imkoniyatlar", callback_data="features")
    kb.button(text="🖼 Galereya", callback_data="gallery")
    kb.button(text="🆕 Yangiliklar", callback_data="news")
    kb.button(text="ℹ️ Ilova haqida", callback_data="about")
    kb.button(text="💬 Yordam markazi", callback_data="help")
    kb.button(text="⭐ Fikr va takliflar", callback_data="review")
    kb.button(text="👥 Foydalanuvchilar fikri", callback_data="reviews")
    kb.button(text="🔗 Ilovani ulashish", callback_data="share_app")
    if admin:
        kb.button(text="⚙️ Admin panel", callback_data="admin")
    kb.adjust(1, 2, 2, 2, 2, 1)
    return kb.as_markup()


def back_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Bosh menyu", callback_data="home")]
    ])


def news_admin_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="➕ Yangi yangilik qo‘shish", callback_data="adm_announce")
    kb.button(text="✏️ Oxirgi yangilikni tahrirlash", callback_data="adm_news_edit")
    kb.button(text="🗑 Oxirgi yangilikni o‘chirish", callback_data="adm_news_delete")
    kb.button(text="⬅️ Admin panel", callback_data="admin")
    kb.adjust(1)
    return kb.as_markup()


def admin_keyboard():
    kb = InlineKeyboardBuilder()
    # Sozlamalar
    kb.button(text="📦 APK yuklash", callback_data="adm_apk")
    kb.button(text="📝 Ilova tavsifi", callback_data="adm_desc")
    kb.button(text="🔗 Ulashish sozlamasi", callback_data="adm_share")
    kb.button(text="👋 Start xabari", callback_data="adm_startmsg")
    # Media va kontent
    kb.button(text="🖼 Media qo‘shish", callback_data="adm_media")
    kb.button(text="🗑 Media o‘chirish", callback_data="adm_media_delete")
    kb.button(text="📰 Yangiliklar", callback_data="adm_news")
    kb.button(text="🆘 Yordam username", callback_data="adm_helpuser")
    # Foydalanuvchilar va nazorat
    kb.button(text="🔒 Majburiy obuna", callback_data="adm_channel")
    kb.button(text="✉️ Xabar yuborish", callback_data="adm_broadcast")
    kb.button(text="📊 Statistika", callback_data="adm_stats")
    kb.button(text="⬅️ Bosh menyu", callback_data="home")
    kb.adjust(2, 2, 2, 2, 2, 2)
    return kb.as_markup()


async def register_user(message: Message):
    u = message.from_user
    async with pool.acquire() as con:
        await con.execute("""
        INSERT INTO users(telegram_id,username,first_name,last_seen) VALUES($1,$2,$3,NOW())
        ON CONFLICT(telegram_id) DO UPDATE SET username=EXCLUDED.username,
        first_name=EXCLUDED.first_name,last_seen=NOW()
        """, u.id, u.username, u.first_name)


def subscription_keyboard(channel: str):
    username = channel.strip().lstrip("@")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Kanalga obuna bo‘lish", url=f"https://t.me/{username}")],
        [InlineKeyboardButton(text="✅ Obunani tekshirish", callback_data="check_sub")]
    ])


async def user_is_subscribed(bot: Bot, user_id: int) -> bool:
    channel = await get_setting("mandatory_channel")
    if not channel:
        return True
    try:
        member = await bot.get_chat_member(chat_id=channel, user_id=user_id)
        return member.status in ("member", "administrator", "creator")
    except Exception as exc:
        log.warning("Subscription check failed for %s: %s", user_id, exc)
        return False


async def send_subscription_prompt(target):
    channel = await get_setting("mandatory_channel")
    body = "🔒 <b>Botdan foydalanish uchun kanalimizga obuna bo‘ling.</b>\n\nObuna bo‘lgach, «Obunani tekshirish» tugmasini bosing."
    markup = subscription_keyboard(channel)
    if isinstance(target, CallbackQuery):
        await target.message.edit_text(body, reply_markup=markup)
        await target.answer()
    else:
        await target.answer(body, reply_markup=markup)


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


async def start_handler(message: Message, bot: Bot):
    await register_user(message)
    if not is_admin(message.from_user.id) and not await user_is_subscribed(bot, message.from_user.id):
        await send_subscription_prompt(message)
        return

    # Personalize the welcome using the Telegram profile's first name.
    first_name = escape((message.from_user.first_name or "foydalanuvchi").strip())
    welcome = await get_setting("welcome_text")
    if not welcome:
        welcome = (
            "🌟 <b>TA’LIM NAZORATI</b>\n\n"
            "Ta’lim markazingiz ish jarayonlarini zamonaviy boshqarishga yordam beruvchi ilova.\n\n"
            "Quyidagi menyudan kerakli bo‘limni tanlang 👇"
        )

    if "{name}" in welcome or "{first_name}" in welcome:
        body = welcome.replace("{name}", first_name).replace("{first_name}", first_name)
    else:
        body = f"👋 Assalomu alaykum, <b>{first_name}</b>!\n\n{welcome}"

    await message.answer(body, reply_markup=home_keyboard(is_admin(message.from_user.id)))

async def home_callback(call: CallbackQuery):
    if not is_admin(call.from_user.id) and not await user_is_subscribed(call.bot, call.from_user.id):
        await send_subscription_prompt(call)
        return
    await send_home(call)


async def check_subscription_callback(call: CallbackQuery):
    if await user_is_subscribed(call.bot, call.from_user.id):
        await send_home(call)
        await call.answer("✅ Obuna tasdiqlandi!")
    else:
        await call.answer("Kanalga obuna bo‘ling, so‘ng qayta tekshiring.", show_alert=True)

async def download_callback(call: CallbackQuery):
    async with pool.acquire() as con:
        release = await con.fetchrow("SELECT version,notes,file_id FROM app_releases ORDER BY id DESC LIMIT 1")
        media = await con.fetchrow("SELECT file_id,media_type,caption FROM app_media ORDER BY id DESC LIMIT 1")
    description = await get_setting("description", "Ilova haqida ma’lumot hozircha kiritilmagan.")
    version = release["version"] if release else await get_setting("version", "—")
    await call.message.answer(
        f"📲 <b>{APP_NAME}</b>\n\nℹ️ {description}\n\n🔖 Versiya: <code>{version}</code>\n\n"
        "Quyida ilova haqida ma’lumot va media, undan keyin APK fayli yuboriladi."
    )
    if media:
        if media["media_type"] == "photo":
            await call.message.answer_photo(media["file_id"], caption=media["caption"] or "🖼 Ilova ko‘rinishi")
        else:
            await call.message.answer_video(media["file_id"], caption=media["caption"] or "🎬 Ilova videosi")
    if release:
        caption = f"📦 <b>{APP_NAME} — APK</b>\n🔖 Versiya: <code>{release['version']}</code>\n\n{release['notes'] or 'Ilovaning so‘nggi versiyasi.'}"
        await call.message.answer_document(release["file_id"], caption=caption, reply_markup=back_keyboard())
        await call.answer("✅ Ilova ma’lumoti va APK yuborildi")
    else:
        await call.message.answer("⚠️ APK hali admin tomonidan joylanmagan.", reply_markup=back_keyboard())
        await call.answer()



async def share_app_callback(call: CallbackQuery):
    share_link = (await get_setting("share_link")).strip()
    share_text = (await get_setting("share_text")).strip()
    if not share_link:
        await call.answer("Ilovani ulashish havolasi admin tomonidan hali kiritilmagan.", show_alert=True)
        return
    share_url = "https://t.me/share/url?url=" + quote(share_link, safe="") + "&text=" + quote(share_text, safe="")
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📨 Do‘stlarga ulashish", url=share_url)],
        [InlineKeyboardButton(text="⬅️ Bosh menyu", callback_data="home")]
    ])
    await call.message.edit_text(
        "🔗 <b>TA’LIM NAZORATI ilovasini ulashing!</b>\\n\\n"
        "📨 Tugmani bosib, ilova havolasini do‘stlaringiz va hamkasblaringizga yuboring.",
        reply_markup=markup
    )
    await call.answer()


async def share_settings_start(call: CallbackQuery, state: FSMContext):
    await ask_state(
        call, state, AdminFlow.waiting_share_link,
        "🔗 Ilovaning ulashish havolasini yuboring. Masalan: https://example.com/app yoki https://t.me/kanal. Bekor qilish uchun /cancel."
    )


async def receive_share_link(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    value = (message.text or "").strip()
    if value == "/cancel":
        await state.clear()
        await message.answer("Bekor qilindi.", reply_markup=admin_keyboard())
        return
    if not (value.startswith("https://") or value.startswith("http://")):
        await message.answer("Havola http:// yoki https:// bilan boshlanishi kerak. Qayta yuboring.")
        return
    await set_setting("share_link", value[:1000])
    await state.set_state(AdminFlow.waiting_share_text)
    await message.answer("✍️ Endi ulashilganda birga yuboriladigan matnni yozing. Bekor qilish uchun /cancel.")


async def receive_share_text(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    value = (message.text or "").strip()
    if value == "/cancel":
        await state.clear()
        await message.answer("Matn sozlash bekor qilindi. Havola saqlangan.", reply_markup=admin_keyboard())
        return
    if not value:
        await message.answer("Matn bo‘sh bo‘lmasin. Qayta yuboring.")
        return
    await set_setting("share_text", value[:1500])
    await state.clear()
    await message.answer("✅ Ulashish havolasi va matni saqlandi!", reply_markup=admin_keyboard())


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


async def review_callback(call: CallbackQuery, state: FSMContext):
    await state.set_state(AdminFlow.waiting_review)
    await call.message.answer(
        "⭐ <b>Ilova haqida fikringiz</b>\n\n"
        "Tavsiyangiz yoki duch kelgan kamchiligingizni yozing. Fikringiz boshqalarga ham ko‘rinadi."
    )
    await call.answer()


async def reviews_callback(call: CallbackQuery):
    async with pool.acquire() as con:
        rows = await con.fetch(
            "SELECT first_name,review_type,body,created_at FROM app_reviews ORDER BY id DESC LIMIT 10"
        )
    if not rows:
        body = "Hozircha foydalanuvchilar fikr qoldirishmagan."
    else:
        body = "\n\n".join(
            f"⭐ <b>{escape(r['first_name'] or 'Foydalanuvchi')}</b> · {escape(r['review_type'])}\n"
            f"{escape(r['body'])}\n<code>{r['created_at'].strftime('%d.%m.%Y')}</code>"
            for r in rows
        )
    await call.message.edit_text("👥 <b>Foydalanuvchilar fikrlari</b>\n\n" + body, reply_markup=back_keyboard())
    await call.answer()


async def receive_review(message: Message, state: FSMContext):
    body = (message.text or "").strip()
    if not body:
        await message.answer("Iltimos, fikringizni matn ko‘rinishida yuboring.")
        return
    if len(body) > 1500:
        await message.answer("Fikr 1500 belgidan oshmasin. Qisqartirib yuboring.")
        return
    kind = "Kamchilik" if any(x in body.lower() for x in ("xato", "ishlam", "muammo", "kamchilik", "qotib", "sekin")) else "Tavsiya / fikr"
    async with pool.acquire() as con:
        await con.execute(
            "INSERT INTO app_reviews(telegram_id,first_name,review_type,body) VALUES($1,$2,$3,$4)",
            message.from_user.id, message.from_user.first_name or "Foydalanuvchi", kind, body
        )
    await state.clear()
    await message.answer("✅ Fikringiz saqlandi. Rahmat!", reply_markup=home_keyboard(is_admin(message.from_user.id)))


async def delete_latest_media(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Ruxsat yo‘q.", show_alert=True)
        return
    async with pool.acquire() as con:
        row = await con.fetchrow("DELETE FROM app_media WHERE id=(SELECT id FROM app_media ORDER BY id DESC LIMIT 1) RETURNING id")
    if row:
        await call.answer("🗑 Oxirgi rasm/video o‘chirildi.")
    else:
        await call.answer("Galereyada media topilmadi.", show_alert=True)
    await call.message.edit_text("⚙️ <b>Admin panel</b>", reply_markup=admin_keyboard())


async def help_callback(call: CallbackQuery):
    username = (await get_setting("help_username")).strip().lstrip("@")
    if username:
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💬 Admin bilan bog‘lanish", url=f"https://t.me/{username}")],
            [InlineKeyboardButton(text="⬅️ Bosh menyu", callback_data="home")]
        ])
        body = f"💬 <b>Yordam markazi</b>\n\nSavolingiz bo‘lsa, yordam administratoriga yozing: @{username}"
    else:
        markup = back_keyboard()
        body = "💬 <b>Yordam markazi</b>\n\nYordam uchun admin hali Telegram username kiritmagan."
    await call.message.edit_text(body, reply_markup=markup)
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
    await ask_state(call, state, AdminFlow.waiting_announcement, "📢 Yangilik matnini yuboring.")
async def help_username_start(call, state):
    await ask_state(call, state, AdminFlow.waiting_help_username, "🆘 Yordam uchun Telegram username yuboring (masalan: @itkoders).")
async def channel_start(call, state):
    await ask_state(call, state, AdminFlow.waiting_channel, "🔒 Ommaviy kanal username yuboring (masalan: @kanal_nomi). Bot kanalga admin qilib qo‘yilgan bo‘lishi kerak. O‘chirish uchun /off yuboring.")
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


async def receive_apk_notes(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    if not data.get("file_id") or not data.get("version"):
        await message.answer("Avval APK fayli va versiyasini yuboring.")
        return
    notes = "" if (message.text or "").strip() == "-" else (message.text or "").strip()
    async with pool.acquire() as con:
        await con.execute("INSERT INTO app_releases(version,notes,file_id) VALUES($1,$2,$3)", data["version"], notes, data["file_id"])
        await con.execute("INSERT INTO settings(key,value) VALUES('version',$1) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value", data["version"])
    async with pool.acquire() as con:
        users = await con.fetch("SELECT telegram_id FROM users")
        await con.execute("INSERT INTO announcements(text) VALUES($1)", (f"📦 <b>TA’LIM NAZORATI {data['version']} versiyasi chiqdi!</b>\n{notes or 'Ilova yangilandi. Yangi versiyani yuklab oling.'}",))
    sent = 0
    for user in users:
        try:
            await bot.send_message(
                user["telegram_id"],
                f"🔔 <b>Yangi versiya mavjud!</b>\n📲 TA’LIM NAZORATI — <b>{data['version']}</b>\n{notes or 'Ilovaning yangi versiyasi tayyor.'}",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="⬇️ Yangilanishni yuklab olish", callback_data="download")]
                ])
            )
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            pass
    await state.clear()
    await message.answer(f"✅ APK yangilandi!\n🔔 Yangilanish xabari {sent} foydalanuvchiga yuborildi.", reply_markup=admin_keyboard())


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


async def receive_help_username(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    value = (message.text or "").strip()
    if value.startswith("https://t.me/"):
        value = "@" + value.rsplit("/", 1)[-1].lstrip("@")
    if value and not value.startswith("@"):
        value = "@" + value
    if value == "@":
        await message.answer("Username noto‘g‘ri. Masalan: @itkoders")
        return
    await set_setting("help_username", value)
    await state.clear()
    await message.answer(f"✅ Yordam username saqlandi: {value or '—'}", reply_markup=admin_keyboard())


async def receive_channel(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    value = (message.text or "").strip()
    if value.lower() == "/off":
        value = ""
    elif value.startswith("https://t.me/"):
        value = "@" + value.rsplit("/", 1)[-1].lstrip("@")
    elif value and not value.startswith("@"):
        value = "@" + value
    if value and (value == "@" or "/" in value or " " in value):
        await message.answer("Username noto‘g‘ri. Ommaviy kanal username yuboring, masalan: @kanal_nomi")
        return
    await set_setting("mandatory_channel", value)
    await state.clear()
    if value:
        await message.answer(f"✅ Majburiy obuna kanali saqlandi: {value}\nBotni kanalga administrator qiling, aks holda obuna tekshiruvi ishlamaydi.", reply_markup=admin_keyboard())
    else:
        await message.answer("✅ Majburiy obuna o‘chirildi.", reply_markup=admin_keyboard())


async def edit_latest_news_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Ruxsat yo‘q.", show_alert=True)
        return
    async with pool.acquire() as con:
        latest = await con.fetchrow("SELECT id FROM announcements ORDER BY id DESC LIMIT 1")
    if not latest:
        await call.answer("Hali yangilik yo‘q.", show_alert=True)
        return
    await state.update_data(news_id=latest["id"])
    await state.set_state(AdminFlow.waiting_news_edit)
    await call.message.answer("✏️ Oxirgi yangilikning yangi matnini yuboring.")
    await call.answer()


async def delete_latest_news(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Ruxsat yo‘q.", show_alert=True)
        return
    async with pool.acquire() as con:
        result = await con.execute("DELETE FROM announcements WHERE id=(SELECT id FROM announcements ORDER BY id DESC LIMIT 1)")
    if result.endswith("0"):
        await call.answer("O‘chirish uchun yangilik topilmadi.", show_alert=True)
    else:
        await call.answer("Oxirgi yangilik o‘chirildi.")
    await call.message.edit_text("📰 <b>Yangiliklarni boshqarish</b>", reply_markup=news_admin_keyboard())


async def receive_news_edit(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    data = await state.get_data()
    news_id = data.get("news_id")
    value = (message.text or "").strip()
    if not news_id or not value:
        await message.answer("Yangilik matni bo‘sh bo‘lmasin.")
        return
    async with pool.acquire() as con:
        await con.execute("UPDATE announcements SET text=$1 WHERE id=$2", value, news_id)
    await state.clear()
    await message.answer("✅ Yangilik tahrirlandi.", reply_markup=admin_keyboard())


async def receive_announcement(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    async with pool.acquire() as con:
        await con.execute("INSERT INTO announcements(text) VALUES($1)", (message.text or "").strip())
    await state.clear()
    await message.answer("✅ Yangilik joylandi.", reply_markup=admin_keyboard())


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
    async def start_command(message: Message):
        await start_handler(message, bot)

    async def menu_command(message: Message):
        await start_handler(message, bot)

    async def admin_news_menu(call: CallbackQuery):
        if not is_admin(call.from_user.id):
            await safe_callback_answer(call, "Ruxsat yo‘q.", show_alert=True)
            return
        await call.message.edit_text("📰 <b>Yangiliklarni boshqarish</b>", reply_markup=news_admin_keyboard())
        await safe_callback_answer(call)

    async def apk_notes_message(message: Message, state: FSMContext):
        await receive_apk_notes(message, state, bot)

    async def broadcast_message(message: Message, state: FSMContext):
        await receive_broadcast(message, state, bot)

    dp.message.register(start_command, CommandStart())
    dp.message.register(menu_command, Command("menu"))
    for data, handler in [
        ("home", home_callback), ("check_sub", check_subscription_callback), ("download", download_callback), ("features", features_callback),
        ("review", review_callback), ("reviews", reviews_callback), ("adm_media_delete", delete_latest_media),
        ("share_app", share_app_callback), ("adm_share", share_settings_start),
        ("gallery", gallery_callback), ("news", news_callback), ("about", about_callback),
        ("help", help_callback), ("admin", admin_callback), ("adm_apk", apk_start),
        ("adm_desc", description_start), ("adm_startmsg", start_message_start), ("adm_media", media_start),
        ("adm_news", admin_news_menu),
        ("adm_news_edit", edit_latest_news_start), ("adm_news_delete", delete_latest_news),
        ("adm_helpuser", help_username_start), ("adm_channel", channel_start),
        ("adm_announce", announcement_start), ("adm_broadcast", broadcast_start),
        ("adm_stats", stats_callback)
    ]:
        dp.callback_query.register(handler, F.data == data)
    dp.message.register(receive_apk, AdminFlow.waiting_apk, F.document)
    dp.message.register(receive_apk_version, AdminFlow.waiting_apk_version, F.text)
    dp.message.register(apk_notes_message, AdminFlow.waiting_apk_notes, F.text)
    dp.message.register(receive_description, AdminFlow.waiting_description, F.text)
    dp.message.register(receive_start_message, AdminFlow.waiting_start_message, F.text)
    dp.message.register(receive_help_username, AdminFlow.waiting_help_username, F.text)
    dp.message.register(receive_channel, AdminFlow.waiting_channel, F.text)
    dp.message.register(receive_news_edit, AdminFlow.waiting_news_edit, F.text)
    dp.message.register(receive_media, AdminFlow.waiting_media)
    dp.message.register(receive_announcement, AdminFlow.waiting_announcement, F.text)
    dp.message.register(broadcast_message, AdminFlow.waiting_broadcast)
    dp.message.register(receive_review, AdminFlow.waiting_review, F.text)
    dp.message.register(receive_share_link, AdminFlow.waiting_share_link, F.text)
    dp.message.register(receive_share_text, AdminFlow.waiting_share_text, F.text)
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

# Render redeploy recovery: syntax and handler declarations checked after fixing indentation.
