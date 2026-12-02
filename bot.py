import asyncio
import logging
import os
from html import escape

import httpx
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("kinobot")

BOT_TOKEN = os.environ["BOT_TOKEN"]
SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}
dp = Dispatcher(storage=MemoryStorage())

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
    title_ru = State()
    type = State()
    year = State()
    description = State()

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
    await message.answer("🎬 <b>KinoBot</b>ga xush kelibsiz!\nKino toping, saqlang va tomosha ro‘yxatingizni boshqaring." + suffix, reply_markup=MENU)

@dp.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer("/start — menyu\n/search — kino qidirish\n/admin — admin panel\n/ping — holat\n/id — Telegram ID")

@dp.message(Command("ping"))
async def ping(message: Message):
    await message.answer("🏓 Bot ishlayapti.")

@dp.message(Command("id"))
async def show_id(message: Message):
    await message.answer(f"Telegram ID: <code>{message.from_user.id}</code>")

@dp.message(Command("admin"))
async def admin(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return await message.answer("⛔ Sizda admin huquqi yo‘q.")
    await message.answer("🛠 <b>Admin panel</b>\n/addmovie — katalogga kino qo‘shish\nKino faqat tarqatish huquqingiz mavjud bo‘lsa yuklansin.")

@dp.message(Command("addmovie"))
async def add_movie_start(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return await message.answer("⛔ Ruxsat yo‘q.")
    await state.set_state(AddMovie.title_uz)
    await message.answer("Kino nomini o‘zbekcha yuboring:")

@dp.message(AddMovie.title_uz)
async def add_title_uz(message: Message, state: FSMContext):
    await state.update_data(title_uz=message.text.strip())
    await state.set_state(AddMovie.title_ru)
    await message.answer("Ruscha nomini yuboring (bo‘lmasa o‘zbekcha nomni takrorlang):")

@dp.message(AddMovie.title_ru)
async def add_title_ru(message: Message, state: FSMContext):
    await state.update_data(title_ru=message.text.strip())
    await state.set_state(AddMovie.type)
    await message.answer("Turini tanlang: movie / series / anime / cartoon / documentary")

@dp.message(AddMovie.type)
async def add_type(message: Message, state: FSMContext):
    val = message.text.strip().lower()
    if val not in {"movie","series","anime","cartoon","documentary"}:
        return await message.answer("Noto‘g‘ri tur. movie, series, anime, cartoon yoki documentary yozing.")
    await state.update_data(content_type=val)
    await state.set_state(AddMovie.year)
    await message.answer("Chiqqan yilini yozing (masalan 2024), noma’lum bo‘lsa 0:")

@dp.message(AddMovie.year)
async def add_year(message: Message, state: FSMContext):
    try: year = int(message.text.strip())
    except ValueError: return await message.answer("Yil raqam bo‘lishi kerak.")
    if year and not 1888 <= year <= 2200: return await message.answer("Yil 1888–2200 oralig‘ida bo‘lsin.")
    await state.update_data(release_year=year or None)
    await state.set_state(AddMovie.description)
    await message.answer("Qisqa tavsifini yozing:")

@dp.message(AddMovie.description)
async def add_desc(message: Message, state: FSMContext):
    data = await state.get_data()
    data["synopsis_uz"] = message.text.strip()
    data["status"] = "published"
    data["created_by"] = None
    try:
        await api("POST", "movies", payload=data)
        await message.answer("✅ Kino katalogga qo‘shildi.")
    except Exception:
        log.exception("Movie insert failed")
        await message.answer("❌ Saqlash amalga oshmadi. Supabase sozlamalari va jadval ruxsatlarini tekshiring.")
    await state.clear()

@dp.callback_query(F.data == "search")
async def search_btn(c: CallbackQuery, state: FSMContext):
    await c.answer()
    await state.set_state("searching")
    await c.message.answer("🔎 Kino nomini yuboring:")

@dp.message(F.text, F.text.len() > 0)
async def text_router(message: Message, state: FSMContext):
    if await state.get_state() == "searching":
        await state.clear()
        try:
            items = await published_movies(10, message.text.strip())
            if not items: return await message.answer("Hech narsa topilmadi.")
            for m in items: await message.answer(movie_text(m), parse_mode="HTML", reply_markup=movie_kb(m["id"]))
        except Exception as e:
            await message.answer(f"Qidiruv xatosi: {escape(str(e))}")
        return

def movie_kb(mid):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⭐ Sevimlilarga", callback_data=f"fav:{mid}"),
         InlineKeyboardButton(text="🕒 Keyinroq", callback_data=f"later:{mid}")]
    ])

@dp.callback_query(F.data == "catalog")
async def catalog(c: CallbackQuery):
    await c.answer()
    try:
        items = await published_movies(10)
        if not items: return await c.message.answer("Katalog hozircha bo‘sh. Admin /addmovie orqali kino qo‘shishi mumkin.")
        for m in items: await c.message.answer(movie_text(m), parse_mode="HTML", reply_markup=movie_kb(m["id"]))
    except Exception as e: await c.message.answer(f"Baza xatosi: {escape(str(e))}")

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
        if not items: return await c.message.answer(f"{title} ro‘yxati hozircha bo‘sh.")
        for m in items: await c.message.answer(movie_text(m), parse_mode="HTML", reply_markup=movie_kb(m["id"]))
    except Exception as e:
        await c.answer()
        await c.message.answer(f"Xatolik: {escape(str(e))}")

@dp.callback_query(F.data == "favorites")
async def favorites(c: CallbackQuery): await show_saved(c, "favorites", "Sevimlilar")

@dp.callback_query(F.data == "watch_later")
async def watch_later(c: CallbackQuery): await show_saved(c, "watch_later", "Keyinroq ko‘rish")

@dp.callback_query(F.data == "top10")
async def top10(c: CallbackQuery):
    await c.answer()
    try:
        items = await api("GET", "movies", {"status":"eq.published","select":"id,title_uz,title_ru,release_year,content_type,synopsis_uz,average_rating","order":"average_rating.desc","limit":"10"})
        if not items: return await c.message.answer("TOP-10 uchun katalogda kino yo‘q.")
        for i,m in enumerate(items,1):
            await c.message.answer(f"#{i}\n"+movie_text(m), parse_mode="HTML", reply_markup=movie_kb(m["id"]))
    except Exception as e: await c.message.answer(f"Xatolik: {escape(str(e))}")

@dp.callback_query(F.data == "profile")
async def profile(c: CallbackQuery):
    await c.answer()
    try:
        u = await ensure_user(c.from_user)
        await c.message.answer(f"👤 <b>Profil</b>\nID: <code>{u['telegram_id']}</code>\nTil: O‘zbekcha\nObuna: Free")
    except Exception as e: await c.message.answer(f"Profilni yuklash xatosi: {escape(str(e))}")

@dp.callback_query(F.data == "premium")
async def premium(c: CallbackQuery):
    await c.answer()
    await c.message.answer("💎 <b>KinoBot Premium</b>\nNarxi: 19 990 so‘m / 30 kun\nTo‘lov integratsiyasi keyingi bosqichda ulanadi.")

@dp.callback_query(F.data == "ai")
async def ai(c: CallbackQuery):
    await c.answer()
    await c.message.answer("🤖 AI tavsiyasi hozircha ulanmagan. Gemini API kaliti va katalogga asoslangan tavsiya algoritmi keyingi bosqichda ulanadi.")

async def main():
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        me = await bot.get_me()
        log.info("KinoBot started: @%s", me.username)
        await dp.start_polling(bot)
    finally:
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())
