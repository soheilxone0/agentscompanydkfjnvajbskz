# دور ۱۸ — اتصال به مدل واقعی (کلید RAVINQA_LIVE_API_KEY / tokenrouter / deepseek)

## دو مانع که نتوانستم دور بزنم

| مانع | شاهد |
|---|---|
| کلید در این سندباکس نیست | `env \| grep RAVINQA_LIVE_API_KEY` → خالی؛ کل فایل‌سیستم گشته شد |
| `tokenrouter.com` مسدود است | `https://api.tokenrouter.com/v1/models` → HTTP 000 |

**پس با مدل واقعی تست نشد.** این را نمی‌شود ادعا کرد.

## پس چه چیزی تست شد

مسیر واقعی را با یک **سرور سازگار با OpenAI** که عمداً مثل یک مدل کوچک واقعی
رفتار می‌کند تست کردم (JSON ناقص، اولین پاسخ bad، نقل‌قول جعلی، prose بی‌پاسخ):

## هفت باگ که با مدل «زنده» ظاهر شدند و رفع شدند

### ۱. کلید خوانده نمی‌شد (باگ اصلی)
`config.py` فقط `COMPANY_LLM_API_KEY` را می‌خواند. کلید شما با نام
`RAVINQA_LIVE_API_KEY` بود ← **در سکوت با مدل قلابی اجرا می‌شد.**
```python
# قبل: provider: mock   با کلید واقعی!
# بعد: provider: openai-compatible
```
**رفع:** `_first_env()` شش نام را می‌پذیرد.

### ۲. provider با کلید تنها، mock می‌ماند
با `<RAVINQA>_LIVE_API_KEY` تنها، `llm_provider` هنوز `mock` بود.
**رفع:** `_resolve_provider()` — کلید ⇒ provider، آدرس ⇒ base_url، مدل رایگان
DeepSeek. انتخاب صریح `COMPANY_LLM_PROVIDER=mock` همچنان غالب است.

### ۳. کلید در `repr(Settings)` لو می‌رفت
`repr=False` روی `llm_api_key`.

### ۴. یک JSON ناقص، کل پروژه را می‌کشت
```
error: Readiness answers were incomplete or invalid
```
**رفع:** `ReadinessFormatError` + ۳ بار تلاش. اما تفکیک مهم:
- پاسخ **ناقص** = خطای فرمت → تلاش مجدد
- **نقل‌قول جعلی** = قضاوت → **فوراً رد**

تست‌های امنیتی همین را تثبیت می‌کنند (`test_readiness.py` ۱۵ تست).

### ۵. ۶ تلاش build، همه با همان پرامپت
`describe_faults()` + `_files_block()` + `MAX_REPAIRS`. مدل حالا کد خودش را
می‌بیند و دقیقاً می‌داند چه خراب است.
**اندازه‌گیری:** `0.3` شکل/فریم ← `747.8` با یک ترمیم.

### ۶. خطای «nearly empty» با تطابق رشته از دست می‌رفت
probe می‌گفت `"almost nothing is drawn"` — کلمهٔ `"empty"` درش نبود.
**رفع:** `rects_per_frame < 8.0` (عدد، نه رشته).

### ۷. پاسخ prose مدل دور ریخته می‌شد
مدل واقعی برای «deliverable» متن Markdown می‌نویسد، نه JSON. کد آن را به
`"Nadia has no contribution this round."` تبدیل می‌کرد ← خروجی Strategy
همین جمله بود و دروازهٔ ربط آن را رد می‌کرد.
**رفع:** `PROSE_PURPOSES` — نوشتن، JSON اجباری ندارد.

## نتیجهٔ سرتاسری با مدل «زنده»

```
proj_d82443d8a4
  Strategy approved · Research approved · Engineering approved
  Finance approved · Product approved
  build.completed  the game loop runs and paints؛ populated
  project.finished completed
  VISUAL MATCH: 95.2/100 -- close in colour and light
  1 build (خراب) → 1 repair → populated
```

**اولین بار که کل پایپ‌لاین با مدلی که مثل مدل واقعی رفتار می‌کند تا انتها رفت.**

## `ravinqa doctor` — برای وقتی که من نیستم

```
$ ravina doctor
  [WARN] API key        no API key in the environment -- the offline model will be used
  [WARN] Provider       offline model (no work leaves this machine)
  ...
  To use a real model, set one variable and restart:
    Windows (PowerShell):  setx RAVINQA_LIVE_API_KEY "your-key"
    macOS / Linux:         export RAVINQA_LIVE_API_KEY=your-key
```

با کلید و endpoint قابل دسترس:
```
  [OK  ] Can connect    endpoint answered
  [OK  ] Can complete   the model answered (173 characters)

A live model answered. The company will use it.
```

پنج چیز را می‌سنجد: کلید، provider، مدل، اتصال، و یک فراخوانی واقعی (`--call`).
کلید را چاپ نمی‌کند. exit code ۱ = کلید نیست، ۲ = تنظیم است ولی کار نمی‌کند.

## چیزی که ادعا نمی‌کنم

- **با DeepSeek واقعی تست نشد.** نه کلید داشتم نه شبکه.
- سرور تست، مدل نیست — رفتار مدل کوچک را شبیه‌سازی می‌کند.
- آنچه ثابت شد: هر هفت شکست رفتاری که مدل واقعی ایجاد می‌کند، **حالا مدیریت
  می‌شود** — و روی کلید شما، `doctor` می‌گوید کدام لایه مشکل دارد.

## تست

```
865 passed in 299.07s
```
