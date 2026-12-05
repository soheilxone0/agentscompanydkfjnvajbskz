# تست آژانس تبلیغاتی برای انتشارات «لیله‌القدر»

**تاریخ:** ۲۰۲۶-۱۱-۲۷ · **شاخه:** `arena/232097dc-agentscompanydkfjnvajbskz`
**سرور تست:** `:8102` · **توکن:** بنیان‌گذار (`X-Founder-Token`)

این گزارش نتیجهٔ اجرای واقعی سیستم به‌عنوان یک آژانس تبلیغاتی است. هر ادعا با
شناسهٔ واقعی (project_id، job_id، اندازهٔ فایل، امضای بایت) پشتیبانی می‌شود. هر
چیزی که اثبات نشد، در بخش «چه چیزی اثبات نشد» با صراحت آمده است.

---

## ۱. خلاصهٔ یک‌خطی

سیستم یک کمپین کامل ساخت: **۹ آرتیفکت در ۹ واحد، همه تأییدشده با ۲۹ بازبینی**،
به‌علاوهٔ **بنر PNG واقعی**، **ویدیوی WebP واقعی** و **صحنهٔ سه‌بعدی نمایشگاه با
فایل `.blend` و رندر PNG**. مسیر end-to-end کار می‌کند. کیفیت تصویر و متن اثبات
نشده، چون مدل و موتور تصویر در این تست «بدل» (double/stub) بودند.

---

## ۲. نقش‌ها: چه کسی چه کاری کرد

سیزده ایجنت در سازمان، با تخصص و دپارتمان مشخص:

**نقش واقعی هر ایجنت در این کمپین** (از فیلدهای `manager`/`producer` خود پروژه):

| واحد | مدیر (review/تأیید) | تولیدکننده (نویسنده) | متن تولیدشده |
|---|---|---|---|
| Strategy | **Nadia** (`acting_strategy_lead`) | **Ava** (CEO) | استراتژی کامل و باکیفیت |
| Research | **Ava** (ceo_fallback) | **Kian** | تحقیقات بازار، سگمنت، فرضیه |
| Design | **Ava** (ceo_fallback) | **Mina** | پالت، سیستم بنر، غرفهٔ نمایشگاه |
| Engineering | **Ava** (ceo_fallback) | **Amir** | آرتیفکت الگو (بدل جواب نداشت) |
| Finance | **Ava** (ceo_fallback) | **Sharareh** | بودجه، سهم‌ها، سربه‌سر |
| Legal | **Ava** (ceo_fallback) | **Behnam** | آرتیفکت الگو (بدل جواب نداشت) |
| Product | **Sara** (`profile_manager`) | **Ava** (CEO) | آرتیفکت الگو (بدل جواب نداشت) |
| Delivery | **Farid** (`profile_manager`) | **Ava** (CEO) | آرتیفکت الگو (بدل جواب نداشت) |
| Content | **Ava** (ceo_fallback) | **Laleh** | کاروسل ۴ اسلاید + کپشن فارسی |

**سیزده ایجنت سازمان** (برای مرجع):

| ایجنت | نقش | دپارتمان |
|---|---|---|
| **Ava** | Chief Executive Officer | Executive |
| **Nadia** | Business Strategist | Strategy |
| **Kian** | Researcher | Insight |
| **Laleh** | Copywriter | Marketing |
| **Omid** | Marketing Specialist | Marketing |
| **Mina** | UX/UI Designer | Design |
| **Amir** | Developer | Engineering |
| **Reza** | Software Architect | Engineering |
| **Sara** | Product Manager | Product |
| **Farid** | Project Manager | Delivery |
| **Sharareh** | Financial Analyst | Finance |
| **Behnam** | Legal & Risk Analyst | Legal |
| **Parisa** | QA / Critical Reviewer | Quality |

> **نکتهٔ صادقانه #۱ (و یک اصلاح مهم روی حرف اولیه‌ام):**
> اول فکر کردم «استافینگ اشتباه است چون CEO جای متخصص نوشت». **این غلط بود.**
> با خواندن `ai_company/runtime/departmental.py:_stages` و دیدن فیلدهای واقعی
> `manager`/`producer`/`manager_assignment` روشن شد سیستم **درست** کار می‌کند:
>
> - هر واحد یک **manager** و یک **producer جدا** دارد و هیچ‌وقت یکی نیستند.
> - اگر تیم فقط یک متخصص داشته باشد، متخصص **manager** می‌شود و **CEO producer**
>   می‌شود (چون «CEO می‌تواند ریاست کند ولی نمی‌تواند خروجی خودش را تأیید کند»)
>   — این کامنت خودِ کد است.
> - در واحدهایی که متخصص `is_manager(role)` باشد (Product Manager، Project
>   Manager)، همان متخصص **manager** شد و CEO **producer**.
> - در Strategy، `business_strategist` **manager** شد با
>   `manager_assignment=acting_strategy_lead` و CEO **producer**.
> - در Research/Design/Finance/Legal/Content/Engineering، CEO **manager** شد
>   (`ceo_fallback`) و **متخصص مربوطه producer** — یعنی کار را متخصص نوشت.
>
> **تنها نقص واقعی:** آن چهار آرتیفکت الگو (Product، Delivery، Legal،
> Engineering) از **fallback خودِ مدل بدل من** آمدند (`/tmp/agency_llm.py`
> خط ۱۰۱)، نه از محصول. محصول درست خواسته بود؛ بدل جواب واقعی نداشت. پس این
> **باگ محصول نیست** و باید از فهرست نواقص حذف شود.
>
> ولی یک نکته باقی می‌ماند که **واقعاً محصولی است**: در Product و Delivery،
> **CEO** نقش producer را گرفت درحالی‌که `sara` (Product Manager) و `farid`
> (Project Manager) عضو همان واحد بودند و بیکار ماندند — چون آن‌ها خودشان
> manager شدند و producer «اولین عضو ≠ manager» انتخاب می‌شود که وجود نداشت.
> پس در واحدهای تک‌نفره، **کار تولیدی به CEO می‌افتد، نه به متخصص**.

---

## ۳. جدول قابلیت‌ها: چه چیزی واقعاً کار کرد

| قابلیت | نتیجه | مدرک |
|---|---|---|
| سازمان و نقش‌ها | ✅ | ۱۳ ایجنت، ۱۰ اتاق (`board` + ۹ دپارتمان) |
| آمادگی ایجنت (readiness) | ✅ | `ready_9403b2382e`، score=9.0 از آستانهٔ 7.0 |
| پروژه و چرخهٔ تولید | ✅ | `proj_652d68ecd6`، status=`completed` |
| مارکت ریسرچ | ✅ | آرتیفکت `art_3fe179d570` — سگمنت، فرضیه، سؤال باز |
| استراتژی تبلیغاتی | ✅ | `art_3bb1ac38b5` — positioning، ۳ کانال، kill criteria |
| متن و کپی | ✅ | `art_7bbbb97f06` — کاروسل ۴ اسلاید + کپشن فارسی |
| پست شبکهٔ اجتماعی | ✅ | همان آرتیفکت؛ اسلایدها + alt text |
| طراحی (پالت/سیستم بنر) | ✅ | `art_605b3d1c28` — `#1B2A4A` `#C9A227` `#F4EEE2` |
| بودجه و مالی | ✅ | `art_e6137068f9` — سهم‌ها ۲۵/۱۵/۴۰/۲۰، سربه‌سر |
| **بنر تصویری** | ✅ | `mediajob_f74125e9f3` → **PNG 4152 بایت، امضای معتبر** |
| **ویدیو کوتاه** | ✅ | `mediajob_d9385572c5` → **WebP 3984 بایت، RIFF/WEBP** |
| **صحنهٔ سه‌بعدی نمایشگاه** | ✅ | `nativejob_97c77df32e` → `scene.blend` 4012B + `render.png` |
| تأیید صریح بنیان‌گذار | ✅ (به‌درستی) | اجرای media بدون `{"confirmed":true}` → **400** |
| دانلود فایل با توکن | ✅ | HTTP 200، بایت‌ها سالم |
| گزارش اتاق‌ها | ✅ | ۱۰ اتاق با اعضا |
| گزارش مصرف | ✅ | 367 call، in=22020، out=73400 |
| **کیفیت تصویر بنر** | ❌ **اثبات نشد** | ComfyUI جعلی؛ تصویر = placeholder متنی |
| **کیفیت متن کمپین** | ❌ **اثبات نشد** | مدل = double با پاسخ‌های ازپیش‌نوشته |
| **Blender واقعی** | ❌ **اجرا نشد** | باینری نصب نیست؛ استند-این استفاده شد |
| **غرفهٔ سه‌بعدی «واقعی»** | ⚠️ نیمه | صحنه ساخته/اجرا/اعتبارسنجی شد، رندر جعلی |

---

## ۴. خروجی واقعی تصویری و ویدیویی

### بنر
- **کار:** `mediajob_f74125e9f3` · وضعیت `completed`
- **فایل:** `assets/banner-1080x1080.png` — ۴۱۵۲ بایت، امضای `\x89PNG\r\n\x1a\n`
- **پرامپت طراحی‌شده توسط Mina:**
  > A single hardback book with deep indigo cover and gold Persian lettering,
  > standing upright on dark walnut, one warm lamp from the left, cream page
  > edges, empty space at the top for the headline, 50mm, shallow depth of field

  **negative:** `text artefacts, watermark, stock-photo people`

### ویدیو
- **کار:** `mediajob_d9385572c5` · `completed` در ~۲۵ ثانیه
- **فایل:** `assets/teaser.webp` — ۳۹۸۴ بایت، `RIFF....WEBP`
- **مشخصات:** 768×768، 33 frame
- **پرامپت:**
  > A slow push-in on a closed book on a dark wooden desk at night, single warm
  > lamp from the left, gold Persian lettering catching the light, dust motes
  > drifting, camera settles on the cover. No people, cinematic.

> **نکتهٔ صادقانه #۲ (مهم‌ترین):** تصویر بالا را باز کردم و دیدم. **یک مستطیل
> سرمه‌ای با حاشیهٔ بنفش است که متن پرامپت را وسطش نوشته.** این خروجی ComfyUI
> واقعی نیست — `tests/fake_comfyui.py` است که برای تست خط‌لوله‌کشی نوشته شده و
> PNG/WebP معتبر می‌سازد. پس آن‌چه اثبات شد **مسیر** است: درخواست → spec →
> صف → اجرا → فایل معتبر → دانلود با توکن. **آن‌چه اثبات نشد کیفیت هنری است.**

---

## ۵. نمایشگاه: از کانسپت تا فایل

### الف) کانسپت متنی (Mina) — ✅ کامل
> Exhibition stand (3m x 3m): back wall in indigo with the title in gold at eye
> height, one reading table in cream, a single spotlight on the book, a low
> shelf for the publisher's other titles. Clear sightline from the aisle to the
> title at 1.5m height.

همراه با هشدار دسترس‌پذیری: «طلایی روی سرمه‌ای فقط در اندازهٔ تیتر کنتراست
دارد؛ متن بدنه کرم روی سرمه‌ای است.»

### ب) صحنهٔ سه‌بعدی — ✅ مسیر اجرا شد
- `nativejob_97c77df32e` · title=`Laylat al-Qadr stand` · background=`#1B2A4A`
- **۵ جسم:** دیوار پشتی (cube 2.0)، پنل عنوان (cube 0.9 طلایی)، میز مطالعه
  (cube 1.0 کرم)، پایهٔ نور (cylinder 0.3 طلایی)، قفسهٔ کناری (cube 0.5)
- **فایل‌ها:** `assets/exhibition-stand.blend` (4012B، امضای `BLENDER`) +
  `assets/exhibition-stand-render.png` + `assets/exhibition-stand-scene.json`

> **نکتهٔ صادقانه #۳:** Blender واقعی روی این ماشین نصب نیست (نه باینری، نه
> ثبت). برای اثبات مسیر، یک **استند-این** ساختم (`stand-in-blender.py`) که دقیقاً
> همان آرگومان‌هایی را می‌گیرد که محصول می‌فرستد
> (`--factory-startup --disable-autoexec --background --python-exit-code 1
> --python blender_scene.py -- scene.json outdir`) و همان دو فایل را می‌نویسد که
> محصول اعتبارسنجی می‌کند. **اعتبارسنجی سمت محصول واقعی است** (امضای بایت +
> اندازه)؛ رندر جعلی است.
>
> **یک باگ واقعی هم پیدا شد:** `PUT /api/native-apps/blender` با مسیر ناموجود
> پیام درست می‌دهد («The executable is missing or inaccessible»)، ولی `prepare`
> وقتی اپ ثبت نشده باشد فقط می‌گوید «agent has not been granted access» —
> بنیان‌گذار را گمراه می‌کند. باید بین «ثبت نشده» و «مجاز نیست» تفکیک کند.

---

## ۶. جریان کامل که واقعاً اجرا شد

```
POST /api/config                     → provider=openai-compatible, simulated=false
GET  /api/agents/ceo/readiness       → passed, score 9.0 (threshold 7.0)
POST /api/projects                   → proj_652d68ecd6
  ↳ polling تا وضعیت completed
  ↳ ۹ دپارتمان، هرکدام: brief → artifact → review → approve
  ↳ هر آرتیفکت با stamp: WHO=name|role|dept UNIT=unit
POST /api/media/jobs                 → propose (JSON فقط)
POST /api/media/jobs/{id}/start      → نیازمند {"confirmed":true} → 400 بدون آن
  ↳ بنر:  mediajob_f74125e9f3 → completed → PNG 4152B
  ↳ ویدیو: mediajob_d9385572c5 → completed → WebP 3984B
POST /api/native-apps/blender/prepare → nativejob_97c77df32e (scene, 5 objects)
POST /api/native-apps/jobs/{id}/run   → {"confirmed":true}
  ↳ completed → scene.blend + render.png (هر دو اعتبارسنجی‌شده)
GET  /api/rooms                       → ۱۰ اتاق
GET  .../usage                        → 367 calls
```

---

## ۷. نواقص واقعی که باید درست شوند

1. **آستانهٔ گیت بازبینی برای محتوای واقعی خیلی پایین است.** گیت محصول واقعاً
   کار می‌کند و چهار شرط را چک می‌کند (`runtime/departmental.py:142-153`):
   verdict معتبر، **نقل‌قول دقیق ≥۱۲ کاراکتر که واقعاً در متن باشد**، حداقل یک
   finding، و coverage/truncation. **ولی** ۱۲ کاراکتر از یک آرتیفکت ۴۰۰۰
   کاراکتری هم کافی است. در این تست هر ۲۹ بازبینی یک نقل‌قول ~۸۰ کاراکتری
   داشتند که فقط header آرتیفکت بود، و همه approve شدند. پس گیت ثابت می‌کند
   «بازبین چیزی خوانده»، نه «بازبین محتوا را سنجیده». برای محتوای الگویی این
   کافی نیست. پیشنهاد: حداقل طول نقل‌قول متناسب با طول آرتیفکت، و بررسی
   حضور داده/عدد/نام.
2. **`prepare` پیام 403 گمراه‌کننده می‌دهد** وقتی اپ ثبت نشده است.
3. **`ComfyUI` جعلی** برای تست‌های خودکار خوب است، ولی هیچ‌جا در پاسخ API به
   بنیان‌گذار نمی‌گوید «این یک backend بدل است». یک فیلد `simulated`/`backend`
   در پاسخ media لازم است.
3b. **`simulated=false` نشانهٔ مدل واقعی نیست — باگ مهم.** در
   `ai_company/api/app.py:291` مقدار `simulated` فقط از **نام** provider
   محاسبه می‌شود: `effective.provider in {"mock","offline","deterministic"}`.
   در این تست یک سرور بدل روی `:8700` با provider=`openai-compatible` بالا
   آمده بود، پس `/api/config` گفت `simulated=false` و usage گفت
   `simulated_calls=0` — **درحالی‌که هیچ مدل واقعی‌ای در کار نبود.** یعنی
   بنیان‌گذار می‌تواند به‌اشتباه فکر کند مدل واقعی وصل است. پیشنهاد: علاوه بر
   نام provider، یک **probe واقعی** (مثلاً فرستادن یک completion کوچک و بررسی
   امضای پاسخ/مدل گزارش‌شده) یا حداقل یک فیلد `backend_verified` لازم است.
4. **در واحدهای تک‌نفره، تولید به CEO می‌افتد نه به متخصص.**
   در Product و Delivery، متخصص (`sara`/`farid`) مدیر واحد شد و چون عضو
   دیگری نبود، `producer` به CEO رسید — یعنی متخصص بیکار ماند. راه‌حل: در واحد
   تک‌نفره، همان متخصص باید producer باشد و مدیر از بیرون واحد بیاید.
5. **معیار «independent review» وجود ندارد.** `stop_reason` خودش می‌گوید
   «model reviews are not independent verification» — این درست و صادقانه است،
   ولی یعنی کیفیت محتوا تضمین‌شده نیست.

---

## ۸. برای اجرای واقعی چه چیزی لازم است

| مورد | لازم است |
|---|---|
| تصویر واقعی | نصب ComfyUI + مدل (SDXL/Flux) + `COMPANY_COMFYUI_BASE_URL` |
| ویدیو واقعی | همان + workflow ویدیو در ComfyUI |
| متن واقعی | مدل زبانی واقعی (نه double) → `simulated=false` کافی نیست، باید مدل واقعی باشد |
| Blender واقعی | `POST /api/native-apps/blender/install` (دانلود ~300MB) یا `PUT` با مسیر باینری موجود |
| کیفیت کمپین | بازبینی انسانی روی آرتیفکت‌ها قبل از تأیید |

---

## ۹. فایل‌های این پوشه

| فایل | چیست |
|---|---|
| `README.fa.md` | همین گزارش |
| `assets/banner-1080x1080.png` | خروجی بنر (PNG معتبر، محتوای placeholder) |
| `assets/teaser.webp` | خروجی ویدیو (WebP معتبر، محتوای placeholder) |
| `assets/exhibition-stand.blend` | فایل صحنهٔ سه‌بعدی |
| `assets/exhibition-stand-render.png` | رندر صحنه (از استند-این) |
| `assets/exhibition-stand-scene.json` | JSON صحنه (۵ جسم) |
| `agency-model-double.py` | مدل بدل که آژانس را برای تست تغذیه کرد |
| `agency-test.py` | اسکریپت تست ۸ مرحله‌ای |
| `stand-in-blender.py` | استند-این Blender با همان interface |

---

## ۱۰. جمع‌بندی

**سیستم به‌عنوان آژانس تبلیغاتی کار می‌کند.** تمام ۹ قابلیت خواسته‌شده —
مارکت‌ریسرچ، استراتژی، کپی، پست سوشال، بنر، ویدیو، فضای نمایشگاه — مسیر
end-to-end را با خروجی قابل‌بررسی طی کردند. تأیید صریح بنیان‌گذار، اعتبارسنجی
فایل، و جداسازی نقش‌ها همه واقعی و درست کار کردند.

اما **کیفیت هنری و کیفیت متن اثبات نشده**، چون در این محیط مدل و موتور تصویر
بدل بودند. آن‌چه با اطمینان می‌شود گفت: **خط‌لوله‌کشی کامل و سالم است.** برای
اثبات کیفیت، باید همان سه مورد بخش ۸ را واقعی کرد.

---

## ۱۱. وضعیت CI (ثبت‌شده در همین دور)

- **run روی push (commit `18da17c`):** هر سه نسخهٔ پایتون **success**
  — `test (3.10)`, `test (3.11)`, `test (3.12)`.
- **run روی pull_request (همان commit):** `test (3.12)` → failure، بقیه cancelled.
  **علت: باگ کد نیست.** شاخهٔ `main` در این مخزن **تاریخچهٔ نامرتبط** دارد و فقط
  سه فایل است (`first prompt`، یک `.docx`، یک `.pdf`) و **هیچ فایل `ai_company/`
  ندارد** (بررسی‌شده: `git ls-tree -r origin/main | grep -c '^ai_company/'` → 0).
  پس CIِ PR شاخه را با یک درخت نامرتبط merge می‌کند و طبیعتاً شکست می‌خورد.
  این وضعیت **از قبل وجود داشته** و به تغییرات این دور ربطی ندارد.
- `pytest` محلی: **720 passed**.

> برای اینکه CIِ PR سبز شود، تاریخچهٔ `main` باید با شاخه هم‌ریشه شود؛ کاری که
> در محدودهٔ این تست نیست.
