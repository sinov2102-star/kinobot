import asyncio
import logging
import os
from html import escape
from datetime import datetime, timedelta, timezone

import httpx
from aiogram import Bot, Dispatcher, F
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
    custom_year = State()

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
        return await message.answer("⛔ Sizda admin huquqi yo‘q.")
    await state.clear()
    await state.set_state(AddMovie.title_uz)
    await message.answer("🎄 <b>Yangi kino qo‘shish</b>\n\n1️⃣ Kino nomini o‘zbekcha yuboring:")

@dp.message(AddMovie.title_uz)
async def add_title_uz(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        return await message.answer("✍️ Iltimos, kino nomini matn ko‘rinishida yuboring.")
    await state.update_data(title_uz=message.text.strip())
    await state.set_state(AddMovie.title_ru)
    await message.answer("2️⃣ Ruscha nomini yuboring. Agar mavjud bo‘lmasa, o‘zbekcha nomni takrorlang:")

@dp.message(AddMovie.title_ru)
async def add_title_ru(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        return await message.answer("✍️ Iltimos, ruscha nomini matn ko‘rinishida yuboring.")
    await state.update_data(title_ru=message.text.strip())
    await state.set_state(AddMovie.type)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎬 Film", callback_data="addtype:movie"),
         InlineKeyboardButton(text="📺 Serial", callback_data="addtype:series")],
        [InlineKeyboardButton(text="🍥 Anime", callback_data="addtype:anime"),
         InlineKeyboardButton(text="🐻 Multfilm", callback_data="addtype:cartoon")],
        [InlineKeyboardButton(text="🎞 Hujjatli film", callback_data="addtype:documentary")]
    ])
    await message.answer("3️⃣ <b>Kontent turini tanlang:</b>", reply_markup=kb)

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
    await c.message.answer(f"✅ Tanlandi: {labels[val]}\n\n4️⃣ <b>Chiqqan yilini tanlang:</b>", reply_markup=kb)

@dp.callback_query(F.data.startswith("addyear:"))
async def add_year_choice(c: CallbackQuery, state: FSMContext):
    if await state.get_state() != AddMovie.year.state:
        return await c.answer("Bu tanlov muddati tugagan.", show_alert=True)
    value = c.data.split(":", 1)[1]
    if value == "custom":
        await state.set_state(AddMovie.custom_year)
        await c.answer()
        return await c.message.answer("📅 Chiqqan yilini raqam bilan yuboring (masalan: 2020):")
    year = int(value)
    await state.update_data(release_year=year or None)
    await state.set_state(AddMovie.description)
    await c.answer("Yil tanlandi")
    await c.message.answer("5️⃣ 📝 <b>Kino haqida qisqa tavsif yuboring:</b>")

@dp.message(AddMovie.custom_year)
async def add_custom_year(message: Message, state: FSMContext):
    try:
        year = int(message.text.strip())
    except (ValueError, AttributeError):
        return await message.answer("📅 Yilni raqam bilan yuboring. Masalan: 2020")
    if not 1888 <= year <= 2200:
        return await message.answer("⚠️ Yil 1888–2200 oralig‘ida bo‘lishi kerak.")
    await state.update_data(release_year=year)
    await state.set_state(AddMovie.description)
    await message.answer("5️⃣ 📝 <b>Kino haqida qisqa tavsif yuboring:</b>")

@dp.message(AddMovie.description)
async def add_desc(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        return await message.answer("📝 Iltimos, qisqa tavsifni matn ko‘rinishida yuboring.")
    data = await state.get_data()
    data["synopsis_uz"] = message.text.strip()
    data["status"] = "published"
    data["created_by"] = None
    try:
        await api("POST", "movies", payload=data)
        await message.answer("🎉 <b>Kino katalogga muvaffaqiyatli qo‘shildi!</b>\n❄️ Yana kino qo‘shish uchun /addmovie buyrug‘ini yuboring.")
    except Exception:
        log.exception("Movie insert failed")
        await message.answer("❌ Saqlash amalga oshmadi. Supabase sozlamalari va jadval ustunlarini tekshiring.")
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
        active = await api("GET", "subscriptions", {
            "user_id": f"eq.{u['id']}",
            "status": "eq.active",
            "ends_at": f"gt.{datetime.now(timezone.utc).isoformat()}",
            "select": "ends_at",
            "order": "ends_at.desc",
            "limit": "1"
        })
        if active:
            await api("PATCH", "users", {"id": f"eq.{u['id']}"}, {"is_premium": True})
            sub_text = f"💎 Premium — {active[0]['ends_at'][:10]} gacha"
        else:
            await api("PATCH", "users", {"id": f"eq.{u['id']}"}, {"is_premium": False})
            sub_text = "🆓 Free"
        await c.message.answer(
            f"👤 <b>Profil</b>\n🆔 ID: <code>{u['telegram_id']}</code>\n🌐 Til: O‘zbekcha\n🎟 Obuna: {sub_text}"
        )
    except Exception as e:
        await c.message.answer(f"Profilni yuklash xatosi: {escape(str(e))}")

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
        reply_markup=premium_payment_kb()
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
        await api("PATCH", "users", {"id":f"eq.{user['id']}"}, {"is_premium": True})
        await message.answer("🎉 <b>To‘lov muvaffaqiyatli!</b>\n💎 KinoBot Premium 30 kun faollashtirildi. Yoqimli tomosha!")
    except Exception:
        log.exception("Successful Stars payment processing failed")
        await message.answer("⚠️ To‘lov qabul qilindi, lekin obunani faollashtirishda muammo yuz berdi. Admin bilan bog‘laning.")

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
