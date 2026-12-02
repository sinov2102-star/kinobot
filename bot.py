import asyncio
import logging
import os
from html import escape
from datetime import datetime, timedelta, timezone

import httpx
from aiogram import Bot, Dispatcher, F
from aiogram import BaseMiddleware
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, Message, PreCheckoutQuery

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("kinobot")

BOT_TOKEN = os.environ["BOT_TOKEN"]
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}
dp = Dispatcher(storage=MemoryStorage())

# Track bot messages per private chat so new screens can replace old bot messages.
BOT_MESSAGE_IDS = {}

async def clean_send(message: Message, text: str, reply_markup=None, **kwargs):
    chat_id = message.chat.id
    # Include the current message when it belongs to the bot (e.g. a video
    # with buttons). User messages must never be deleted by this helper.
    old_ids = list(BOT_MESSAGE_IDS.get(chat_id, []))
    if message.from_user and message.from_user.is_bot:
        old_ids.append(message.message_id)
    for mid in dict.fromkeys(old_ids):
        try:
            await message.bot.delete_message(chat_id, mid)
        except Exception:
            pass
    BOT_MESSAGE_IDS[chat_id] = []
    sent = await message.answer(text, reply_markup=reply_markup, **kwargs)
    BOT_MESSAGE_IDS[chat_id] = [sent.message_id]
    return sent

async def remember_sent(message: Message):
    BOT_MESSAGE_IDS.setdefault(message.chat.id, []).append(message.message_id)
    BOT_MESSAGE_IDS[message.chat.id] = BOT_MESSAGE_IDS[message.chat.id][-50:]


MENU = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="🔎 Kino qidirish", callback_data="search"),
     InlineKeyboardButton(text="🎬 Kino katalogi", callback_data="catalog")],
    [InlineKeyboardButton(text="🤖 AI tavsiyasi", callback_data="ai"),
     InlineKeyboardButton(text="⭐ Sevimlilar", callback_data="favorites")],
    [InlineKeyboardButton(text="🕒 Keyinroq", callback_data="watch_later"),
     InlineKeyboardButton(text="🏆 TOP-10", callback_data="top10")],
    [InlineKeyboardButton(text="👤 Profil", callback_data="profile"),
     InlineKeyboardButton(text="💎 Premium", callback_data="premium")],
])

class AddMovie(StatesGroup):
    title_uz = State()
    video = State()
    title_ru = State()
    type = State()
    year = State()
    description = State()
    custom_year = State()

class RemoveMovie(StatesGroup):
    search = State()

class AiRecommendation(StatesGroup):
    preference = State()

class AdminCategoryFlow(StatesGroup):
    name_uz = State()
    name_ru = State()
    slug = State()

class AdminAdFlow(StatesGroup):
    title = State()
    content = State()
    target_url = State()

class AdminAddFlow(StatesGroup):
    telegram_id = State()

class SponsorChannelFlow(StatesGroup):
    username = State()
    url = State()

def back_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="back:menu")]
    ])

def cancel_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✖️ Bekor qilish", callback_data="add:cancel")]
    ])

async def edit_or_send(message: Message, text: str, reply_markup=None):
    try:
        edited = await message.edit_text(text, reply_markup=reply_markup)
        BOT_MESSAGE_IDS.setdefault(message.chat.id, [])
        if message.message_id not in BOT_MESSAGE_IDS[message.chat.id]:
            BOT_MESSAGE_IDS[message.chat.id].append(message.message_id)
        return edited
    except Exception:
        return await clean_send(message, text, reply_markup=reply_markup)

def add_back(kb):
    rows = [list(row) for row in kb.inline_keyboard] if kb else []
    rows.append([InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="back:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@dp.callback_query(F.data == "back:menu")
async def back_to_menu(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await c.answer("Bosh menyu")
    # Always rebuild the home screen after deleting all bot messages we know
    # about, including the message whose button was pressed.
    await clean_send(c.message, "🎬 <b>KinoBot</b>\nKerakli bo‘limni tanlang:", MENU)

@dp.callback_query(F.data == "add:cancel")
async def cancel_add_flow(c: CallbackQuery, state: FSMContext):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    await state.clear()
    await c.answer("Bekor qilindi")
    await edit_or_send(c.message, "✖️ <b>Kino qo‘shish bekor qilindi.</b>\n/admin — boshqaruv paneli")

@dp.message(Command("cancel"))
async def cancel_command(message: Message, state: FSMContext):
    if not await is_admin_user(message.from_user.id):
        return await clean_send(message, "⛔ Bu buyruq faqat admin uchun.")
    await state.clear()
    await message.answer("✖️ <b>Joriy amal bekor qilindi.</b>\n/admin — boshqaruv paneli")

def db_ready():
    return bool(SUPABASE_URL and SUPABASE_KEY)

async def api(method, table, params=None, payload=None):
    if not db_ready():
        raise RuntimeError("Supabase sozlanmagan. FadeHost Environment Variables bo‘limiga SUPABASE_URL va SUPABASE_SERVICE_ROLE_KEY kiriting.")
    headers = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}",
               "Content-Type": "application/json", "Prefer": "return=representation"}
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.request(method, f"{SUPABASE_URL}/rest/v1/{table}",
            params=params, json=payload, headers=headers)
        response.raise_for_status()
        return response.json() if response.content else []

async def ensure_user(tg):
    rows = await api("GET", "users", {"telegram_id": f"eq.{tg.id}", "select": "id,telegram_id"})
    if rows:
        return rows[0]
    rows = await api("POST", "users", payload={"telegram_id": tg.id,
        "username": tg.username, "first_name": tg.first_name, "last_name": tg.last_name,
        "language_code": "uz"})
    return rows[0]

async def published_movies(limit=10, query=None):
    params = {"select": "id,title_uz,title_ru,release_year,content_type,synopsis_uz,average_rating",
              "status": "eq.published", "order": "created_at.desc", "limit": str(limit)}
    if query:
        safe = query.replace(",", " ").replace("%", "")
        params["or"] = f"(title_uz.ilike.*{safe}*,title_ru.ilike.*{safe}*)"
    return await api("GET", "movies", params)

def movie_text(m):
    year = f" ({m.get('release_year')})" if m.get("release_year") else ""
    desc = (m.get("synopsis_uz") or "").strip()
    if len(desc) > 350: desc = desc[:347] + "..."
    return f"🎬 <b>{escape(m.get('title_uz') or m.get('title_ru') or 'Nomsiz')}{year}</b>\n⭐ {m.get('average_rating', 0)}/10\n{escape(desc)}"

async def user_movie_list(table, uid):
    rows = await api("GET", table, {"user_id": f"eq.{uid}", "select": "movie_id", "order": "created_at.desc", "limit": "50"})
    ids = [x["movie_id"] for x in rows]
    if not ids: return []
    return await api("GET", "movies", {"id": f"in.({','.join(ids)})", "status": "eq.published",
        "select": "id,title_uz,title_ru,release_year,content_type,synopsis_uz,average_rating", "limit": "50"})

@dp.message(CommandStart())
async def start(message: Message):
    try:
        await ensure_user(message.from_user)
        suffix = ""
    except Exception as e:
        log.exception("User registration failed")
        suffix = "\n\n⚠️ Baza ulanishi sozlanmagan yoki xato. Admin sozlamalarni tekshirishi kerak."
    await clean_send(message, "🎬 <b>KinoBot</b>ga xush kelibsiz!\nKino toping, saqlang va tomosha ro‘yxatingizni boshqaring." + suffix, reply_markup=MENU)

@dp.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer("/start — menyu\n/search — kino qidirish\n/admin — admin panel\n/ping — holat\n/id — Telegram ID")

@dp.message(Command("ping"))
async def ping(message: Message):
    await message.answer("🏓 Bot ishlayapti.")

@dp.message(Command("id"))
async def show_id(message: Message):
    await message.answer(f"Telegram ID: <code>{message.from_user.id}</code>")

async def is_admin_user(telegram_id: int):
    if telegram_id in ADMIN_IDS:
        return True
    try:
        users = await api("GET", "users", {
            "telegram_id": f"eq.{telegram_id}", "select": "id", "limit": "1"
        })
        if not users:
            return False
        rows = await api("GET", "admins", {
            "user_id": f"eq.{users[0]['id']}", "is_active": "eq.true",
            "select": "id", "limit": "1"
        })
        return bool(rows)
    except Exception:
        log.exception("Admin permission lookup failed")
        return False

async def audit_admin(telegram_id: int, action: str, target_type=None, target_id=None, details=None):
    try:
        users = await api("GET", "users", {
            "telegram_id": f"eq.{telegram_id}", "select": "id", "limit": "1"
        })
        await api("POST", "admin_audit_logs", payload={
            "admin_user_id": users[0]["id"] if users else None,
            "action": action, "target_type": target_type, "target_id": str(target_id) if target_id else None,
            "details": details or {}
        })
    except Exception:
        log.exception("Admin audit log write failed")

def admin_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Kino qo‘shish", callback_data="admin:add"),
         InlineKeyboardButton(text="🗑 Kino arxivlash", callback_data="admin:remove")],
        [InlineKeyboardButton(text="📊 Statistika", callback_data="admin:stats"),
         InlineKeyboardButton(text="🗂 Kategoriyalar", callback_data="admin:categories")],
        [InlineKeyboardButton(text="🤝 Homiylar", callback_data="admin:sponsor"),
         InlineKeyboardButton(text="👥 Adminlar", callback_data="admin:admins")],
        [InlineKeyboardButton(text="🏠 Foydalanuvchi menyusi", callback_data="back:menu")]
    ])

@dp.message(Command("admin"))
async def admin(message: Message):
    if not await is_admin_user(message.from_user.id):
        return await clean_send(message, "⛔ Sizda admin huquqi yo‘q.")
    await clean_send(message,
        "🛠 <b>KinoBot — Boshqaruv paneli</b>\n\n"
        "📊 Statistika — foydalanuvchi, kino va obunalar holati.\n"
        "🗂 Kategoriyalar — katalog bo‘limlarini boshqarish.\n"
        "🤝 Homiylar — homiy kanallarni qo‘shish va olib tashlash.\n"
        "👥 Adminlar — admin qo‘shish va o‘chirish (faqat asosiy egalar).",
        reply_markup=admin_menu_kb())

@dp.callback_query(F.data == "admin:stats")
async def admin_stats(c: CallbackQuery):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    await c.answer()
    try:
        users = await api("GET", "users", {"select":"id", "limit":"1000"})
        movies = await api("GET", "movies", {"select":"id,status", "limit":"1000"})
        subs = await api("GET", "subscriptions", {"select":"id,status,ends_at", "limit":"1000"})
        active_subs = [x for x in subs if x.get("status") == "active" and x.get("ends_at") and x["ends_at"] > datetime.now(timezone.utc).isoformat()]
        published = sum(1 for x in movies if x.get("status") == "published")
        archived = sum(1 for x in movies if x.get("status") == "archived")
        await edit_or_send(c.message,
            "📊 <b>KinoBot statistikasi</b>\n\n"
            f"👤 Foydalanuvchilar: <b>{len(users)}</b>\n"
            f"🎬 Nashrdagi kinolar: <b>{published}</b>\n"
            f"🗄 Arxivdagi kinolar: <b>{archived}</b>\n"
            f"💎 Faol Premium obunalar: <b>{len(active_subs)}</b>\n"
            f"📚 Jami obuna yozuvlari: <b>{len(subs)}</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔄 Yangilash", callback_data="admin:stats")],
                [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")]
            ]))
    except Exception:
        log.exception("Admin stats failed")
        await edit_or_send(c.message, "❌ Statistikani yuklashda xatolik.", reply_markup=back_kb())

@dp.callback_query(F.data == "admin:home")
async def admin_home(c: CallbackQuery):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    await c.answer()
    await edit_or_send(c.message, "🛠 <b>KinoBot — Boshqaruv paneli</b>\nKerakli bo‘limni tanlang:", admin_menu_kb())

@dp.callback_query(F.data == "admin:categories")
async def admin_categories(c: CallbackQuery):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    await c.answer()
    try:
        rows = await api("GET", "categories", {"select":"id,name_uz,name_ru,slug,is_active", "order":"sort_order.asc", "limit":"50"})
        text_lines = ["🗂 <b>Kategoriyalar</b>"]
        buttons = [[InlineKeyboardButton(text="➕ Kategoriya qo‘shish", callback_data="admin:category:add")]]
        for row in rows:
            status = "🟢" if row.get("is_active") else "⚪"
            text_lines.append(f"{status} {escape(row['name_uz'])} / {escape(row['name_ru'])}")
            buttons.append([InlineKeyboardButton(text=("⏸ " if row.get("is_active") else "▶️ ") + row["name_uz"][:38], callback_data=f"admin:category:toggle:{row['id']}")])
        buttons.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")])
        await edit_or_send(c.message, "\n".join(text_lines), InlineKeyboardMarkup(inline_keyboard=buttons))
    except Exception:
        log.exception("Category management failed")
        await edit_or_send(c.message, "❌ Kategoriyalarni yuklab bo‘lmadi.", reply_markup=back_kb())

@dp.callback_query(F.data == "admin:category:add")
async def admin_category_add(c: CallbackQuery, state: FSMContext):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    await c.answer()
    await state.clear()
    await state.set_state(AdminCategoryFlow.name_uz)
    await clean_send(c.message, "🗂 <b>Yangi kategoriya</b>\n1/3 — O‘zbekcha nomini yuboring.")

@dp.message(AdminCategoryFlow.name_uz)
async def admin_category_uz(message: Message, state: FSMContext):
    if not await is_admin_user(message.from_user.id):
        await state.clear()
        return await clean_send(message, "⛔ Ruxsat yo‘q.")
    value = (message.text or "").strip()
    if not value:
        return await clean_send(message, "O‘zbekcha kategoriya nomini yuboring.")
    await state.update_data(name_uz=value)
    await state.set_state(AdminCategoryFlow.name_ru)
    await clean_send(message, "2/3 — Ruscha nomini yuboring.")

@dp.message(AdminCategoryFlow.name_ru)
async def admin_category_ru(message: Message, state: FSMContext):
    if not await is_admin_user(message.from_user.id):
        await state.clear()
        return await clean_send(message, "⛔ Ruxsat yo‘q.")
    value = (message.text or "").strip()
    if not value:
        return await clean_send(message, "Ruscha kategoriya nomini yuboring.")
    await state.update_data(name_ru=value)
    await state.set_state(AdminCategoryFlow.slug)
    await clean_send(message, "3/3 — URL uchun qisqa slug yuboring. Masalan: <code>fantastika</code>")

@dp.message(AdminCategoryFlow.slug)
async def admin_category_slug(message: Message, state: FSMContext):
    if not await is_admin_user(message.from_user.id):
        await state.clear()
        return await clean_send(message, "⛔ Ruxsat yo‘q.")
    slug = (message.text or "").strip().lower()
    if not slug or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789-" for ch in slug):
        return await clean_send(message, "Slug faqat lotin harflari, raqam va tire (-) dan iborat bo‘lsin.")
    data = await state.get_data()
    try:
        created = await api("POST", "categories", payload={
            "name_uz": data["name_uz"], "name_ru": data["name_ru"], "slug": slug,
            "is_active": True
        })
        await audit_admin(message.from_user.id, "category_created", "category", created[0]["id"], {"slug":slug})
        await state.clear()
        await clean_send(message, "✅ <b>Kategoriya yaratildi.</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🗂 Kategoriyalarga qaytish", callback_data="admin:categories")],
            [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")]
        ]))
    except Exception:
        log.exception("Category creation failed")
        await state.clear()
        await clean_send(message, "❌ Kategoriya yaratilmadi. Slug avval ishlatilgan bo‘lishi mumkin.", reply_markup=back_kb())

@dp.callback_query(F.data.startswith("admin:category:toggle:"))
async def admin_category_toggle(c: CallbackQuery):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    category_id = c.data.rsplit(":",1)[1]
    try:
        rows = await api("GET", "categories", {"id":f"eq.{category_id}", "select":"id,is_active", "limit":"1"})
        if not rows:
            return await c.answer("Kategoriya topilmadi", show_alert=True)
        await api("PATCH", "categories", {"id":f"eq.{category_id}"}, {"is_active":not rows[0]["is_active"]})
        await audit_admin(c.from_user.id, "category_toggled", "category", category_id, {})
        await admin_categories(c)
    except Exception:
        log.exception("Category toggle failed")
        await c.answer("Xatolik", show_alert=True)

@dp.callback_query(F.data == "admin:ads")
async def admin_ads(c: CallbackQuery):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    await c.answer()
    try:
        rows = await api("GET", "ads", {"select":"id,title,placement,is_active,impressions,clicks", "order":"created_at.desc", "limit":"30"})
        lines = ["📢 <b>Reklama boshqaruvi</b>"]
        buttons = [[InlineKeyboardButton(text="➕ Reklama qo‘shish", callback_data="admin:ad:add")]]
        for ad in rows:
            state_icon = "🟢" if ad.get("is_active") else "⚪"
            lines.append(f"{state_icon} <b>{escape(ad['title'])}</b> · {ad.get('placement','main_menu')} · 👁 {ad.get('impressions',0)} / 🔗 {ad.get('clicks',0)}")
            buttons.append([InlineKeyboardButton(text=("⏸ " if ad.get("is_active") else "▶️ ") + ad["title"][:27], callback_data=f"admin:ad:toggle:{ad['id']}")])
            buttons.append([InlineKeyboardButton(text=f"🗑 Reklamani o‘chirish: {ad['title'][:25]}", callback_data=f"admin:ad:delete:{ad['id']}")])
        buttons.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")])
        await edit_or_send(c.message, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons))
    except Exception:
        log.exception("Ads management failed")
        await edit_or_send(c.message, "❌ Reklamalarni yuklab bo‘lmadi.", reply_markup=back_kb())

@dp.callback_query(F.data == "admin:ad:add")
async def admin_ad_add(c: CallbackQuery, state: FSMContext):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    await c.answer()
    await state.clear()
    await state.set_state(AdminAdFlow.title)
    await clean_send(c.message, "📢 <b>Yangi reklama</b>\n1/3 — Reklama sarlavhasini yuboring.")

@dp.message(AdminAdFlow.title)
async def admin_ad_title(message: Message, state: FSMContext):
    if not await is_admin_user(message.from_user.id):
        await state.clear()
        return await clean_send(message, "⛔ Ruxsat yo‘q.")
    title = (message.text or "").strip()
    if not title:
        return await clean_send(message, "Reklama sarlavhasini yuboring.")
    await state.update_data(title=title)
    await state.set_state(AdminAdFlow.content)
    await clean_send(message, "2/3 — Reklama matnini yuboring.")

@dp.message(AdminAdFlow.content)
async def admin_ad_content(message: Message, state: FSMContext):
    if not await is_admin_user(message.from_user.id):
        await state.clear()
        return await clean_send(message, "⛔ Ruxsat yo‘q.")
    content = (message.text or "").strip()
    if not content:
        return await clean_send(message, "Reklama matnini yuboring.")
    await state.update_data(content=content)
    await state.set_state(AdminAdFlow.target_url)
    await clean_send(message, "3/3 — Havolani yuboring yoki <code>-</code> yuborib o‘tkazib yuboring.")

@dp.message(AdminAdFlow.target_url)
async def admin_ad_url(message: Message, state: FSMContext):
    if not await is_admin_user(message.from_user.id):
        await state.clear()
        return await clean_send(message, "⛔ Ruxsat yo‘q.")
    url = (message.text or "").strip()
    if url == "-":
        url = None
    if url and not (url.startswith("https://") or url.startswith("http://")):
        return await clean_send(message, "Havola http:// yoki https:// bilan boshlanishi kerak.")
    data = await state.get_data()
    try:
        created = await api("POST", "ads", payload={
            "title": data["title"], "content": data["content"], "target_url": url,
            "placement": "main_menu", "is_active": True
        })
        await audit_admin(message.from_user.id, "ad_created", "ad", created[0]["id"], {})
        await state.clear()
        await clean_send(message, "✅ <b>Reklama yaratildi va faollashtirildi.</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📢 Reklamalarga qaytish", callback_data="admin:ads")],
            [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")]
        ]))
    except Exception:
        log.exception("Ad creation failed")
        await state.clear()
        await clean_send(message, "❌ Reklama yaratilmadi.", reply_markup=back_kb())

@dp.callback_query(F.data.startswith("admin:ad:toggle:"))
async def admin_ad_toggle(c: CallbackQuery):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    ad_id = c.data.rsplit(":",1)[1]
    try:
        rows = await api("GET", "ads", {"id":f"eq.{ad_id}", "select":"id,is_active", "limit":"1"})
        if not rows:
            return await c.answer("Reklama topilmadi", show_alert=True)
        await api("PATCH", "ads", {"id":f"eq.{ad_id}"}, {"is_active":not rows[0]["is_active"]})
        await audit_admin(c.from_user.id, "ad_toggled", "ad", ad_id, {})
        await admin_ads(c)
    except Exception:
        log.exception("Ad toggle failed")
        await c.answer("Xatolik", show_alert=True)

@dp.callback_query(F.data.startswith("admin:ad:delete:"))
async def admin_ad_delete(c: CallbackQuery):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    ad_id = c.data.rsplit(":", 1)[1]
    try:
        rows = await api("GET", "ads", {"id": f"eq.{ad_id}", "select": "id,title", "limit": "1"})
        if not rows:
            return await c.answer("Reklama topilmadi", show_alert=True)
        await api("DELETE", "ads", {"id": f"eq.{ad_id}"})
        await audit_admin(c.from_user.id, "ad_deleted", "ad", ad_id, {"title": rows[0].get("title")})
        await admin_ads(c)
    except Exception:
        log.exception("Ad delete failed")
        await c.answer("Reklamani o‘chirib bo‘lmadi", show_alert=True)

async def get_bot_setting(key: str, default=None):
    rows = await api("GET", "bot_settings", {"key": f"eq.{key}", "select": "value", "limit": "1"})
    return rows[0]["value"] if rows else default

async def set_bot_setting(key: str, value):
    rows = await api("GET", "bot_settings", {"key": f"eq.{key}", "select": "key", "limit": "1"})
    if rows:
        await api("PATCH", "bot_settings", {"key": f"eq.{key}"}, {"value": value})
    else:
        await api("POST", "bot_settings", payload={"key": key, "value": value})

async def get_sponsor_channels():
    channels = await get_bot_setting("sponsor_channels", [])
    if isinstance(channels, str):
        try:
            import json
            channels = json.loads(channels)
        except Exception:
            channels = []
    if not isinstance(channels, list):
        channels = []
    # Migrate the previous single-channel setting without requiring a DB migration.
    legacy = await get_bot_setting("mandatory_channel", "")
    legacy_url = await get_bot_setting("mandatory_channel_url", "")
    if legacy and not any(x.get("username") == legacy for x in channels if isinstance(x, dict)):
        channels.append({"username": legacy, "url": legacy_url or "https://t.me/"})
        await set_bot_setting("sponsor_channels", channels)
        await set_bot_setting("mandatory_channel", "")
        await set_bot_setting("mandatory_channel_url", "")
    return [x for x in channels if isinstance(x, dict) and x.get("username") and x.get("url")]


@dp.callback_query(F.data == "admin:sponsor")
async def admin_sponsor(c: CallbackQuery):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    await c.answer()
    try:
        channels = await get_sponsor_channels()
        lines = ["🤝 <b>Homiy kanallar</b>", "", f"Jami homiylar: <b>{len(channels)}</b>"]
        buttons = [[InlineKeyboardButton(text="➕ Homiy qo‘shish", callback_data="admin:sponsor:add")]]
        for i, channel in enumerate(channels):
            username = channel["username"]
            lines.append(f"{i + 1}. <b>{escape(username)}</b>")
            buttons.append([InlineKeyboardButton(
                text=f"🗑 Olib tashlash: {username}"[:60],
                callback_data=f"admin:sponsor:remove:{i}"
            )])
        buttons.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")])
        await edit_or_send(c.message, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons))
    except Exception:
        log.exception("Sponsor list load failed")
        await edit_or_send(c.message, "❌ Homiylar ro‘yxatini yuklab bo‘lmadi.", reply_markup=back_kb())


@dp.callback_query(F.data == "admin:sponsor:add")
async def admin_sponsor_add(c: CallbackQuery, state: FSMContext):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    await c.answer()
    await state.clear()
    await state.set_state(SponsorChannelFlow.username)
    await clean_send(c.message, "🤝 <b>Yangi homiy qo‘shish</b>\n1/2 — Kanal username’ini yuboring. Masalan: <code>@kinobot_uz</code>")


@dp.message(SponsorChannelFlow.username)
async def sponsor_channel_username(message: Message, state: FSMContext):
    if not await is_admin_user(message.from_user.id):
        await state.clear()
        return await clean_send(message, "⛔ Ruxsat yo‘q.")
    username = (message.text or "").strip()
    if not username.startswith("@") or len(username) < 5 or any(ch.isspace() for ch in username):
        return await clean_send(message, "Kanal username’i @ bilan boshlanishi kerak. Masalan: @kinobot_uz")
    await state.update_data(channel=username)
    await state.set_state(SponsorChannelFlow.url)
    await clean_send(message, "2/2 — Kanalga obuna bo‘lish havolasini yuboring (https://t.me/...).")


@dp.message(SponsorChannelFlow.url)
async def sponsor_channel_url(message: Message, state: FSMContext):
    if not await is_admin_user(message.from_user.id):
        await state.clear()
        return await clean_send(message, "⛔ Ruxsat yo‘q.")
    url = (message.text or "").strip()
    if not url.startswith("https://t.me/"):
        return await clean_send(message, "Havola https://t.me/ bilan boshlanishi kerak.")
    data = await state.get_data()
    try:
        channels = await get_sponsor_channels()
        if any(x.get("username", "").lower() == data["channel"].lower() for x in channels):
            await state.clear()
            return await clean_send(message, "⚠️ Bu homiy kanal allaqachon qo‘shilgan.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🤝 Homiylar", callback_data="admin:sponsor")]
            ]))
        channels.append({"username": data["channel"], "url": url})
        await set_bot_setting("sponsor_channels", channels)
        await audit_admin(message.from_user.id, "sponsor_added", "channel", data["channel"], {"url": url})
        await state.clear()
        await clean_send(message, "✅ <b>Homiy kanal qo‘shildi!</b>\nFoydalanuvchilar barcha faol homiy kanallarga obuna bo‘lgandan keyin botdan foydalanadi.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🤝 Homiylar ro‘yxati", callback_data="admin:sponsor")],
            [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")]
        ]))
    except Exception:
        log.exception("Sponsor channel add failed")
        await state.clear()
        await clean_send(message, "❌ Homiy kanalni saqlab bo‘lmadi.", reply_markup=back_kb())


@dp.callback_query(F.data.startswith("admin:sponsor:remove:"))
async def admin_sponsor_remove(c: CallbackQuery):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    try:
        index = int(c.data.rsplit(":", 1)[1])
        channels = await get_sponsor_channels()
        if index < 0 or index >= len(channels):
            return await c.answer("Homiy kanal topilmadi", show_alert=True)
        removed = channels.pop(index)
        await set_bot_setting("sponsor_channels", channels)
        await audit_admin(c.from_user.id, "sponsor_removed", "channel", removed["username"], {})
        await admin_sponsor(c)
    except Exception:
        log.exception("Sponsor channel removal failed")
        await c.answer("Homiy kanalni olib tashlab bo‘lmadi", show_alert=True)


class MandatoryChannelMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if not user or getattr(event, "chat", None) and event.chat.type != "private":
            return await handler(event, data)
        if isinstance(event, CallbackQuery) and event.data == "mandatory:check":
            return await handler(event, data)
        if await is_admin_user(user.id):
            return await handler(event, data)
        try:
            channels = await get_sponsor_channels()
        except Exception:
            log.exception("Sponsor settings unavailable; allowing update")
            return await handler(event, data)
        if not channels:
            return await handler(event, data)
        missing = []
        for channel in channels:
            try:
                member = await data["bot"].get_chat_member(channel["username"], user.id)
                is_member = member.status in ("creator", "administrator", "member") or (
                    member.status == "restricted" and getattr(member, "is_member", False)
                )
                if not is_member:
                    missing.append(channel)
            except Exception:
                log.exception("Sponsor membership check failed for %s", channel.get("username"))
                missing.append(channel)
        if not missing:
            return await handler(event, data)
        buttons = [[InlineKeyboardButton(text=f"📢 {x['username']}", url=x["url"])] for x in missing]
        buttons.append([InlineKeyboardButton(text="✅ Obunani tekshirish", callback_data="mandatory:check")])
        markup = InlineKeyboardMarkup(inline_keyboard=buttons)
        notice = "🔒 <b>KinoBotdan foydalanish uchun quyidagi homiy kanallarga obuna bo‘ling.</b>\nBarchasiga obuna bo‘lgach, «Obunani tekshirish» tugmasini bosing."
        if isinstance(event, Message):
            await clean_send(event, notice, reply_markup=markup)
        elif isinstance(event, CallbackQuery):
            await event.answer("Avval homiy kanalga obuna bo‘ling.", show_alert=True)
            if event.message:
                await clean_send(event.message, notice, reply_markup=markup)
        return None

@dp.callback_query(F.data == "mandatory:check")
async def mandatory_channel_check(c: CallbackQuery):
    try:
        channels = await get_sponsor_channels()
        if not channels:
            await c.answer("Hozircha homiy kanallar yo‘q.")
            return await clean_send(c.message, "🎬 <b>KinoBot</b>ga xush kelibsiz!\nKerakli bo‘limni tanlang:", MENU)
        missing = []
        for channel in channels:
            member = await c.bot.get_chat_member(channel["username"], c.from_user.id)
            ok = member.status in ("creator", "administrator", "member") or (
                member.status == "restricted" and getattr(member, "is_member", False)
            )
            if not ok:
                missing.append(channel["username"])
        if missing:
            return await c.answer("Hali obuna bo‘lmagan homiy kanallar bor: " + ", ".join(missing), show_alert=True)
        await c.answer("Barcha homiylarga obuna tasdiqlandi!")
        await clean_send(c.message, "🎬 <b>KinoBot</b>ga xush kelibsiz!\nKerakli bo‘limni tanlang:", MENU)
    except Exception:
        log.exception("Sponsor membership recheck failed")
        await c.answer("Obunani tekshirib bo‘lmadi. Bot barcha homiy kanallarda administrator ekanini tekshiring.", show_alert=True)

@dp.callback_query(F.data == "admin:admins")
async def admin_admins(c: CallbackQuery):
    if c.from_user.id not in ADMIN_IDS:
        return await c.answer("Faqat asosiy egalar adminlarni boshqarishi mumkin.", show_alert=True)
    await c.answer()
    try:
        rows = await api("GET", "admins", {"select":"id,user_id,role,is_active", "order":"created_at.desc", "limit":"50"})
        lines = ["👥 <b>Adminlar ro‘yxati</b>", "Asosiy egalar: ADMIN_IDS orqali boshqariladi."]
        buttons = [[InlineKeyboardButton(text="➕ Admin qo‘shish", callback_data="admin:admins:add")]]
        for row in rows:
            users = await api("GET", "users", {"id":f"eq.{row['user_id']}", "select":"telegram_id,username,first_name", "limit":"1"})
            if not users:
                continue
            u = users[0]
            label = f"{u.get('first_name') or u['telegram_id']} · {row['role']}"
            lines.append(f"{'🟢' if row['is_active'] else '⚪'} {escape(label)}")
            if row["is_active"]:
                buttons.append([InlineKeyboardButton(text=f"⛔ O‘chirish: {u['telegram_id']}", callback_data=f"admin:admins:disable:{row['id']}")])
        buttons.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")])
        await edit_or_send(c.message, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons))
    except Exception:
        log.exception("Admin list failed")
        await edit_or_send(c.message, "❌ Adminlar ro‘yxatini yuklab bo‘lmadi.", reply_markup=back_kb())

@dp.callback_query(F.data == "admin:admins:add")
async def admin_admin_add(c: CallbackQuery, state: FSMContext):
    if c.from_user.id not in ADMIN_IDS:
        return await c.answer("Faqat asosiy egalar.", show_alert=True)
    await c.answer()
    await state.clear()
    await state.set_state(AdminAddFlow.telegram_id)
    await clean_send(c.message, "👥 <b>Admin qo‘shish</b>\nYangi adminning Telegram ID raqamini yuboring.")

@dp.message(AdminAddFlow.telegram_id)
async def admin_admin_add_id(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        await state.clear()
        return await clean_send(message, "⛔ Ruxsat yo‘q.")
    try:
        target_id = int((message.text or "").strip())
        if target_id <= 0:
            raise ValueError()
    except ValueError:
        return await clean_send(message, "Telegram ID faqat musbat raqam bo‘lishi kerak.")
    try:
        users = await api("GET", "users", {"telegram_id":f"eq.{target_id}", "select":"id", "limit":"1"})
        if users:
            user_id = users[0]["id"]
        else:
            created_user = await api("POST", "users", payload={"telegram_id":target_id, "language_code":"uz"})
            user_id = created_user[0]["id"]
        existing = await api("GET", "admins", {"user_id":f"eq.{user_id}", "select":"id", "limit":"1"})
        if existing:
            await api("PATCH", "admins", {"id":f"eq.{existing[0]['id']}"}, {"is_active":True, "role":"admin"})
        else:
            await api("POST", "admins", payload={"user_id":user_id, "role":"admin", "is_active":True})
        await audit_admin(message.from_user.id, "admin_added", "user", target_id, {})
        await state.clear()
        await clean_send(message, f"✅ <b>{target_id}</b> adminlar ro‘yxatiga qo‘shildi.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="👥 Adminlar", callback_data="admin:admins")],
            [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="admin:home")]
        ]))
    except Exception:
        log.exception("Admin add failed")
        await state.clear()
        await clean_send(message, "❌ Admin qo‘shilmadi. Bazani tekshiring.", reply_markup=back_kb())

@dp.callback_query(F.data.startswith("admin:admins:disable:"))
async def admin_admin_disable(c: CallbackQuery):
    if c.from_user.id not in ADMIN_IDS:
        return await c.answer("Faqat asosiy egalar.", show_alert=True)
    admin_row_id = c.data.rsplit(":",1)[1]
    try:
        await api("PATCH", "admins", {"id":f"eq.{admin_row_id}"}, {"is_active":False})
        await audit_admin(c.from_user.id, "admin_disabled", "admin", admin_row_id, {})
        await admin_admins(c)
    except Exception:
        log.exception("Admin disable failed")
        await c.answer("Xatolik", show_alert=True)

@dp.callback_query(F.data == "admin:add")
async def admin_add_button(c: CallbackQuery, state: FSMContext):
    await c.answer()
    await begin_add_movie(c.message, state, c.from_user.id)

async def begin_add_movie(message: Message, state: FSMContext, user_id: int):
    if not await is_admin_user(user_id):
        return await clean_send(message,"⛔ Ruxsat yo‘q.")
    await state.clear()
    await state.set_state(AddMovie.title_uz)
    await clean_send(message, "➕ <b>Yangi kino qo‘shish</b>\n\n<b>1/6 — O‘zbekcha nomi</b>\nKino nomini yuboring.\n\nBekor qilish: /cancel")

@dp.message(Command("addmovie"))
async def add_movie_start(message: Message, state: FSMContext):
    await begin_add_movie(message, state, message.from_user.id)

@dp.message(AddMovie.title_uz)
async def add_title_uz(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        return await clean_send(message,"✍️ Kino nomini matn ko‘rinishida yuboring.\n✖️ Bekor qilish: /cancel")
    await state.update_data(title_uz=message.text.strip())
    await state.set_state(AddMovie.video)
    await clean_send(message, "🎥 <b>2/6 — Video fayl</b>\nKinoning videosini yuboring. MP4, MOV, MKV, AVI yoki WEBM formatlari qabul qilinadi.\n\nBekor qilish: /cancel")

@dp.message(AddMovie.video, F.video)
async def add_movie_video(message: Message, state: FSMContext):
    video = message.video
    await state.update_data(telegram_file_id=video.file_id, telegram_file_unique_id=video.file_unique_id,
                            file_size_bytes=video.file_size, mime_type=video.mime_type or "video/mp4")
    await state.set_state(AddMovie.title_ru)
    await clean_send(message, "✅ Video qabul qilindi!\n\n<b>3/6 — Ruscha nomi</b>\nRus tilidagi nomini yuboring.\n\nBekor qilish: /cancel")

@dp.message(AddMovie.video, F.document)
async def add_movie_video_document(message: Message, state: FSMContext):
    doc = message.document
    name = (doc.file_name or "").lower()
    mime = (doc.mime_type or "").lower()
    video_exts = (".mp4", ".m4v", ".mov", ".mkv", ".avi", ".webm", ".mpeg", ".mpg", ".3gp", ".ts", ".m2ts", ".wmv", ".flv", ".ogv")
    if not (mime.startswith("video/") or name.endswith(video_exts)):
        return await clean_send(message,"⚠️ Video formatdagi fayl yuboring.\n✖️ Bekor qilish: /cancel")
    await state.update_data(telegram_file_id=doc.file_id, telegram_file_unique_id=doc.file_unique_id,
                            file_size_bytes=doc.file_size, mime_type=f"document:{mime or 'application/octet-stream'}")
    await state.set_state(AddMovie.title_ru)
    await clean_send(message,"✅ <b>Video fayl qabul qilindi!</b>\n\n3️⃣ Ruscha nomini yuboring.\n✖️ Bekor qilish: /cancel")

@dp.message(AddMovie.video)
async def add_movie_video_invalid(message: Message):
    await clean_send(message,"🎥 Video yoki video formatdagi hujjat yuboring.\n✖️ Bekor qilish: /cancel")

@dp.message(AddMovie.title_ru)
async def add_title_ru(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        return await clean_send(message,"✍️ Ruscha nomini matn ko‘rinishida yuboring.")
    await state.update_data(title_ru=message.text.strip())
    await state.set_state(AddMovie.type)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎬 Film", callback_data="addtype:movie"),
         InlineKeyboardButton(text="📺 Serial", callback_data="addtype:series")],
        [InlineKeyboardButton(text="🍥 Anime", callback_data="addtype:anime"),
         InlineKeyboardButton(text="🐻 Multfilm", callback_data="addtype:cartoon")],
        [InlineKeyboardButton(text="🎞 Hujjatli film", callback_data="addtype:documentary")]
    ])
    await clean_send(message, "🎞 <b>4/6 — Kontent turi</b>\nQuyidagilardan birini tanlang:", reply_markup=kb)

@dp.callback_query(F.data.startswith("addtype:"))
async def add_type(c: CallbackQuery, state: FSMContext):
    if await state.get_state() != AddMovie.type.state:
        return await c.answer("Bu tanlov muddati tugagan.", show_alert=True)
    val = c.data.split(":", 1)[1]
    labels = {"movie":"Film", "series":"Serial", "anime":"Anime", "cartoon":"Multfilm", "documentary":"Hujjatli film"}
    if val not in labels:
        return await c.answer("Noto‘g‘ri tur.", show_alert=True)
    await state.update_data(content_type=val)
    await state.set_state(AddMovie.year)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="2026", callback_data="addyear:2026"),
         InlineKeyboardButton(text="2025", callback_data="addyear:2025"),
         InlineKeyboardButton(text="2024", callback_data="addyear:2024")],
        [InlineKeyboardButton(text="2023", callback_data="addyear:2023"),
         InlineKeyboardButton(text="2022", callback_data="addyear:2022"),
         InlineKeyboardButton(text="2021", callback_data="addyear:2021")],
        [InlineKeyboardButton(text="✍️ Boshqa yil", callback_data="addyear:custom"),
         InlineKeyboardButton(text="❔ Noma’lum", callback_data="addyear:0")]
    ])
    await c.answer("Tur tanlandi")
    await clean_send(c.message, f"✅ Kontent turi: <b>{labels[val]}</b>\n\n<b>5/6 — Chiqqan yili</b>\nYilni tanlang:", reply_markup=kb)

@dp.callback_query(F.data.startswith("addyear:"))
async def add_year_choice(c: CallbackQuery, state: FSMContext):
    if await state.get_state() != AddMovie.year.state:
        return await c.answer("Bu tanlov muddati tugagan.", show_alert=True)
    value = c.data.split(":", 1)[1]
    if value == "custom":
        await state.set_state(AddMovie.custom_year)
        await c.answer()
        return await clean_send(c.message, "📅 <b>5/6 — Chiqqan yili</b>\nYilni raqam bilan yuboring (masalan, 2020).\n\nBekor qilish: /cancel")
    year = int(value)
    await state.update_data(release_year=year or None)
    await state.set_state(AddMovie.description)
    await c.answer("Yil tanlandi")
    await clean_send(c.message, "📝 <b>6/6 — Kino tavsifi</b>\nTomoshabinlarga ko‘rinadigan qisqa tavsifni yuboring.\n\nBekor qilish: /cancel")

@dp.message(AddMovie.custom_year)
async def add_custom_year(message: Message, state: FSMContext):
    try:
        year = int(message.text.strip())
    except (ValueError, AttributeError):
        return await clean_send(message,"📅 Yilni raqam bilan yuboring. Masalan: 2020")
    if not 1888 <= year <= 2200:
        return await clean_send(message,"⚠️ Yil 1888–2200 oralig‘ida bo‘lishi kerak.")
    await state.update_data(release_year=year)
    await state.set_state(AddMovie.description)
    await clean_send(message, "📝 <b>6/6 — Kino tavsifi</b>\nTomoshabinlarga ko‘rinadigan qisqa tavsifni yuboring.\n\nBekor qilish: /cancel")

@dp.message(AddMovie.description)
async def add_desc(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        return await clean_send(message,"📝 Tavsifni matn ko‘rinishida yuboring.")
    data = await state.get_data()
    movie_payload = {
        "title_uz": data["title_uz"],
        "title_ru": data["title_ru"],
        "content_type": data["content_type"],
        "release_year": data.get("release_year"),
        "synopsis_uz": message.text.strip(),
        "status": "published",
        "created_by": None
    }
    try:
        created = await api("POST", "movies", payload=movie_payload)
        movie_id = created[0]["id"]
        await api("POST", "media_files", payload={
            "movie_id": movie_id,
            "telegram_file_id": data["telegram_file_id"],
            "telegram_file_unique_id": data["telegram_file_unique_id"],
            "media_kind": "video",
            "mime_type": data.get("mime_type"),
            "file_size_bytes": data.get("file_size_bytes"),
            "is_primary": True
        })
        await clean_send(message, "✅ <b>Kino muvaffaqiyatli qo‘shildi!</b>\nVideo va barcha ma’lumotlar katalogga saqlandi.", reply_markup=back_kb())
    except Exception:
        log.exception("Movie/media insert failed")
        await clean_send(message, "❌ <b>Kino saqlanmadi</b>\nVideo yoki ma’lumotlarni bazaga yozishda xatolik yuz berdi. Loglarni tekshiring.", reply_markup=back_kb())
    await state.clear()

@dp.message(Command("removemovie"))
async def remove_movie_start(message: Message, state: FSMContext):
    if not await is_admin_user(message.from_user.id):
        return await clean_send(message,"⛔ Sizda admin huquqi yo‘q.")
    await state.clear()
    await state.set_state(RemoveMovie.search)
    await clean_send(message, "🗑 <b>Katalogdan kino olib tashlash</b>\n\nO‘chirmoqchi bo‘lgan kino nomini yuboring. Kino butunlay o‘chmaydi, arxivlanadi.\n\nBekor qilish: /cancel")

@dp.callback_query(F.data == "admin:remove")
async def admin_remove_button(c: CallbackQuery, state: FSMContext):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    await c.answer()
    await state.clear()
    await state.set_state(RemoveMovie.search)
    await clean_send(c.message, "🗑 <b>Katalogdan kino olib tashlash</b>\n\nQidirish uchun kino nomini yuboring. Kino butunlay o‘chmaydi, arxivlanadi.\n\nBekor qilish: /cancel")

@dp.message(RemoveMovie.search)
async def remove_movie_search(message: Message, state: FSMContext):
    if not await is_admin_user(message.from_user.id):
        await state.clear()
        return await clean_send(message,"⛔ Ruxsat yo‘q.")
    if not message.text or not message.text.strip():
        return await clean_send(message,"✍️ Kino nomini yozing.")
    try:
        items = await published_movies(10, message.text.strip())
        if not items:
            return await clean_send(message,"🔎 Bunday kino topilmadi. Boshqa nom bilan urinib ko‘ring.", reply_markup=back_kb())
        rows = []
        for m in items:
            label = (m.get("title_uz") or m.get("title_ru") or "Nomsiz")[:45]
            rows.append([InlineKeyboardButton(text=f"🗑 {label}", callback_data=f"remove:{m['id']}")])
        rows.append([InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="back:menu")])
        await clean_send(message, "🗑 <b>Topilgan kinolar</b>\nArxivlash uchun kerakli nomni tanlang:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    except Exception:
        log.exception("Movie search for removal failed")
        await clean_send(message, "❌ <b>Qidiruv bajarilmadi</b>\nBirozdan so‘ng qayta urinib ko‘ring.", reply_markup=back_kb())

@dp.callback_query(F.data.startswith("remove:"))
async def remove_movie_confirm(c: CallbackQuery):
    if not await is_admin_user(c.from_user.id):
        return await c.answer("Ruxsat yo‘q", show_alert=True)
    movie_id = c.data.split(":",1)[1]
    try:
        rows = await api("GET", "movies", {"id":f"eq.{movie_id}","select":"id,title_uz"})
        if not rows:
            return await c.answer("Kino topilmadi.", show_alert=True)
        await api("PATCH", "movies", {"id":f"eq.{movie_id}"}, {"status":"archived"})
        await c.answer("Kino katalogdan olib tashlandi")
        await clean_send(c.message, f"✅ <b>{escape(rows[0]['title_uz'])}</b> katalogdan olib tashlandi.\nFilm arxivga saqlandi.", reply_markup=back_kb())
    except Exception:
        log.exception("Movie archive failed")
        await c.answer("Olib tashlashda xatolik", show_alert=True)

@dp.callback_query(F.data == "search")
async def search_btn(c: CallbackQuery, state: FSMContext):
    await c.answer()
    await state.set_state("searching")
    await c.message.answer("🔎 Kino nomini yuboring:", reply_markup=back_kb())

@dp.message(F.text, F.text.len() > 0)
async def text_router(message: Message, state: FSMContext):
    current_state = await state.get_state()
    if current_state == AiRecommendation.preference.state:
        return await ai_preference(message, state)
    if current_state == "searching":
        await state.clear()
        try:
            items = await published_movies(50, message.text.strip())
            if not items:
                return await message.answer("🔎 Hech narsa topilmadi.", reply_markup=back_kb())
            await clean_send(message, catalog_caption(items), reply_markup=catalog_keyboard(items))
        except Exception:
            log.exception("Movie search failed")
            await message.answer("❌ Qidiruvda xatolik yuz berdi.", reply_markup=back_kb())

def movie_kb(mid):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⭐ Sevimlilarga", callback_data=f"fav:{mid}"),
         InlineKeyboardButton(text="🕒 Keyinroq", callback_data=f"later:{mid}")],
        [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="back:menu")]
    ])

def catalog_caption(items):
    # Telegram inline keyboards need a message to attach to; keep it to a single heading.
    return "🎬 <b>Kino katalogi</b>\nKinoni tanlang:"

def catalog_keyboard(items):
    rows = []
    for movie in items:
        title = (movie.get("title_uz") or movie.get("title_ru") or "Nomsiz")[:48]
        rows.append([InlineKeyboardButton(text=f"🎬 {title}", callback_data=f"movie:{movie['id']}")])
    rows.append([InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="back:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@dp.callback_query(F.data == "catalog")
async def catalog(c: CallbackQuery):
    await c.answer()
    try:
        items = await published_movies(50)
        if not items:
            return await edit_or_send(c.message, "🎬 <b>Katalog hozircha bo‘sh.</b>", reply_markup=back_kb())
        await edit_or_send(c.message, catalog_caption(items), reply_markup=catalog_keyboard(items))
    except Exception:
        log.exception("Catalog load failed")
        await edit_or_send(c.message, "❌ Katalogni yuklashda xatolik.", reply_markup=back_kb())

@dp.callback_query(F.data.startswith("movie:"))
async def movie_detail(c: CallbackQuery, bot: Bot):
    await c.answer()
    movie_id = c.data.split(":", 1)[1]
    try:
        movies = await api("GET", "movies", {
            "id": f"eq.{movie_id}", "status": "eq.published",
            "select": "id,title_uz,title_ru,release_year,content_type,synopsis_uz,average_rating,ratings_count",
            "limit": "1"
        })
        if not movies:
            return await edit_or_send(c.message, "🔎 Kino topilmadi.", reply_markup=back_kb())
        movie = movies[0]
        media = await api("GET", "media_files", {
            "movie_id": f"eq.{movie_id}", "media_kind": "eq.video",
            "select": "telegram_file_id,mime_type", "order": "is_primary.desc,created_at.desc", "limit": "1"
        })
        title = escape(movie.get("title_uz") or movie.get("title_ru") or "Nomsiz")
        year = f" · {movie['release_year']}" if movie.get("release_year") else ""
        raw_desc = (movie.get("synopsis_uz") or "Tavsif mavjud emas.").strip()
        if len(raw_desc) > 800:
            raw_desc = raw_desc[:797] + "..."
        desc = escape(raw_desc)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⭐ Reyting berish", callback_data=f"rateopen:{movie_id}")],
            [InlineKeyboardButton(text="❤️ Sevimlilarga qo‘shish", callback_data=f"fav:{movie_id}")],
            [InlineKeyboardButton(text="⬅️ Katalog", callback_data="catalog"),
             InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="back:menu")]
        ])
        # One Telegram message: video/document with its title and synopsis as the caption.
        caption_desc = desc.strip()
        caption = f"🎬 <b>{title}{year}</b>\n\n📝 <b>Tavsif:</b> {caption_desc}"
        if len(caption) > 1000:
            caption = caption[:997] + "..."
        if media:
            file_id = media[0]["telegram_file_id"]
            chat_id = c.message.chat.id
            # Remove the catalogue screen and every bot message tracked in this process.
            known_ids = set(BOT_MESSAGE_IDS.get(chat_id, []))
            known_ids.add(c.message.message_id)
            for mid in list(known_ids)[-50:]:
                try:
                    await bot.delete_message(chat_id, mid)
                except Exception:
                    pass
            BOT_MESSAGE_IDS[chat_id] = []
            try:
                sent_media = await bot.send_video(chat_id, file_id, caption=caption,
                                                  reply_markup=kb, parse_mode=ParseMode.HTML)
            except Exception:
                log.info("Could not send file as video; trying document")
                sent_media = await bot.send_document(chat_id, file_id, caption=caption,
                                                     reply_markup=kb, parse_mode=ParseMode.HTML)
            await remember_sent(sent_media)
        else:
            detail = f"{caption}\n\n⚠️ Video fayli topilmadi."
            await edit_or_send(c.message, detail, reply_markup=kb)
    except Exception:
        log.exception("Movie detail/playback failed")
        await edit_or_send(c.message, "❌ Kino yoki video yuklanmadi.", reply_markup=back_kb())

@dp.callback_query(F.data.startswith("rateopen:"))
async def open_rating(c: CallbackQuery):
    await c.answer()
    movie_id = c.data.split(":", 1)[1]
    rows = [[InlineKeyboardButton(text=f"{n} ⭐", callback_data=f"rate:{movie_id}:{n}") for n in range(1, 6)]]
    rows.append([InlineKeyboardButton(text="⬅️ Kinoga qaytish", callback_data=f"movie:{movie_id}")])
    await edit_or_send(c.message, "⭐ <b>Kinoga 1 dan 5 gacha baho bering:</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

@dp.callback_query(F.data.startswith("rate:"))
async def save_rating(c: CallbackQuery):
    _, movie_id, stars_text = c.data.split(":")
    stars = int(stars_text)
    if not 1 <= stars <= 5:
        return await c.answer("Noto‘g‘ri reyting", show_alert=True)
    try:
        user = await ensure_user(c.from_user)
        existing = await api("GET", "movie_reviews", {
            "user_id": f"eq.{user['id']}", "movie_id": f"eq.{movie_id}",
            "select": "id", "limit": "1"
        })
        rating_value = stars * 2
        if existing:
            await api("PATCH", "movie_reviews", {"id": f"eq.{existing[0]['id']}"}, {"rating": rating_value})
        else:
            await api("POST", "movie_reviews", payload={
                "user_id": user["id"], "movie_id": movie_id, "rating": rating_value, "is_visible": True
            })
        reviews = await api("GET", "movie_reviews", {
            "movie_id": f"eq.{movie_id}", "is_visible": "eq.true", "select": "rating", "limit": "1000"
        })
        avg = sum(float(x["rating"]) for x in reviews) / max(1, len(reviews))
        await api("PATCH", "movies", {"id": f"eq.{movie_id}"}, {
            "average_rating": round(avg, 2), "ratings_count": len(reviews)
        })
        await c.answer("Bahoyingiz saqlandi ⭐")
        await edit_or_send(c.message, "⭐ <b>Reytingingiz saqlandi!</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎬 Kino sahifasi", callback_data=f"movie:{movie_id}")],
            [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="back:menu")]
        ]))
    except Exception:
        log.exception("Movie rating save failed")
        await c.answer("Reytingni saqlashda xatolik", show_alert=True)

async def save_user_movie(c, table, mid):
    try:
        u = await ensure_user(c.from_user)
        await api("POST", table, payload={"user_id": u["id"], "movie_id": mid})
        await c.answer("Saqlandi ✓", show_alert=False)
    except Exception as e:
        if "409" in str(e): await c.answer("Bu kino allaqachon saqlangan.")
        else: await c.answer("Saqlashda xatolik. Baza sozlamalarini tekshiring.", show_alert=True)

@dp.callback_query(F.data.startswith("fav:"))
async def fav(c: CallbackQuery):
    await save_user_movie(c, "favorites", c.data.split(":",1)[1])

@dp.callback_query(F.data.startswith("later:"))
async def later(c: CallbackQuery):
    await save_user_movie(c, "watch_later", c.data.split(":",1)[1])

async def show_saved(c, table, title):
    try:
        u = await ensure_user(c.from_user)
        items = await user_movie_list(table, u["id"])
        await c.answer()
        if not items:
            return await c.message.edit_text(f"📂 {title} ro‘yxati hozircha bo‘sh.", reply_markup=back_kb())
        await edit_or_send(c.message, catalog_caption(items), reply_markup=catalog_keyboard(items))
    except Exception:
        log.exception("Saved list load failed")
        await c.message.edit_text("❌ Ro‘yxatni yuklashda xatolik.", reply_markup=back_kb())

@dp.callback_query(F.data == "favorites")
async def favorites(c: CallbackQuery): await show_saved(c, "favorites", "Sevimlilar")

@dp.callback_query(F.data == "watch_later")
async def watch_later(c: CallbackQuery): await show_saved(c, "watch_later", "Keyinroq ko‘rish")

@dp.callback_query(F.data == "top10")
async def top10(c: CallbackQuery):
    await c.answer()
    try:
        items = await api("GET", "movies", {
            "status": "eq.published",
            "select": "id,title_uz,title_ru,release_year,content_type,synopsis_uz,average_rating",
            "order": "average_rating.desc", "limit": "10"
        })
        if not items:
            return await c.message.edit_text("🏆 TOP-10 hozircha bo‘sh.", reply_markup=back_kb())
        await edit_or_send(c.message, catalog_caption(items), reply_markup=catalog_keyboard(items))
    except Exception:
        log.exception("TOP10 load failed")
        await c.message.edit_text("❌ TOP-10 yuklanmadi.", reply_markup=back_kb())

@dp.callback_query(F.data == "profile")
async def profile(c: CallbackQuery):
    await c.answer()
    try:
        u = await ensure_user(c.from_user)
        active = await api("GET", "subscriptions", {
            "user_id": f"eq.{u['id']}", "status": "eq.active",
            "ends_at": f"gt.{datetime.now(timezone.utc).isoformat()}",
            "select": "ends_at", "order": "ends_at.desc", "limit": "1"
        })
        sub_text = f"💎 Premium — {active[0]['ends_at'][:10]} gacha" if active else "🆓 Free"
        await c.message.edit_text(
            f"👤 <b>Profil</b>\n🆔 ID: <code>{u['telegram_id']}</code>\n🌐 Til: O‘zbekcha\n🎟 Obuna: {sub_text}",
            reply_markup=back_kb()
        )
    except Exception:
        log.exception("Profile load failed")
        await edit_or_send(c.message, "❌ Profilni yuklashda xatolik yuz berdi.", reply_markup=back_kb())

PREMIUM_PRICE_UZS = 19990
PREMIUM_PRICE_STARS = 199
PREMIUM_DAYS = 30

def premium_payment_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⭐ Telegram Stars orqali to‘lash", callback_data="pay:stars")],
        [InlineKeyboardButton(text="💳 So‘mda to‘lash", callback_data="pay:uzs")]
    ])

@dp.callback_query(F.data == "premium")
async def premium(c: CallbackQuery):
    await c.answer()
    await c.message.answer(
        "🎄 <b>KinoBot Premium</b>\n\n"
        "💎 30 kunlik Premium obuna\n"
        f"⭐ Telegram Stars: <b>{PREMIUM_PRICE_STARS} Stars</b>\n"
        f"💳 O‘zbekiston so‘mi: <b>{PREMIUM_PRICE_UZS:,} so‘m</b>\n\n"
        "✨ Premium imkoniyatlardan foydalanish uchun to‘lov usulini tanlang:",
        reply_markup=add_back(premium_payment_kb())
    )

@dp.callback_query(F.data == "pay:uzs")
async def pay_uzs(c: CallbackQuery):
    await c.answer()
    await c.message.answer("🛠 <b>So‘mda to‘lov qilish bo‘limida texnik ishlar ketmoqda.</b>\n❄️ Tayyor bo‘lgach, ushbu usul ham ishga tushadi.")

@dp.callback_query(F.data == "pay:stars")
async def pay_stars(c: CallbackQuery, bot: Bot):
    await c.answer()
    try:
        await ensure_user(c.from_user)
        await bot.send_invoice(
            chat_id=c.from_user.id,
            title="KinoBot Premium — 30 kun",
            description="KinoBot Premium obunasi: 30 kunlik foydalanish.",
            payload=f"kinobot_premium_30_{c.from_user.id}",
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label="KinoBot Premium — 30 kun", amount=PREMIUM_PRICE_STARS)],
            start_parameter="kinobot-premium"
        )
    except Exception:
        log.exception("Telegram Stars invoice creation failed")
        await c.message.answer("❌ To‘lov oynasini ochib bo‘lmadi. Keyinroq qayta urinib ko‘ring.")

@dp.pre_checkout_query()
async def pre_checkout(pre_checkout_query: PreCheckoutQuery):
    expected_payload = f"kinobot_premium_30_{pre_checkout_query.from_user.id}"
    if (pre_checkout_query.invoice_payload != expected_payload
            or pre_checkout_query.currency != "XTR"
            or pre_checkout_query.total_amount != PREMIUM_PRICE_STARS):
        return await pre_checkout_query.answer(
            ok=False,
            error_message="To‘lov ma’lumotlari mos kelmadi. Iltimos, qayta urinib ko‘ring."
        )
    await pre_checkout_query.answer(ok=True)

@dp.message(F.successful_payment)
async def successful_payment(message: Message):
    payment = message.successful_payment
    expected_payload = f"kinobot_premium_30_{message.from_user.id}"
    if (payment.invoice_payload != expected_payload
            or payment.currency != "XTR"
            or payment.total_amount != PREMIUM_PRICE_STARS):
        log.error("Unexpected successful payment payload/amount from user %s", message.from_user.id)
        return await message.answer("⚠️ To‘lov ma’lumotlarini tekshirishda xatolik. Admin bilan bog‘laning.")
    try:
        user = await ensure_user(message.from_user)
        provider_id = payment.telegram_payment_charge_id
        # Save the successful charge first; the database has a unique provider/payment ID constraint.
        saved = await api("POST", "payments", payload={
            "user_id": user["id"],
            "provider": "telegram_stars",
            "provider_payment_id": provider_id,
            "currency": "XTR",
            "amount": payment.total_amount,
            "status": "paid",
            "paid_at": datetime.now(timezone.utc).isoformat(),
            "raw_payload": {
                "invoice_payload": payment.invoice_payload,
                "telegram_payment_charge_id": payment.telegram_payment_charge_id,
                "provider_payment_charge_id": payment.provider_payment_charge_id
            }
        })
        plans = await api("GET", "subscription_plans", {
            "code": "eq.premium_30",
            "select": "id",
            "limit": "1"
        })
        if plans:
            plan = plans[0]
        else:
            created = await api("POST", "subscription_plans", payload={
                "code": "premium_30",
                "name_uz": "Premium — 30 kun",
                "name_ru": "Premium — 30 дней",
                "price_uzs": PREMIUM_PRICE_UZS,
                "price_stars": PREMIUM_PRICE_STARS,
                "duration_days": PREMIUM_DAYS,
                "is_active": True
            })
            plan = created[0]
        now = datetime.now(timezone.utc)
        subscription = await api("POST", "subscriptions", payload={
            "user_id": user["id"],
            "plan_id": plan["id"],
            "status": "active",
            "starts_at": now.isoformat(),
            "ends_at": (now + timedelta(days=PREMIUM_DAYS)).isoformat()
        })
        await api("PATCH", "payments", {"provider":"eq.telegram_stars", "provider_payment_id":f"eq.{provider_id}"},
                  {"subscription_id": subscription[0]["id"]})
        await message.answer("🎉 <b>To‘lov muvaffaqiyatli!</b>\n💎 KinoBot Premium 30 kun faollashtirildi. Yoqimli tomosha!")
    except Exception:
        log.exception("Successful Stars payment processing failed")
        await message.answer("⚠️ To‘lov qabul qilindi, lekin obunani faollashtirishda muammo yuz berdi. Admin bilan bog‘laning.")

async def get_premium_status(user_id):
    now = datetime.now(timezone.utc).isoformat()
    rows = await api("GET", "subscriptions", {
        "user_id": f"eq.{user_id}", "status": "eq.active",
        "ends_at": f"gt.{now}", "select": "id", "limit": "1"
    })
    return bool(rows)

async def use_ai_quota(user_id, premium):
    today = datetime.now(timezone.utc).date().isoformat()
    rows = await api("GET", "ai_usage", {
        "user_id": f"eq.{user_id}", "usage_date": f"eq.{today}",
        "select": "id,request_count", "limit": "1"
    })
    used = int(rows[0]["request_count"]) if rows else 0
    if not premium and used >= 3:
        return False, used
    if rows:
        await api("PATCH", "ai_usage", {"id": f"eq.{rows[0]['id']}"},
                  {"request_count": used + 1})
    else:
        await api("POST", "ai_usage", payload={
            "user_id": user_id, "usage_date": today, "request_count": 1
        })
    return True, used + 1

async def ask_gemini(preference, movies):
    if not GEMINI_API_KEY:
        raise RuntimeError("FadeHost Environment Variables bo‘limida GEMINI_API_KEY kiritilmagan.")
    catalogue = []
    for movie in movies:
        catalogue.append({
            "title": movie.get("title_uz") or movie.get("title_ru") or "Nomsiz",
            "year": movie.get("release_year"),
            "type": movie.get("content_type"),
            "description": (movie.get("synopsis_uz") or "")[:450]
        })
    prompt = (
        "Sen KinoBot ichidagi kino tavsiya AI yordamchisisan. Faqat berilgan katalogdagi "
        "kinolarni tavsiya qil; katalogda yo‘q nomlarni o‘ylab topma. O‘zbek tilida javob ber. "
        "Foydalanuvchi didi: " + preference[:500] +
        "\nKatalog: " + __import__("json").dumps(catalogue, ensure_ascii=False) +
        "\nEng mos 3 ta filmni tanla. Har biri uchun nomi va nima uchun mosligini 1-2 gapda yoz. "
        "Agar mos film bo‘lmasa, katalogda mos variant topilmaganini ayt."
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    async with httpx.AsyncClient(timeout=35) as client:
        response = await client.post(url, params={"key": GEMINI_API_KEY},
            json={"contents": [{"parts": [{"text": prompt}]}],
                  "generationConfig": {"temperature": 0.35, "maxOutputTokens": 700}})
        response.raise_for_status()
        data = response.json()
    return data["candidates"][0]["content"]["parts"][0]["text"].strip()

@dp.callback_query(F.data == "ai")
async def ai(c: CallbackQuery, state: FSMContext):
    await c.answer()
    await state.clear()
    try:
        movies = await published_movies(50)
        if not movies:
            return await edit_or_send(c.message, "🎬 Hozircha katalogda tavsiya qilish uchun kino yo‘q.", reply_markup=back_kb())
        if not GEMINI_API_KEY:
            return await edit_or_send(c.message,
                "🤖 <b>AI tavsiyasi sozlanishi kerak</b>\n\nFadeHost → Environment Variables bo‘limiga <code>GEMINI_API_KEY</code> qo‘shing. Gemini API kalitini Google AI Studio’dan olasiz.",
                reply_markup=back_kb())
        await state.set_state(AiRecommendation.preference)
        await clean_send(c.message,
            "🤖 <b>AI kino tavsiyasi</b>\n\nQanday kino ko‘rishni xohlaysiz? Masalan: <i>jangari, kulgili, sirli detektiv, qisqa anime yoki oilaviy film</i>.\n\nDid va kayfiyatingizni yozing:",
            reply_markup=back_kb())
    except Exception:
        log.exception("AI recommendation initialization failed")
        await edit_or_send(c.message, "❌ AI tavsiyasini boshlashda xatolik yuz berdi.", reply_markup=back_kb())

@dp.message(AiRecommendation.preference)
async def ai_preference(message: Message, state: FSMContext):
    preference = (message.text or "").strip()
    if not preference:
        return await clean_send(message, "✍️ Iltimos, qanday kino yoqishini matn bilan yozing.")
    if len(preference) > 500:
        return await clean_send(message, "⚠️ So‘rovingiz juda uzun. 500 belgigacha qisqartiring.")
    try:
        user = await ensure_user(message.from_user)
        premium = await get_premium_status(user["id"])
        allowed, used = await use_ai_quota(user["id"], premium)
        if not allowed:
            await state.clear()
            return await clean_send(message,
                "⛔ <b>Bugungi bepul AI tavsiya limitingiz tugadi.</b>\nFree tarifda kuniga 3 ta tavsiya mavjud. Premium bilan cheksiz foydalanishingiz mumkin.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="💎 Premium", callback_data="premium")],
                    [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="back:menu")]
                ]))
        movies = await published_movies(50)
        if not movies:
            await state.clear()
            return await clean_send(message, "🎬 Katalogda hozircha kino yo‘q.", reply_markup=back_kb())
        answer = await ask_gemini(preference, movies)
        await state.clear()
        safe_answer = escape(answer[:3500])
        quota_note = "Cheksiz AI tavsiyasi" if premium else f"Bugun {used}/3 ta bepul tavsiya ishlatildi"
        await clean_send(message,
            f"🤖 <b>Siz uchun AI tavsiyalari</b>\n\n{safe_answer}\n\n<code>{quota_note}</code>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔄 Yana tavsiya", callback_data="ai")],
                [InlineKeyboardButton(text="🎬 Katalog", callback_data="catalog"),
                 InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="back:menu")]
            ]))
    except Exception as e:
        log.exception("AI recommendation failed")
        await state.clear()
        err = "GEMINI_API_KEY sozlanmagan." if "GEMINI_API_KEY" in str(e) else "AI xizmatiga ulanishda xatolik yuz berdi."
        await clean_send(message, f"❌ <b>{err}</b>\nBirozdan so‘ng qayta urinib ko‘ring.", reply_markup=back_kb())

async def main():
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        me = await bot.get_me()
        log.info("KinoBot started: @%s", me.username)
        await dp.start_polling(bot)
    finally:
        await bot.session.close()

dp.message.middleware(MandatoryChannelMiddleware())
dp.callback_query.middleware(MandatoryChannelMiddleware())

if __name__ == "__main__":
    asyncio.run(main())
