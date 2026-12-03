# بررسی انطباق گردش کار با اسناد

این سند نتیجهٔ بررسی «آیا گردش کاری که در اسناد توصیف شده، همان است که اجرا می‌شود؟»
است. برای هر بند، **چگونه بررسی شد** هم آمده تا خودتان بتوانید تکرار کنید.

تاریخ بررسی: بیلد `43ef721`.

## خلاصه

| موضوع | سند | واقعیت | وضعیت |
|---|---|---|---|
| بازنشسته نشدن مدیر کل | `docs/agents.md` | با `update()` بسته بود، ولی `retire()` مدیر کل را بازنشسته می‌کرد | **باگ بود، رفع شد** |
| سقف تغییرهای مدیریتی | `agents.md` → «سه» | کد و `self-improvement.md`: سه در کل، حداکثر یکی برای هر عضو | سند خلاصه اشتباه بود، اصلاح شد |
| مراحل ترتیبی واحدها | `architecture.md` | strategy → research → content با handoff واقعی | مطابق |
| تأیید سه‌لایه پیش از تحویل | `architecture.md` | کیفیت + مدیر واحد + هیئت مدیران/همتا | مطابق |
| عدم تأیید خروجی خود | `architecture.md` | نویسنده هرگز در فهرست تأییدکنندگان نیست | مطابق |
| توقف زنجیره در صورت رد | `architecture.md` | واحد بعدی `pending` می‌ماند، خروجی نهایی ساخته نمی‌شود | مطابق |
| ساخت نقش فقط با سند فاندر | `agents.md` | `autonomous_roles_authorized` لازم است | مطابق |
| اتاق جدا برای هر واحد | `architecture.md` | ۳ اتاق واحد + ۱ اتاق هیئت | مطابق |
| گردش کار پیش‌فرض در UI | `architecture.md` | «واحدهای ترتیبی» از قبل انتخاب‌شده | مطابق |
| حالت Workspace + departmental | `architecture.md` | در UI غیرفعال، در API با 409 رد می‌شود | مطابق |
| فرمت فایل ورودی به مدیر کل | `README.fa.md` | ۷۲ فرمت شامل صوتی و ویدیویی | مطابق |
| بودجهٔ پروژه (دور/نوبت/توکن) | `operations.md` | از صفحهٔ «مصرف و محدودیت‌ها» قابل تغییر | مطابق |

## باگ واقعی: مدیر کل قابل بازنشستگی بود

`AgentStatus` یک `str`-Enum است، پس:

```python
str(AgentStatus.RETIRED)  ==  'AgentStatus.RETIRED'   # نه 'retired'
```

محافظ در `set_status` مقدار را با `{'retired', AgentStatus.RETIRED}` مقایسه می‌کرد؛
چون رشتهٔ تولیدشده در آن مجموعه نبود، **هیچ‌وقت فعال نمی‌شد**. مسیر `update()`
مقدار خام را مقایسه می‌کرد و درست کار می‌کرد، بنابراین تست قبلی سبز بود.

اندازه‌گیری پیش از رفع:

```
CEO status before: active
BUG CONFIRMED: CEO was retired! new status: retired
```

پس از رفع، هر پنج مسیر بسته‌اند و اعضای عادی هنوز بازنشسته می‌شوند:

```
retire(ceo)            -> blocked: The CEO cannot be retired - reassign the CEO role first
set_status string      -> blocked
set_status enum        -> blocked
update(status=...)     -> blocked
delete_hard(ceo)       -> blocked: The CEO cannot be deleted
retire developer works : retired
```

## اجرای کامل گردش کار (مدل قطعی)

با مدل `mock` (که نمی‌تواند از دروازه‌ها رد شود) یک پروژهٔ departmental کامل اجرا شد:

```
FINAL STATUS: completed
  Strategy  approved  producer=ceo                 manager=business_strategist
      qa_reviewer (quality control) · business_strategist (manager) · research_manager_test (board)
  Research  approved  producer=researcher          manager=research_manager_test
      qa_reviewer · research_manager_test · business_strategist · content_manager_test
      handoff_from=art_6035415295   ← خروجی تأییدشدهٔ مرحلهٔ قبل
  Content   approved  producer=copywriter          manager=content_manager_test
      qa_reviewer · content_manager_test · business_strategist
      handoff_from=art_2c55fd60c7
rooms: board(5) + 3 department rooms
```

نکتهٔ مهم: در مرحلهٔ Strategy مدیر کل تولیدکننده بود، و تأییدها از
`business_strategist` و `research_manager_test` گرفته شد — **نه از خود مدیر کل**.

## محدودیت‌هایی که باید بدانید

1. این بررسی با **مدل قطعی (mock)** و مدل‌های جانشین انجام شد، نه با حساب واقعی
   ابری. کیفیت متن تولیدشده اثبات نشده است؛ فقط **مکانیزم** بررسی شد.
2. اجرای واقعی روی سرور با مدل جانشین در مرحلهٔ آمادگی (`readiness`) شکست خورد،
   چون آن شبیه‌ساز JSON درست برنمی‌گرداند. این نقص موتور نیست، ولی یعنی مسیر
   «مدل واقعی → گردش کار» با یک سرویس واقعی هنوز آزمون پذیرش نشده است.
3. کارهای زیر همچنان انجام **نمی‌شوند** (و سند هم ادعا نمی‌کند): آموزش مداوم،
   تأیید انسانی مستقل، تصمیم/خرید/انتشار خودکار بدون تأیید فاندر.
4. سند `architecture.md` صریح می‌گوید موتور محلی «گردش کار کامل تصمیم/تأیید»
   را پیاده نمی‌کند؛ آنچه هست، دروازه‌های واحد و تأیید فاندر است.

## چگونه تکرار کنید

```bash
.venv/bin/python -m pytest tests/test_documented_workflow.py tests/test_departmental.py \
  tests/test_management.py -q
```

و برای UI (کنسول در حال اجرا لازم است):

```bash
COMPANY_UI_URL=http://127.0.0.1:8099 COMPANY_FOUNDER_TOKEN=... node tests/ui_workflow_mode.cjs
```
