import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("kinobot")

BOT_TOKEN = os.environ["BOT_TOKEN"]

dp = Dispatcher()

MENU = InlineKeyboardMarkup(
    inline_keyboard=[
        [
            InlineKeyboardButton(text="🔎 Kino qidirish", callback_data="search"),
            InlineKeyboardButton(text="🎬 Kino katalogi", callback_data="catalog"),
        ],
        [
            InlineKeyboardButton(text="🤖 AI tavsiyasi", callback_data="ai"),
            InlineKeyboardButton(text="⭐ Sevimlilar", callback_data="favorites"),
        ],
        [
            InlineKeyboardButton(text="🕒 Keyinroq ko‘rish", callback_data="watch_later"),
            InlineKeyboardButton(text="🏆 TOP-10", callback_data="top10"),
        ],
        [
            InlineKeyboardButton(text="👤 Profil", callback_data="profile"),
            InlineKeyboardButton(text="💎 Premium", callback_data="premium"),
        ],
    ]
)

SECTION_LABELS = {
    "search": "Kino qidirish",
    "catalog": "Kino katalogi",
    "ai": "AI tavsiyasi",
    "favorites": "Sevimlilar",
    "watch_later": "Keyinroq ko‘rish",
    "top10": "TOP-10",
    "profile": "Profil",
    "premium": "Premium",
}


@dp.message(CommandStart())
async def start(message: Message) -> None:
    await message.answer(
        "🎬 <b>KinoBot</b>ga xush kelibsiz!\n\n"
        "Sevimli filmingizni topish uchun menyudan bo‘limni tanlang.",
        reply_markup=MENU,
    )


@dp.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(
        "<b>KinoBot — sinov versiyasi</b>\n"
        "/start — asosiy menyu\n"
        "/ping — bot holatini tekshirish\n"
        "/id — Telegram ID'ingizni ko‘rish"
    )


@dp.message(Command("ping"))
async def ping(message: Message) -> None:
    await message.answer("🏓 KinoBot ishlayapti!")


@dp.message(Command("id"))
async def show_id(message: Message) -> None:
    await message.answer(f"Telegram ID: <code>{message.from_user.id}</code>")


@dp.callback_query(F.data.in_(SECTION_LABELS))
async def menu_callback(callback: CallbackQuery) -> None:
    section = SECTION_LABELS[callback.data]
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            f"📌 <b>{section}</b>\nBu bo‘lim hozir sinov rejimida. "
            "Keyingi bosqichda Supabase bilan bog‘lanadi.",
            reply_markup=MENU,
        )


async def main() -> None:
    bot = Bot(token=BOT_TOKEN)
    try:
        me = await bot.get_me()
        logger.info("KinoBot ishga tushdi: @%s", me.username)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
