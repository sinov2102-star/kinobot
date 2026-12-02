# KinoBot

Telegram kino katalogi: Uzbek/Russian UI, Supabase PostgreSQL backend va Aiogram 3.

## Ishga tushirish (FadeHost)

Repository: `sinov2102-star/kinobot` · Branch: `main` · Start: `python bot.py`

FadeHost Environment Variables:
- `BOT_TOKEN` — BotFather tokeni
- `SUPABASE_URL` — `https://ahhibpbxuogvfydoqles.supabase.co`
- `SUPABASE_SERVICE_ROLE_KEY` — Supabase server-side secret/service-role key. Uni faqat FadeHost secrets ichida saqlang; GitHub yoki chatga yubormang.
- `ADMIN_IDS` — admin Telegram ID'lari, vergul bilan ajratiladi (masalan `123456789`). Botdagi `/id` orqali o‘z ID'ingizni bilib oling.

O‘zgaruvchilarni saqlagach, FadeHost'da **Redeploy/Restart** qiling.

## Hozir ishlaydigan funksiyalar

- `/start`, `/help`, `/ping`, `/id`
- Supabase'da Telegram foydalanuvchisini ro‘yxatdan o‘tkazish
- Katalogdan e'lon qilingan kinolarni ko‘rsatish
- O‘zbekcha/ruscha nom bo‘yicha qidirish
- Sevimlilar va keyinroq ko‘rish ro‘yxatlari
- TOP-10 (reyting bo‘yicha)
- Profilning boshlang‘ich ko‘rinishi
- `/admin` va `/addmovie` orqali katalogga kino kiritish (ADMIN_IDS bilan himoyalangan)

AI tavsiyasi va Premium to‘lovlari hali integratsiya qilinmagan. Video faylni botga yuborish/streaming ham hali qo‘shilmagan.

## Ma'lumotlar bazasi

Schema: [database/kinobot_schema.sql](database/kinobot_schema.sql). RLS yoqilgan; bot Supabase server-side key orqali REST API'ga ulanadi. Service-role key hech qachon frontend yoki ommaviy kodga qo‘yilmasin.

Kontentni faqat tarqatish huquqingiz mavjud bo‘lsa qo‘shing.
