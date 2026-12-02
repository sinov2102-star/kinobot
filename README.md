# KinoBot

KinoBot — Uzbek va rus tillaridagi kino, serial, anime, multfilm va hujjatli filmlar katalogi uchun Telegram bot.

[![Deploy to FadeHost](https://fadehost.com/deploy-button.svg)](https://laplace.fadehost.com/register?intent=bot&repo=https://github.com/sinov2102-star/kinobot)

## Hozirgi sinov versiyasi

- `/start` — asosiy menyu
- `/help` — yordam
- `/ping` — bot ishlashini tekshirish
- `/id` — Telegram ID
- 8 ta inline menyu tugmasi
- Aiogram 3 va long-polling

Kino qidirish, katalog, AI tavsiyasi, sevimlilar, profil va Premium bo‘limlari hozircha sinov uchun joylashtirilgan; ular keyingi bosqichlarda Supabase bilan ulanadi.

## FadeHost'da ishga tushirish

1. Yuqoridagi **Deploy to FadeHost** tugmasini bosing yoki FadeHost panelida **Bots → Host a bot** ni tanlang.
2. GitHub repozitoriy sifatida `sinov2102-star/kinobot`, branch sifatida `main` ni tanlang.
3. Environment variable qo‘shing: `BOT_TOKEN` = BotFather bergan bot tokeni.
4. Start command: `python bot.py` (odatda avtomatik aniqlanadi).
5. Deploy tugagach, Telegram'da botga `/start` yuboring.

Bot polling rejimida ishlaydi; webhook yoki ochiq port talab qilinmaydi.

## Xavfsizlik

- Bot tokenini GitHub'ga yoki chatga joylamang.
- Tokenni faqat FadeHost'ning Environment Variables bo‘limiga kiriting.
- Supabase service-role/secret key'ni faqat server muhitida saqlang.
- `.env` fayli Git tomonidan kuzatilmaydi.

## Database

Supabase PostgreSQL sxemasi: [database/kinobot_schema.sql](database/kinobot_schema.sql). RLS yoqilgan; ilova uchun aniq RLS siyosatlari va server-side database ulanishi keyingi bosqichda sozlanadi.
