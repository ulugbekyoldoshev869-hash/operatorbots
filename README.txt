# AL-AZIZ ACADEMY — Telegram test bot

## Ishga tushirish
1. Python 3.10 yoki undan yangi versiya o‘rnatilgan bo‘lsin.
2. `START.bat` faylini ikki marta bosing.
3. Brauzerda `http://127.0.0.1:8000` manzilini oching.
4. Telegram Bot API tokeni va Admin Telegram ID raqamini kiriting.
5. `BOTNI ISHGA TUSHIRISH` tugmasini bosing.

## Botdan foydalanish
- O‘quvchi Telegram botga `/start` yuboradi.
- Ism-familiyasini yozadi.
- Menejerlar, Operatorlar, Ustozlar, Rahbarlar yoki Boshqa bo‘limini tanlaydi.
- 50 ta savolga javob beradi.
- Yakunda to‘g‘ri/noto‘g‘ri javoblar va foiz ko‘rsatiladi.
- Natija adminning Telegram akkauntiga ham yuboriladi.

## Javob kaliti
Javoblar kaliti rasmiy "Al_Aziz_50_javoblar.docx" hujjati asosida `app.py` ichidagi `ANSWER_KEY` ga joylangan. Kalitni o'zgartirish kerak bo'lsa, faqat `app.py` dagi shu qatorni tahrirlang.

## Yangiliklar
- Token va Admin ID saqlangan bo'lsa, `START.bat` ishga tushganda bot o'zi ishlay boshlaydi.
- Admin natijalarni `/excel` buyrug'i bilan oladi (`/exelformat` ham ishlaydi).
- Natijalarda o'quvchi tanlagan javoblar ham saqlanadi (`answers`), kerak bo'lsa qayta hisoblash mumkin.

## Xavfsizlik
- Token `config.json` faylida shu kompyuterda saqlanadi. Uni hech kimga yubormang.
- Bot ishlashi uchun kompyuter yoqilgan, internet ulangan va terminal oynasi ochiq turishi kerak.
- Sozlash paneli faqat shu kompyuterda (`127.0.0.1`) ochiladi va begona saytlardan keladigan so'rovlarni rad etadi.
- Bot papkasini (ayniqsa `config.json` va `app.py`) xodimlarga bermang: ichida token va javoblar kaliti bor.

## Railway'ga joylash
1. Shu papkani GitHub'dagi yopiq (private) repozitoriyga yuklang. `config.json` va `results.json` `.gitignore` orqali yuklanmaydi.
2. Railway'da: New Project -> Deploy from GitHub repo -> shu repozitoriyni tanlang.
3. Service -> Variables bo'limiga qo'shing:
   - `BOT_TOKEN` = BotFather bergan token
   - `ADMIN_ID` = adminning Telegram ID raqami
4. Natijalarni saqlash uchun Postgres qo'shing: loyiha ichida "+ Create" -> Database -> PostgreSQL.
   Keyin bot Service'ining Variables bo'limida "Add Variable Reference" orqali `DATABASE_URL` = `${{Postgres.DATABASE_URL}}` qo'shing.
   Bot birinchi ishga tushganda `results` jadvalini o'zi yaratadi. Volume endi shart emas.
5. Deploy tugagach, loglarda `BOT ISHLADI: @...` yozuvi chiqadi.

Muhim:
- Bot faqat bitta nusxada ishlashi kerak (`railway.json` da `numReplicas: 1`). Shu token bilan kompyuterda ham botni yoqmang, aks holda Telegram "Conflict" xatosini beradi.
- Sanalar O'zbekiston vaqtida yoziladi (boshqa zona kerak bo'lsa: `TZ_NAME` o'zgaruvchisi).
- `DATABASE_URL` berilmasa, natijalar avvalgidek `results.json` fayliga yoziladi.
- `BOT_TOKEN` berilganda veb-panel ochilmaydi; kompyuterda (START.bat) esa avvalgidek panel ishlaydi.
