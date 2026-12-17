# گیت‌هاب، نصب برنامه، و ارتقای ایجنت‌ها — تست واقعی

سه چیزی که خواستید، هر سه با اجرای واقعی تست شد. و در هر سه، **باگ پیدا شد**.

---

## ۱. سرچ در گیت‌هاب توسط ایجنت

### نتیجه

```
POST /api/tools/github/search  {"query":"ffmpeg"}
→ 12 نتیجه، اولی: FFmpeg/FFmpeg  (69,052 stars)
```

اینجا باگ قبلی رفع شده بود (فیلتر ارتباط نام). ولی این دور یک لایه
عمیق‌تر را تست کردم: `find_software` و `software_versions` که **داخل حلقهٔ
ریسرچ** صدا زده می‌شوند.

```
ffmpeg   → FFmpeg/FFmpeg   (relevance 3)   ← scrcpy حذف شد
blender  → blender, mcp-for-blender, awesome-blender
```

**ولی تست نکرده، ادعا نکنید:** GitHub از این sandbox با TLS کار می‌کند،
DuckDuckGo نه. جست‌وجوی وب با هر چهار موتور `ConnectError` می‌دهد.

---

## ۲. نصب برنامه توسط ایجنت‌ها

### شکاف واقعی که پیدا شد

ایجنت می‌توانست نرم‌افزار را **پیدا** کند، ولی هیچ راهی برای **نصب** نداشت.
`install_package` وجود نداشت. یعنی درخواست «هر اپی که می‌خواد را دانلود کند و
کار کند با آن» فقط نصفه پیاده شده بود.

### چه ساختم

یک نصب واقعی PyPI، با چهار محدودیت عمدی:

| تصمیم | چرا |
|---|---|
| نصب در **پوشهٔ جدا**، نه در مفسر در حال اجرا | یک پکیج نتواند ماژولی که شرکت به آن وابسته است را جایگزین کند |
| نسخهٔ دقیق از PyPI خوانده می‌شود | گزارش بگوید *چه* نصب شد، نه *چه* درخواست شد |
| `--no-deps` پیش‌فرض | درخت وابستگی بی‌مرز، یک ابزار کوچک را به ۴۰۰ مگابایت تبدیل می‌کند |
| بعد از نصب **import می‌شود** | نصبی که import نمی‌شود، شکست است نه «موفق با هشدار» |
| هیچ اسکریپتی اجرا نمی‌شود | نصب و اجرا دو عمل جدا هستند |

### اثبات واقعی

```
cowpy            → v1.1.5 | imports ✅ | 0.5s
python-dateutil  → v4.0.0 | imports ✅ | 0.6s
```

و فایل نصب‌شده واقعاً کار می‌کند:

```
 ____________________________________
< a real package installed from PyPI >
 ------------------------------------
```

### باگ اول: نام import را حدس می‌زدم

```
python-dateutil 4.0.0 installed but does not import:
ModuleNotFoundError: No module named 'python_dateutil'
```

نصب **موفق** بود، ولی نام import قابل پیش‌بینی نیست. `python-dateutil` نام
پوشه‌اش `dateutil` است. حالا نام از `top_level.txt` داخل `dist-info` خوانده
می‌شود — همان جایی که pip خودش می‌نویسد.

**این بدترین نوع خطاست:** یک نصب سالم به‌عنوان خراب گزارش می‌شد و بنیان‌گذار
باور می‌کرد.

### باگ دوم: پرامپت به مدل دروغ می‌گفت

نسخهٔ اول بلاک پرامپت می‌گفت «در این جلسه نصب شده و import کار می‌کند». ولی
فایل در پوشهٔ جداست — مدل بعدی آن را نمی‌بیند. یک مدل باورپذیر می‌گفت
«اجرایش کردم» و **گناه از پرامپت ما بود**. حالا:

> `NOT importable by this process, NOT on PATH, and no script was run.`
> `Do not tell the founder that you ran it.`

---

## ۳. ارتقای خود ایجنت‌ها

### بزرگ‌ترین یافتهٔ این دور

پروژه‌های واقعی قبلی را بررسی کردم:

```
realtest17: 12 attempt, همه "invalid strategy or evidence"
realtest18: 12 attempt, همه invalid
realtest19: 12 attempt, همه invalid
realtest20: 12 attempt, همه invalid
```

ارتقا **اجرا می‌شد** ولی هیچ‌وقت موفق نبود. (درست بود: مدل دابل آن زمان
پاسخ معتبر نمی‌داد — اعتبارسنجی سرسختانه رد می‌کرد. این رفتار درست است.)

### باگ سوم: درس ذخیره می‌شد ولی «هیچ‌چیز» گزارش می‌شد

وقتی مدل فقط `new_practice` می‌دهد:

1. درس در `learned_practices` **ذخیره می‌شود**
2. `state` می‌شود `no_change`
3. کد به `_apply` می‌رود که در این حالت رکورد نمی‌سازد → `conflict`
4. تاریخچهٔ ارتقا می‌گوید **«profile changed while reflecting»**

یعنی درس در انبار بود، در هر پرامپت بعدی تزریق می‌شد، و بنیان‌گذار
می‌دید «هیچ اتفاقی نیفتاد». حالا `practice_learned` گزارش می‌شود.

### باگ چهارم: خطای ارتقا غیرقابل‌دیباگ بود

```python
logger.warning("Reflection failed for %s (%s)", agent.agent_id, type(exc).__name__)
```

فقط **نام کلاس**. یک `TypeError` رخ داد و هیچ راهی برای فهمیدنش نبود. حالا
پیام کامل + `exc_info=True`. با همین اصلاح بود که فهمیدم خطا از spy خودم
بود، نه از محصول.

### اثبات زنجیرهٔ کامل — پروژهٔ واقعی

```
project proj_117c5f7b2d → 170 seconds
evolution attempts:
  business_strategist: practice_learned | learned practice learned:6c3794d048
  ceo:                 practice_learned | learned practice learned:188a3b2967
  copywriter:          practice_learned | learned practice learned:05dfa32c96
  developer:           practice_learned | learned practice learned:f1bf74ebf8
  financial_analyst:   practice_learned | learned practice learned:309a654a0d
  legal_risk:          practice_learned | learned practice learned:6e01ce047f
  marketing_specialist:practice_learned | learned practice learned:8bf55cd78c
  product_manager:     practice_learned | learned practice learned:1c3654dd30
  project_manager:     practice_learned | learned practice learned:b8b95b26b7
  qa_reviewer:         practice_learned | learned practice learned:ea8c7cbc6a
  researcher:          practice_learned | learned practice learned:26f384cd3d
  software_architect:  practice_learned | learned practice learned:2fbc8ae044
```

**۱۲ از ۱۲.** و از طریق API:

```
GET /api/agents/researcher/practices
learned: 1 | learned:26f384cd3d |
  "Before quoting a price or a version, check the date on the source and say when it was read."
```

### اثبات نهایی: درس واقعاً به پروژهٔ بعدی می‌رسد

```
پروژهٔ دوم، همان تیم:
prompts with 'PRACTICES YOU LEARNED' → از ۰ به ۳۸ پرامپت
```

یعنی درس فقط در دیتابیس نماند — واقعاً به مدل داده شد.

---

## جدول کامل یافته‌ها

| # | باگ | نوع | اثر |
|---|---|---|---|
| ۱ | ایجنت نمی‌توانست نص�� کند | شکاف کامل | «کار با اپ» غیرممکن بود |
| ۲ | نام import حدس زده می‌شد | گزارش غلط | نصب سالم، «خراب» گزارش می‌شد |
| ۳ | پرامپت ادعای اجرا می‌کرد | دروغ به مدل | مدل به بنیان‌گذار دروغ می‌گفت |
| ۴ | درس ذخیره می‌شد، «هیچ‌چیز» گزارش می‌شد | دروغ در تاریخچه | بنیان‌گذار ارتقا را نمی‌دید |
| ۵ | خطای ارتقا فقط نام کلاس | غیرقابل دیباگ | عیب‌یابی غیرممکن |

---

## اثبات نهایی

| | |
|---|---|
| pytest | **۸۱۴ passed** (۷ تست تازه) |
| GitHub search | ۱۲ نتیجهٔ واقعی |
| نصب واقعی | cowpy + python-dateutil، هر دو import موفق |
| ارتقا | ۱۲ از ۱۲ ایجنت درس واقعی |
| تزریق درس | ۰ → ۳۸ پرامپت در پروژهٔ بعدی |

## محدودیت‌ها

- **Blender نصب نشد**: `download.blender.org` از این sandbox با
  `SSL_ERROR_SYSCALL` بسته است. نصب واقعی PyPI تست شد، اما نصب آرشیو
  بزرگ نه.
- **جست‌وجوی وب**: هر چهار موتور `ConnectError`. کد تست دارد، جست‌وجوی
  موفق دیده نشد.
- **تست ارتقا با مدل دابل** انجام شد، نه با مدل تجاری واقعی. رفتار
  اعتبارسنجی با ورودی خراب (که قبلاً ۱۲ بار رد شد) با ورودی خوب سنجیده شد.
- **درس ۶ سقف دارد**: قدیمی‌ترین حذف می‌شود. اگر پرامپت بیش از ۶ درس داشت،
  من ندانسته‌ام چه چیزی حذف شده — فقط تعداد.
