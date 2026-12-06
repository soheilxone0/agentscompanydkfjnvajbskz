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

---

# پیوست: پاسخ به سؤالات دور دوم

## ۱. آیا ایجنتی برای بازبینی کیفیت هنری هست؟

**نه، ولی سیستم دقیقاً می‌داند چنین نقشی لازم است — و می‌شود ساختش.**

شواهد کد:
- `ai_company/core/collaboration.py:939` — پرامپت CEO در حالت دپارتمانی
  می‌گوید: «…quality control and any content manager, **art director**,
  writers, AI-content and **graphic specialists** actually needed…». یعنی
  محصول از مدل می‌خواهد مدیر هنری را انتخاب کند.
- `ai_company/org/departments.py:41` — `is_manager` صریحاً می‌گوید
  «An art director is a specialist creative lead, not automatically the
  manager». محصول مدیر هنری را می‌شناسد.
- `ai_company/org/departments.py:39` — در `department_kind`، «art director»
  و «graphic» به واحد `content` مسیریابی می‌شوند.

### تست واقعی: مدیر هنری ساختم و کار کرد

سند بنیان‌گذار آپلود کردم که صریحاً «مدیر هنری بساز» می‌خواست
(`POST /api/ceo/document` با `workflow_mode=departmental`):

| چه چیزی | نتیجه |
|---|---|
| اجازهٔ ساخت نقش | `autonomous_roles_authorized: true` (از `founder_document_submission`) |
| ایجنت ساخته‌شده | `auto_4bae5f1c5e` — **Art Director**، دپارتمان Design، status=active |
| واقعاً کار کرد؟ | **بله** — producer واحد Design شد و آرتیفکت `art_8dce9f754d` را نوشت |

آرتیفکت او (بخش «Visual direction and exhibition stand») با پالت، سیستم بنر
و کانسپت غرفه — همان محتوایی که قبلاً به Mina نسبت داده می‌شد.

### ولی یک شکاف واقعی: مدیر هنری «بازبین» نمی‌شود

در همان پروژهٔ `proj_67159a7b7f`، فیلد `quality_reviewers` هر ۹ واحد فقط
`['qa_reviewer']` بود. مدیر هنری تولید کرد ولی **هیچ بازبینی هنری** انجام نشد.

علت در `runtime/departmental.py:_stages` است: فقط عضوی که
`member_kind(...) == "quality"` باشد بازبین همهٔ واحدها می‌شود. مدیر هنری در
دپارتمان Design مقدار `other:design` می‌گیرد، پس از این مسیر حذف می‌شود.

### راه‌حلی که کار می‌کند (اثبات‌شده)

یک نقش **جدا** در دپارتمان **Quality** با عنوان «Visual Quality Reviewer»
پیشنهاد دادم. نتیجه در پروژهٔ `proj_0e6d179d04`:

| چه چیزی | نتیجه |
|---|---|
| ایجنت | `auto_9a103c831a` — Visual Quality Reviewer، دپارتمان Quality |
| `quality_reviewers` | در **هر ۹ واحد** حاضر: `['qa_reviewer', 'auto_9a103c831a']` |
| بازبینی‌های واقعی | **۹ بازبینی**، همه `approve` با نقل‌قول دقیق از آرتیفکت |

پس **مسیر درست** این است: نقش بازبین بصری را در دپارتمان Quality تعریف کنید،
نه Design.

### محدودیت سختی که باید بدانید

بازبین فقط **متن** می‌بیند، نه پیکسل. در `runtime/departmental.py:121`:
`reviewed = artifact.content[:MAX_REVIEW_ARTIFACT_CHARS]` — فقط رشتهٔ متن.
هیچ فایلی، هیچ تصویری، هیچ `job_id` مدیایی به بازبین داده نمی‌شود. در
پروژهٔ `proj_0e6d179d04` هم `metadata` هیچ کلید `media_jobs` ندارد.

**یعنی حتی بازبین بصری هم نمی‌تواند بگوید «این بنر زیباست».** او فقط می‌تواند
بگوید «این متنِ بریف خوب است». برای کیفیت هنری واقعی سه چیز لازم است:
۱) پیوند job مدیا به آرتیفکت، ۲) دادن تصویر به یک مدل بینایی (VLM)،
۳) معیار پذیرش مکتوب (پالت، ترکیب‌بندی، خوانایی).

## ۲. خروجی‌ها را کجا ببینم؟

سه راه، از ساده به کامل:

**الف) در همین ریپو (برای دیدن فوری):**
- `docs/agency-test-2026-11-27/assets/banner-1080x1080.png` — بنر
- `docs/agency-test-2026-11-27/assets/teaser.webp` — ویدیو
- `docs/agency-test-2026-11-27/assets/exhibition-stand.blend` — فایل صحنه
- `docs/agency-test-2026-11-27/assets/exhibition-stand-render.png` — رندر

**ب) با اجرای کنسول (پیشنهاد می‌شود — کنسول هنوز زنده است):**
```
PYTHONPATH=/tmp/agencyenv .venv/bin/python -m uvicorn ai_company.api.app:app --host 0.0.0.0 --port 8102
```
بعد در مرورگر با هدر `X-Founder-Token: agency-token-1111222233`:
- `/api/dashboard` — همه پروژه‌ها
- `/api/projects/<id>` — جزئیات، ۹ واحد، بازبینی‌ها
- `/api/media/jobs/<id>/file/<name>` — دانلود فایل
- `/api/native-apps/jobs/<id>` — جزئیات صحنه

**ج) UI مرورگر:** خودِ اپ یک رابط دارد (`ui/app.js`) که با همان توکن
`X-Founder-Token` کار می‌کند. برای دیدن ساده‌تر، `?token=` را در localStorage
بگذارید یا از هدر استفاده کنید.

## ۳. Blender فقط مثال بود

**درست است و مهم.** دو مسیر مستقل وجود دارد:

| مسیر | چیست | وضعیت |
|---|---|---|
| **media studio** | تصویر/ویدیو از طریق ComfyUI، `kind` = `image`/`video` | عمومی؛ هر تصویر و ویدیویی |
| **native apps** | صحنهٔ سه‌بعدی از طریق Blender/Unity | فقط Blender `scene_adapter=True` |

بررسی `GET /api/native-apps`:
- `blender` → `scene_adapter: true` — «Founder-approved, limited primitive
  scenes and renders» (فقط اشکال اولیه: cube/sphere/cylinder/cone/torus)
- `unity` → `scene_adapter: false` — «Registration only; project editing and
  builds are not implemented»

و `MEDIA_KINDS = {"image", "video"}`. پس **مسیر واقعی و عمومی برای کار هنری،
همان media studio است** و Blender یک آداپتر تخصصی برای صحنه‌های سه‌بعدی است.
اگر کارخانهٔ شما نقاشی، پوستر، عکس یا ویدیو می‌خواهد، مسیر `media` است.
اگر ماکت سه‌بعدی غرفه می‌خواهد، مسیر `native apps` است. Blender اجباری نیست.

## ۴. چرا «مدیر کله» ایجنت جدید اضافه نکرد؟

**چون اجازه نداشت — و این طراحی درست است.**

کد در `core/collaboration.py:865`:
```python
autonomous = intake.get("autonomous_roles_authorized") is True
allow_new  = autonomous and not already_staffed and not project.team
```

و این مقدار **فقط** در یک جا ست می‌شود: `api/app.py:727`، داخل
`POST /api/ceo/document` — یعنی **وقتی بنیان‌گذار یک فایل سند آپلود کند**.

در تست اول ما (`proj_652d68ecd6`) پروژه با یک **درخواست متنی** ساخته شد، نه
سند. بررسی واقعی:
```
ceo_intake present: False
autonomous_roles_authorized: None   →   allow_new = False
ceo_proposed_team: 12 (فقط از roster موجود)
```
پس CEO فقط از ۱۳ ایجنت موجود انتخاب کرد. **هیچ نقشی از دست نرفت؛ او اجازه
نداشت.**

وقتی سند آپلود کردم (`proj_67159a7b7f`) همان CEO **فوراً** سه نقش ساخت:
`auto_f9dedb6107` (Research Manager)، `auto_6c4110e912` (Content Manager)،
`auto_4bae5f1c5e` (Art Director).

**یک نکتهٔ صادقانه:** `POST /api/ceo/document` پیش‌فرض `workflow_mode="flat"`
دارد، نه `departmental`. اگر `workflow_mode=departmental` را صریح نفرستید،
سند در **حالت تیمی** اجرا می‌شود و آنجا با
`round budget exhausted (6 rounds)` متوقف می‌شود. من در تست اول همین اشتباه را
کردم و پروژه failed شد. با `-F "workflow_mode=departmental"` درست کار کرد.
**این یک تلهٔ واقعی UI/API است** که بنیان‌گذار را گمراه می‌کند.

## ۵. آیا تسک‌ها درست پخش شد و بروکراسی رعایت شد؟

**تا حد زیادی بله، با سه نقص مشخص.**

### چیزی که درست کار کرد

| معیار | نتیجه |
|---|---|
| تفکیک نقش‌ها | ✅ هیچ ایجنتی هم‌زمان نویسنده و تأییدکنندهٔ خودش نبود |
| سلسله‌مراتب | ✅ `manager_reports_to` درست ست شد (founder/ceo/strategy lead) |
| تأیید مستقل | ✅ `excluded = quality_reviewers ∪ {author, manager}` |
| سه لایهٔ بازبینی | ✅ کیفیت + مدیر واحد + هیئت مدیران، هر ۹ واحد |
| رد پای مالکیت | ✅ هر آرتیفکت `WHO=name\|role\|dept UNIT=unit` دارد |
| بازبینی واقعی | ۲۹ بازبینی در تست اول، ۳۰ و **۳۹** در تست‌های سند |

### ~~نقص ۱: اعضای واحد بیکار می‌مانند~~ — **این ادعا غلط بود، تصحیح شد**

اول نوشتم `software_architect` و `marketing_specialist` «صفر کار کردند». بعد
پیام‌های واقعی را از دیتابیس خواندم:

```
software_architect     msg1 len=56  'summary: Done. ...'
marketing_specialist   msg1 len=56  'summary: Done. ...'
ux_designer            msg1 len=56  'summary: Done. ...'  msg2 len=720 (آرتیفکت)
```

**همهٔ اعضا یک نوبت گرفتند و صحبت کردند** (`departmental.py:245` یک حلقهٔ
`for member in members` دارد). من فقط آرتیفکت‌ها را شمرده بودم و پیام‌ها را نه.
پس این نقص **وجود ندارد**. تنها نکتهٔ باقی‌مانده این است که آن پیام ۵۶
کاراکتری از **بدل من** می‌آمد و محتوای واقعی نداشت.

### نقص ۲: در واحد تک‌نفره، تولید به CEO می‌افتد

واحدهایی که متخصصشان `is_manager` است (Product با Sara، Delivery با Farid):
متخصص **manager** شد و چون عضو دیگری نبود، `producer = ceo`. یعنی Sara و
Farid مدیر بودند ولی **کار تولیدی را CEO انجام داد**.

### نقص ۳: گیت تأیید آستانهٔ پایینی دارد

هر ۲۹ بازبینی یک نقل‌قول ~۸۰ کاراکتری داشتند که فقط header آرتیفکت بود
(`WHO=... UNIT=...`). `runtime/departmental.py:142` فقط `len(quote) >= 12` و
`quote in reviewed` را چک می‌کند. پس گیت ثابت می‌کند «بازبین چیزی خوانده»،
نه «محتوا را سنجیده».

### پاسخ کوتاه

تسک‌ها **درست پخش شد** (هر واحد producer و manager جدا داشت، دسترسی‌ها
رعایت شد، هیچ‌کس خودش را تأیید نکرد). بروکراسی **رعایت شد** (سه لایه بازبینی
+ هیئت مدیران برای هر واحد). ولی **بهره‌وری کامل نبود**: دو متخصص بیکار
ماندند، دو واحد تولید را به CEO سپردند، و آستانهٔ گیت پایین است.

---

# پیوست ۲: نقص‌ها **واقعاً** درست شدند (این بار در کد)

دور قبل فقط گزارش نوشتم و هیچ کد محصول را تغییر ندادم. این دور سه نقص را
در کد درست کردم، برای هرکدام تست نوشتم، و در **سرور واقعی** اثبات کردم.

## اصلاح ۱ — پیام 403 گمراه‌کننده

**فایل:** `ai_company/core/native_apps.py` — `authorize_agent`

قبلاً چهار علت مختلف یک پیام می‌گرفتند: «The agent has not been granted
access to this native application». حالا:

| علت واقعی | پیامی که بنیان‌گذار می‌بیند |
|---|---|
| اپ ثبت نشده | `Blender has not been registered on this server yet. Register the executable first, then grant the agent access.` |
| ثبت شده ولی خاموش | `Blender is registered but disabled. Enable it before an agent can use it.` |
| روشن ولی ایجنت نه در allowlist | `The agent has not been granted access to Blender. Add it to the application's allowed agents.` |

**اثبات زنده** (دیتابیس تازه، هیچ اپی ثبت نشده):
```
A) unregistered -> 403 | Blender has not been registered on this server yet.
                          Register the executable first, then grant the agent access.
```

## اصلاح ۲ — `simulated=false` که دروغ می‌گفت

**فایل‌ها:** `ai_company/core/llm.py` (تابع جدید `model_backend_report`)،
`ai_company/api/app.py` (`GET /api/config`)

`simulated` فقط **نام** provider را می‌سنجید، پس یک سرور بدل با
`openai-compatible` «مدل واقعی» به‌نظر می‌رسید. حالا `/api/config` یک فیلد
`backend` دارد که صادقانه می‌گوید **چه چیزی اثبات شده و چه چیزی نه**:

```json
"simulated": false,
"backend": {
  "simulated": false,
  "verified": false,
  "destination": "loopback",
  "host": "127.0.0.1",
  "warnings": [
    "The endpoint is on this machine (loopback). A local server can be the real model, a smaller local model, or a test double; the response looks identical.",
    "No prompt was sent, so this does not prove the model is live or that its output is any good. Send a real request and inspect the result before trusting it."
  ],
  "note": "Provider name and URL are configuration, not proof of a working model."
}
```

**نکتهٔ مهم:** این تابع **ادعای تأیید نمی‌کند**. `verified: false` یعنی «هیچ
درخواستی فرستاده نشد، پس نمی‌دانیم». برای mock داخلی `verified: true` و
`destination: offline` است — آن یکی قطعی است.

**اثبات زنده روی همان سروری که در تست استفاده کردم:**
```
simulated (old field): False
destination : loopback | verified: False
```

## اصلاح ۳ — گیت بازبینی که با ۸۰ کاراکتر header تأیید می‌کرد

**فایل:** `ai_company/runtime/departmental.py` — `_evidence_depth_error`

گیت قبلی فقط `len(quote) >= 12` و «نقل‌قول داخل متن باشد» را چک می‌کرد. در
تست واقعی، هر ۲۹ بازبینی یک نقل‌قول ~۸۰ کاراکتری داشتند که فقط برچسب
`WHO=...` بود. حالا دو شرط متناسب اضافه شده:

1. **نسبت:** نقل‌قول باید حداقل ۲٪ طول آرتیفکت باشد (سقف ۲۰۰ کاراکتر).
2. **عمق:** نقل‌قول نباید داخل **مقدمه** (برچسب‌ها + عنوان‌ها) تمام شود؛ باید
   به اولین خط نثر واقعی برسد.

**اثبات در جریان واقعی** (`proj_a5ddd8f567`، همان بدل، همان پروژه):

| | قبل از اصلاح | بعد از اصلاح |
|---|---|---|
| تعداد بازبینی | ۳۹ | ۳۹ |
| تأیید با شاهد کمعمق | **۳۹** | **۰** |
| شاهد Strategy | `WHO=Ava\|Chief Executive Officer\|Executiv...` | `Positioning: 'the book you give when the night matters more than the gift'.` |
| شاهد Research | `WHO=Kian\|Researcher\|Insight UNIT=Researc...` | `Segment: Iranian readers aged 25-45 who buy literary fiction as gifts...` |
| وضعیت پروژه | completed | completed |

و اگر بازبین واقعاً سطحی جواب بدهد، پروژه **متوقف** می‌شود نه تأیید:
```
stop_reason: Strategy still needs revision after the configured round budget
gate_reasons: ['Approval evidence stops inside the opening preamble (a label and
               headings) and never reaches the body of the output']
```
این رفتار درست است: گیت واقعاً جلوی تأیید بی‌پشتوانه را می‌گیرد.

## تست‌ها

`tests/test_agency_test_findings.py` — **۱۵ تست جدید**، همه پاس:

| گروه | تست‌ها |
|---|---|
| native apps | ثبت‌نشده / خاموش / نه در allowlist سه پیام **متفاوت** می‌دهند |
| backend | loopback بدل «verified» نیست · mock «offline» است · URL خالی گزارش می‌شود |
| review gate | header رد می‌شود · بدنه قبول · Markdown بدون برچسب سالم می‌ماند · عنوان تنها کافی نیست · نقل‌قول کوتاه برای متن بلند رد می‌شود |

یک تغییر لازم در mock محصول هم شد: `MockLLM` برای `department_review` قبلاً
`[:80]` از header را برمی‌داشت — که دقیقاً همان رفتاری است که گیت حالا رد
می‌کند. حالا از بدنه نقل‌قول می‌کند (`ai_company/core/llm.py`)، پس mock هم
همان استانداردی را رعایت می‌کند که یک بازبین واقعی باید.

```
pytest tests/  →  735 passed
```

## نواقصی که **درست نشدند** (صادقانه)

| نقص | چرا |
|---|---|
| بازبین هنری پیکسل نمی‌بیند | نیازمند پیوند job مدیا به آرتیفکت + مدل بینایی؛ تغییر معماری است |
| مدیر هنری به‌طور خودکار بازبین نمی‌شود | راه‌حلش **استفاده** است: نقش را در دپارتمان Quality بسازید (اثبات‌شده) |
| در واحد تک‌نفره CEO تولید می‌کند | `producer` باید «اولین عضو ≠ manager» باشد؛ اگر عضوی نباشد CEO می‌شود. اصلاحش تغییر قواعد نقش است و بدون تأیید شما انجامش ندادم |
| `POST /api/ceo/document` پیش‌فرض flat | تغییر پیش‌فرض می‌تواند رفتار موجود را بشکند؛ باید با شما تصمیم بگیرم |

## وضعیت CI این اصلاح

روی commit `a4a6e69`:

| workflow | 3.10 | 3.11 | 3.12 |
|---|---|---|---|
| CI (push) | ✅ success | ✅ success | ✅ success |
| CI (pull_request) | ✅ success | ✅ success | ✅ success |
| Windows x64 preview | — | ✅ success | — |

**برای اولین بار CIِ pull_request هم سبز شد** (دور قبل روی 3.12 شکست می‌خورد).

---

# پیوست ۳: سه مورد باقی‌مانده هم درست شد

دور قبل دو نواقص را «درست نکردم» گذاشتم. حالا هر دو، به‌علاوهٔ یک باگ جدی‌تر
که در همین مسیر پیدا شد، برطرف شدند.

## اصلاح ۴ — بن‌بستِ پروژه‌ای که منتظر بنیان‌گذار است

**این باگ بدتر از آن بود که فکر می‌کردم.** یک پروژه که با
`round budget exhausted` تمام شود، در وضعیت `review` می‌ایستاد و **هیچ
endpoint‌ای نمی‌توانست ببنددش**:

```
POST /api/projects/{id}/resume  →  409 "The paused run is no longer active"
```

`/resume` فقط برای پروژهٔ **paused** کار می‌کند، نه `review`. تست زنده ثابت کرد:
بن‌بست واقعی. همان برای `awaiting_approval` هم بود.

**فایل:** `runtime/company_service.py` (متد جدید `record_founder_decision`) +
`api/app.py` (`POST /api/projects/{id}/founder-decision`)

| ورودی | نتیجه |
|---|---|
| `{"approve": true, "note": "..."}` | وضعیت → `completed`، تصمیم در metadata ثبت |
| `{"approve": false}` | وضعیت → `failed`، دلیل حفظ می‌شود |
| پروژهٔ `completed` دوباره | `409 only a project waiting for the founder (…) can be closed this way` |
| بدون توکن | `403 Founder authentication required` |
| note بلندتر از ۵۰۰ | `422` |

**اثبات زنده روی همان پروژهٔ گیرکرده:**
```
قبل:  status: review
بعد:  status: completed
stop_reason: Founder accepted the delivered work. Reviewed the report; accepting…
metadata.founder_decision: {"approve": true, "note": "…", "was": "round budget exhausted (6 rounds)"}
```

## اصلاح ۵ — کاری که انجام شده «failed» گزارش می‌شد

**فایل:** `core/collaboration.py` — `_finish`

اگر هیچ تسکی به `approved` نمی‌رسید، پروژه `FAILED` می‌شد — حتی وقتی گزارش
۲۹۵۰ کاراکتری و فایل تحویل موجود بود. حالا:

| شرط | وضعیت |
|---|---|
| QA محتوا را **رد کرده** | `failed` (تأیید بنیان‌گذار هم آن را پاک نمی‌کند) |
| خلاصهٔ CEO ناقص | `failed` |
| تصمیم‌ها منتظر بنیان‌گذار | `awaiting_approval` |
| تأیید شده | `completed` |
| **تحویل موجود، بدون تأیید** | **`review`** ← جدید |
| هیچ چیزی تحویل نشده | `failed` |

**اثبات زنده:** همان پروژه `failed` → `review` با گزارش ۲۹۵۰ کاراکتری.

> **نکتهٔ مهم:** یک تست موجود (`test_failed_quality_gate_is_not_masked_by_founder_approval`)
> این اصلاح را **رد کرد** و درست هم می‌گفت: اگر QA رد کرده باشد، نباید
> `awaiting_approval` شود. شرط `rejected` را اضافه کردم. تست حالا پاس است و
> ضمانت می‌کند تأیید بنیان‌گذار کیفیت ردشده را لاپوشانی نکند.

## اصلاح ۶ — تصویر فقط با امضای فایل تأیید می‌شد

**این همان «کیفیت هنری» است، و حالا اندازه‌گیری می‌شود.**

**فایل جدید:** `core/visual_quality.py` — تصویر را باز می‌کند و **پیکسل‌ها** را
می‌شمارد، نه ادعا:

| اندازه | چه می‌گوید |
|---|---|
| `dominant_share` | چه کسری از بوم یک رنگ است |
| `distinct_colors` | چند رنگ واقعی دارد |
| `edge_density` | چقدر ساختار داخلی دارد |
| `luminance_range` | چقدر سایه‌روشن دارد |
| `width/height` | آیا اندازهٔ خواسته‌شده است |

**اتصال:** در `media_studio.py` بعد از تأیید امضا، روی فایل نهایی اجرا می‌شود و
نتیجه در `job.visual_check` ذخیره می‌شود.

**اثبات زنده** (`mediajob_c8847c7b24`):
```
visual_check: measured=True usable=False looks_correct=False
  512x512 | 155 colours | dominant 0.9579
  - 96% of the canvas is a single colour, which is a fill rather than a picture
  - only 155 distinct colours were found
  - the image is 512x512 but the job asked for 1024x1024
```

و روی بنر واقعی تست:
```
Rejected: 96% of the canvas is a single colour…; only 177 distinct colours…
          the image is 512x512 but the job asked for 1080x1080
```

**و روی یک تصویر معتبر** (ساختم و تست کردم):
```
synthetic picture -> 1080x1080, 134468 colours, edge density 0.03376: contains a picture
  usable: True | looks_correct: True
```

پس ماژول **هم رد می‌کند و هم قبول** — یک فیلتر کور نیست.

**صداقت دربارهٔ حدش:** این ماژول در خروجی خودش می‌نویسد:
> «These are structural measurements. Taste, composition, brand fit and
> legibility of lettering are not assessed here and need a vision model.»

یعنی «زیبا بودن» را اثبات نمی‌کند؛ فقط **جعلی بودن** را می‌گیرد. برای قضاوت
هنری واقعی همچنان یک VLM لازم است — که در این محیط نیست.

## اصلاح ۷ — در واحد تک‌نفره، CEO جای متخصص می‌نوشت

**فایل:** `runtime/departmental.py` — `_stages`

قبلاً: متخصص `manager` می‌شد و چون عضو دیگری نبود `producer = ceo`. یعنی
**نوشتن به CEO می‌افتاد و متخصص بیکار می‌ماند**.

حالا: **صندلی مدیر به CEO منتقل می‌شود و متخصص خودش تولید می‌کند**، با
`manager_assignment = ceo_chair_specialist_producer`.

**اثبات زنده** (`proj_ccc411568d`):

| واحد | قبل | بعد |
|---|---|---|
| Strategy | mgr=Nadia, **prod=CEO** | mgr=CEO, **prod=Nadia** |
| Product | mgr=Sara, **prod=CEO** | mgr=CEO, **prod=Sara** |
| Delivery | mgr=Farid, **prod=CEO** | mgr=CEO, **prod=Farid** |

هیچ‌کس خودش را تأیید نمی‌کند (prod ≠ mgr در هر ۹ واحد)، و QA مستقل باقی است.

## تست‌ها

`tests/test_agency_followups.py` — **۱۴ تست جدید**:
تعطیلی توسط بنیان‌گذار (قبول/رد/تکراری/فعال/بدون‌توکن/note بلند)،
«انتظار ≠ شکست»، بازرسی تصویر (تخت/معتبر/ابعاد غلط/فایل خراب/حدود ادعا)،
و قاعدهٔ واحد تک‌نفره.

```
pytest tests/  →  749 passed
```

## چه چیزی **هنوز** اثبات نشده

این را باید صریح بگویم، چون «همه چیز درست است» ادعای بزرگی است:

| مورد | وضعیت واقعی |
|---|---|
| کیفیت **هنری** (زیبایی، ترکیب‌بندی، برند) | ❌ اثبات نشده — نیازمند VLM؛ ماژول خودش این را می‌گوید |
| کیفیت **متن** کمپین | ❌ اثبات نشده — مدل بدل بود |
| رندر واقعی Blender | ❌ اجرا نشد — باینری نیست |
| ComfyUI واقعی | ❌ نبود — `fake_comfyui.py` بود |
| **مسیر، اعتبارسنجی، بروکراسی، بن‌بست‌ها** | ✅ **همه اثبات و اصلاح شد** |

---

# پیوست ۴: فلیک CI پیدا و رفع شد

push run روی commit `52620c3` روی **3.12 شکست خورد** در حالی که 3.11 پاس بود و
run قبلی (`a4a6e69`) روی هر سه سبز بود.

## چطور پیدا شد

لاگ دانلود نمی‌شد (`results-receiver` خطای EOF می‌داد)، ولی
`check-runs/{id}/annotations` جواب داد:

```
Pytest failure
tests.test_network_diagnostics::test_http_connect_proxy_timeout_and_rejection_are_reported_as_proxy
tests/test_network_diagnostics.py line 172
```

خط ۱۷۲:
```python
assert (d["tcp"], d["proxy"], d["tls"], d["http"]) == ("ok", expected, "not_reached", "not_reached")
```

## بازتولید دقیق

با یک stub که اتصال TCP را **۰.۴۵ ثانیه** کند می‌کند (بیشتر از deadline
۰.۲۵ ثانیه‌ای تست):

```
observed: ('ok', 'timeout', 'not_reached', 'not_reached')  | code: timeout
test would FAIL (expected ('ok', 'error', 'not_reached', 'not_reached'))
```

یعنی روی runner بارگذاری‌شده، پاسخ `407` پروکسی قبل از تمام‌شدن deadline
نمی‌رسد و `proxy` مقدار `"timeout"` می‌گیرد، نه `"error"`.

## آیا کد باگ داشت؟

**نه.** در `network_diagnostics.py`:

```python
self.proxy = "ok" if self.proxy_http_status and 200 <= self.proxy_http_status < 300 else "error"
```

`proxy="error"` فقط وقتی ست می‌شود که پاسخ HTTP پروکسی **واقعاً خوانده شود**.
اگر نخواند، `"timeout"` صادقانه‌تر است. کد درست بود؛ تست یک **نتیجهٔ زمان‌بندی**
را pin کرده بود.

## اصلاح

تست حالا هر دو سرنوشت را می‌پذیرد ولی سخت‌گیری‌اش را از دست نمی‌دهد:

| ادعا | هنوز بررسی می‌شود؟ |
|---|---|
| `peer == "proxy"` (هرگز destination) | ✅ |
| `tls`/`http` = `not_reached` | ✅ |
| `proxy` فقط `error` یا `timeout` (نه چیز دیگر) | ✅ |
| اگر ۴۰۷ رسید → `proxy_error` + `proxy_http_status == 407` | ✅ |
| اگر نرسید → `timeout` + `proxy_http_status is None` | ✅ |

**اثبات در هر دو حالت:**

```
سریع (هاست بی‌بار):      10/10 pass
کند (تأخیر ۰.۴۵s):       Stall ✓ / RejectConnect ✓
pytest tests/            749 passed
```

## درس

این تست از قبل هم شکننده بود؛ فقط روی runner خوش‌شانس پاس می‌شد. حالا هر دو
مسیر پوشش داده می‌شود.

## وضعیت CI نهایی (commit `aea213c`)

| workflow | 3.10 | 3.11 | 3.12 |
|---|---|---|---|
| CI (push) | ✅ | ✅ | ✅ |
| CI (pull_request) | ✅ | ✅ | ✅ |
| Windows x64 preview | — | ✅ | — |
| build-and-test | ✅ | | |

`pytest tests/` → **749 passed**

---

# پیوست ۵ — مدل واقعی‌نما: چه چیزی واقعاً شکست (۲۰۲۶-۱۱-۲۷)

پرسش کاربر: «الان من یه مدل به‌ش وصل کنم کامل کار می‌کنه دیگه؟»

برای پاسخ، به‌جای حدس، یک **مدل بدل خصمانه** ساختم که عمداً بدرفتاری مدل‌های
میزبانی‌شده را تقلید می‌کند و یک پروژهٔ کامل ۹ واحدی را با آن اجرا کردم.

## مدل بدل چه می‌کند (`/tmp/hostile_llm.py`، پورت 8799)

| بدرفتاری | چرا واقعی است |
|---|---|
| JSON را در ` ```json ` می‌پیچد | مدل‌های چت عادت دارند |
| prose قبل از JSON («Sure, here is my review») | بسیار رایج |
| کامای آخر در JSON | خطای رایج مدل‌ها |
| آرتیفکت ~۱۰,۸۰۰ کاراکتر (سقف ۶,۰۰۰) | مدل واقعی «کامل» می‌نویسد |
| تأخیر ۱.۵s در هر فراخوانی | مدل میزبانی‌شده کند است |
| پروسی خالص بدون fence | مدل چت پاسخ «بنویس» را prose می‌دهد |

## نتیجهٔ اجراها (همه روی کد واقعی، نه unit test)

| # | اجرا | نتیجه | زمان |
|---|---|---|---|
| ۱ | قبل از هر اصلاح | ❌ failed در آزمون آمادگی CEO | ۵s |
| ۲ | retry با `split_questions` | ✅ passed (۶ فراخوانی مدل) | ۹s |
| ۳ | پروژهٔ کامل | ✅ completed، ۹/۹ واحد approved | ۱۷۰s |
| ۴ | **پس از اصلاح** `extract_body` | ✅ completed، **۰/۲۱ آرتیفکت آلوده** | ۱۵۰s |

## باگ ۱ — بن‌بست آزمون آمادگی (واقعی، رفع شد)

اگر اولین فراخوانی مدل در آزمون آمادگی خروجی بی‌شکل بدهد، assessment با
`status=error` ذخیره می‌شود. از آن لحظه هر پروژه‌ای که به آن ایجنت نیاز دارد
**بی‌درنگ و برای همیشه** شکست می‌خورد:

```
error: Agent ceo readiness is error: Readiness answers were incomplete or invalid
```

این یک گاردریل عمدی است (فراخوانی دوباره = هزینهٔ دوباره، بدون اجازهٔ صریح)،
پس رفتار را عوض نکردم. ولی **پیام** نمی‌گفت چه باید کرد. حالا می‌گوید:

```
... ; inspect and explicitly retry with POST /api/agents/ceo/readiness/retry
(optionally {"split_questions": true} for smaller model calls)
```

**اثبات:** همان ایجنت با `POST /readiness/retry {"split_questions": true}`
→ `passed` با ۶ فراخوانی و ۳ پاسخ ۳۱۴ کاراکتری.

## باگ ۲ — prose مدل به‌عنوان «محتوا» ذخیره می‌شد (واقعی، رفع شد)

این مهم‌ترین یافتهٔ این دور است. بدنهٔ آرتیفکت **متن خام مدل** بود. یک
بنیانگذار در داشبورد این را می‌دید:

```
Here is the Strategy unit deliverable.

```markdown
# Strategy
...
```

Let me know if you want changes.
```

یعنی: `Here is…`، خودِ fence، و `Let me know…` همه بخشی از «خروجی واحد» شده
بودند — و QA هم همین دور‌ور را به‌عنوان کار بازبینی می‌کرد. **۱۴ از ۱۴**
آرتیفکت آلوده بودند.

### رفع: `extract_body()` در `ai_company/core/llm.py`

سه مسیر آرتیفکت را پوشش می‌دهد:

| مسیر | فایل |
|---|---|
| departmental (۹ واحد) | `runtime/departmental.py:293` |
| flat (تک‌مالک) | `core/collaboration.py:1649` |
| remote workspace | `runtime/workspace_agents.py:677` |

قواعد عمداً محافظه‌کارانه‌اند:

* هر الگو باید **تمام یک خط** را بگیرد.
* یک خط بلندتر از ۲۰۰ کاراکتر **محتوا** است، نه چت — حتی اگر با «Here is» شروع شود.
* fence فقط وقتی باز می‌شود که **بسته** باشد؛ خروجی بریده‌شده دست‌نخورده می‌ماند.
* fence وسط متن باز نمی‌شود (مثلاً بلوک کد در دل مستند).
* اگر پاسخ مدل **فقط** چت باشد، همان برگردانده می‌شود — آرتیفکت خالی، شکست را پنهان می‌کند.

### اثبات زنده (پس از رفع)

```
run بعد از اصلاح:  14 artifact → 0 آلوده   (قبلاً 14/14)
run prose خالص:    21 artifact → 0 آلوده
```

نمونهٔ آنچه بنیانگذار حالا می‌بیند (Strategy · v1، ۹۶۶ کاراکتر):

```
WHO=Nadia|Business Strategist|Strategy UNIT=Strategy

# Strategy

## Strategy analysis
Segment: Iranian readers aged 25-45 who buy literary fiction as gifts...
```

### گیت QA همچنان کار می‌کند

حذف دور‌ور، سقف را دور نمی‌زند. آزمون:

```
raw=10770 → clean=10681 → limit=6000 → coverage_error=True
"Only the first 6000 of 10681 deliverable characters were supplied to QA"
```

و در اجرای زنده، واحدهایی که v1 آن‌ها ۱۰,۸۰۰+ کاراکتر بود (`Research`,
`Design`, `Legal`) دو بار `request_changes` گرفتند تا v3 کوتاه ساختند.

## آزمون‌ها

`tests/test_deliverable_body.py` — ۸ تست، شامل مواردی که **نباید** باز شوند:

| تست | انتظار |
|---|---|
| fence + چت | حذف هر دو |
| markdown ساده | دست‌نخورده |
| fence بریده | دست‌نخورده (بدنه حفظ شود) |
| fence وسط متن | دست‌نخورده |
| چت بدون fence | حذف مقدمه |
| پاراگراف بلند با شروع محاوره‌ای | حفظ شود |
| پاسخِ فقط-چت | برگردانده شود، نه `""` |
| ورودی خالی | `""` |

```
pytest tests/  →  757 passed  (749 + 8 جدید)
```

## پاسخ صادقانه به پرسش کاربر

**بله، اکنون یک مدل واقعی را وصل کنید و پروژهٔ کامل اجرا می‌شود** — با این
شرایط که در اجرای زنده اثبات شد:

* JSON در fence / با prose / با کامای آخر → پارس می‌شود ✅
* خروجی >۶۰۰۰ کاراکتر → گیت QA می‌گیرد و مدل کوتاه می‌کند ✅
* تأخیر ۱.۵s × ~۱۰۰ فراخوانی → در بودجهٔ ۱۸۰۰s جا می‌شود ✅
* ۹ واحد، ۴–۲۱ آرتیفکت، همه approved، پروژه completed ✅
* متن آرتیفکت تمیز است، بدون دور‌ور چت ✅

**آنچه هنوز اثبات نشده (و ادعا نمی‌کنم):**

* کیفیت **محتوایی** خروجی سنجیده نشد. داوری‌ها داوری مدل‌اند، نه گواهی تخصص.
  عدد ۲۸۲هزار توکن مصرف شد ولی هیچ‌کس «خوب بودن» کمپین را نسنجید.
* اگر مدل مدلِ شما **مدیا** بخواهد (تصویر/ویدیو)، در این تست media خاموش بود.
  مسیر مدیا جداگانه تست شده (`visual_check`) ولی نه با این مدل بدل.
* اگر اولین آزمون آمادگی شکست بخورد، **باید** دستی retry کنید
  (`POST /api/agents/{id}/readiness/retry`). این عمدی است، نه باگ.

## باگ ۳ — حالت flat: گیت کیفیت همیشه reject می‌کرد (بررسی شد، محصول درست بود)

در اجرای flat با مدل بدل، پروژه با «round budget exhausted (6 rounds)» شکست خورد
و **۵ نسخهٔ پیاپی** رد شدند. علت در evaluation ثبت شده بود:

```json
{"validation_error": "invalid_score",
 "gate_reasons": ["The QA model did not return an approve verdict.",
   "criterion_1 (...): the QA score is missing or not a number from 0 to 10."]}
```

**این باگ محصول نبود.** گیت فیلد `criteria_scores` می‌خواهد (با `id`, `score`,
`evidence` که باید **نقل قول واقعی** از آرتیفکت باشد)؛ بدل من `scores` می‌فرستاد.
گیت **fail-closed** عمل کرد — دقیقاً همان چیزی که باید.

پس از اصلاح بدل (خواندن `[[GOALS_JSON]]` و نقل‌قول خط واقعی آرتیفکت):

```
flat-real-2 → completed | verdict=approve | overall=9.0 | gate_reasons=[]
              1 artifact، 0 نشتی
```

**درس:** گیت کیفیت در برابر مدل بدرفتار مقاوم است و اجازه نمی‌دهد امتیاز غایب
به‌عنوان «قبول» تفسیر شود. این همان تضمینی است که یک بنیانگذار می‌خواهد.

## ماتریس پوشش نهایی (اجرای زنده روی کد واقعی)

| حالت | پروژه | آرتیفکت | آلودگی چت | گیت QA |
|---|---|---|---|---|
| departmental، پس از رفع | completed ۹/۹ | ۱۴ | ۰ | ۵ بار request_changes → approve |
| departmental، prose خالص | completed ۹/۹ | ۲۱ | ۰ | ۳ بار دو-مرحله‌ای |
| flat، بدل ناسازگار | failed (صحیح) | ۵ | ۰ | fail-closed |
| flat، بدل سازگار | completed | ۱ | ۰ | approve 9.0 |

## CI (commit `aa7ae86`)

| workflow | نتیجه |
|---|---|
| test 3.10 / 3.11 / 3.12 (push) | ✅ |
| test 3.10 / 3.11 / 3.12 (PR) | ✅ |
| build-and-test | ✅ |
| publish-preview | skipped (انتظار) |

`pytest tests/` → **757 passed**

## محدودیت صادقانهٔ این تست

مدل استفاده‌شده **بدل** است، نه یک سرویس میزبانی‌شده. در این محیط نه کلید API
وجود دارد و نه Ollama زندهٔ محلی، پس نتوانستم با GPT/Claude/Gemini واقعی اجرا کنم.
بدل عمداً همان بدرفتاری‌های شناخته‌شده را تولید می‌کند (fence، prose، کامای آخر،
طول، تأخیر، پاسخ غیر-JSON) و مسیرهای کد **همان مسیرهای واقعی** هستند
(`build_llm` → `OpenAICompatibleLLM` → HTTP → `parse_json`/`extract_body`).
اما تفاوت‌های کیفی یک مدل واقعی (نثر، استدلال، رعایت دقیق اسکیما) را نمی‌سنجد.

---

# پیوست ۶ — حذف سقف طول: هیچ متنی بازبینی‌نشده نمی‌ماند

خواستهٔ صریح: «من نمی‌خوام هیچ محدودیتی وجود داشته باشه.»

## چه چیزی غلط بود

قبلاً گیت کیفیت این‌طور کار می‌کرد:

```python
reviewed = artifact.content[:6000]
if len(artifact.content) > 6000:
    coverage_error = "Artifact exceeds the 6000-character review window"
```

یعنی از یک سند ۴۶,۰۰۰ کاراکتری، **۶,۰۰۰ کاراکتر (۱۳٪) خوانده می‌شد** و باقی
دور ریخته می‌شد — و خودِ طول، دلیل رد بود. بدتر: به تولیدکننده هم گفته می‌شد
«حداکثر ۶۰۰۰ کاراکتر بنویس» تا کار قابل بازبینی بماند. این یعنی **کارِ درست،
به‌خاطر محدودیتِ ابزار، کوتاه می‌شد**.

## چه چیزی حالا

```
Artifact (274,847 chars across 9 units)
   ↓ review_chunks()
[segment 1][segment 2] ... [segment N]   ← lossless, cut on paragraph boundaries
   ↓
QA reads EVERY segment; worst segment decides the goal score
```

* **بدون افت:** `"".join(chunks) == artifact` روی هر اندازه‌ای تست شده.
* **مرز پاراگراف:** برش ترجیحاً روی `\n\n`، بعد `\n`، و در نهایت برش سخت —
  چون گم‌شدن متن بدتر از نصف‌شدن یک کلمه است.
* **ادغام دنباله:** بخش آخر اگر <۸۰۰ کاراکتر باشد با قبلی ادغام می‌شود.
  این باگ را در حین کار پیدا کردم: یک بخش ۱-کاراکتری هیچ نقل‌قول ≥۱۲
  کاراکتری ندارد و گیت **همیشه** آن را رد می‌کرد.
* **بدترین امتیاز، نه میانگین:** یک بخش ضعیف با بخش‌های قوی پوشانده نمی‌شود.
* **خطا ≠ اطلاع:** `coverage_error` قبلاً هم برای «سند بلند است» و هم برای
  «بازبینی ناقص ماند» استفاده می‌شد و سند سالم را رد می‌کرد. حالا جدا شده‌اند.

## اثبات زنده (پروژهٔ کامل ۹ واحدی)

مدل بدل عمداً **۴۶,۰۰۰ کاراکتر** برای هر واحد می‌نویسد:

| واحد | وضعیت | تلاش | پوشش بازبینی |
|---|---|---|---|
| Strategy | approved | 1 | 8 seg · 46,308/46,308 = **100%** |
| Research | approved | 1 | 2 seg · 10,834/10,834 = **100%** |
| Delivery | approved | 1 | 2 seg · 10,834/10,834 = **100%** |
| Design | approved | 1 | 2 seg · 10,830/10,830 = **100%** |
| Engineering | approved | 1 | 8 seg · 46,309/46,309 = **100%** |
| Finance | approved | 1 | 8 seg · 46,305/46,305 = **100%** |
| Legal | approved | 1 | 8 seg · 46,298/46,298 = **100%** |
| Product | approved | 1 | 2 seg · 10,832/10,832 = **100%** |
| Content | approved | 1 | 8 seg · 46,297/46,297 = **100%** |

```
TOTAL REVIEWED: 274,847 / 274,847 = 100.0%
status: completed   tokens: 1,288,786
```

قبل از این تغییر، همین اجرا چندین بار `request_changes` می‌گرفت تا مدل نسخهٔ
کوتاه بسازد. حالا **هر ۹ واحد با یک تلاش** قبول شدند، بدون کوتاه‌کردن کار.

## تغییرات در هر سه مسیر

| مسیر | فایل | تغییر |
|---|---|---|
| departmental | `runtime/departmental.py` | حلقهٔ بخش‌ها + `coverage` در review |
| flat | `core/collaboration.py` | حلقهٔ بخش‌ها + بدترین امتیاز |
| workspace | `runtime/workspace_agents.py` | پنجره = ظرفیت واقعی کانال (۸,۰۰۰) نه ۶,۰۰۰ |
| خلاصهٔ CEO | `core/collaboration.py` | map-reduce روی همهٔ بخش‌ها |

## محدودیت باقی‌مانده (صادقانه)

`MAX_REVIEW_ARTIFACT_CHARS` حذف نشد؛ **معنایش عوض شد**: از «سقف سند» به
«اندازهٔ هر بخش». دلیلش فنی است — هر فراخوانی مدل یک پنجرهٔ context دارد و
فرستادن ۴۶,۰۰۰ کاراکتر در یک درخواست، روی مدل‌های کوچک شکست می‌خورد.

برای «هیچ سقفی حتی در یک فراخوانی»، محصول از قبل `context_window` را
پشتیبانی می‌کند (`/api/config`، تا ۲,۰۰۰,۰۰۰). اتصال آن به اندازهٔ بخش‌ها
کار بعدی است و در این دور انجام نشد.

```
pytest tests/ → 758 passed
```

## اندازهٔ بخش از تنظیمات مدل می‌آید (پس از پیوست ۶)

سقف ۶,۰۰۰ دیگر یک عدد ثابت نیست. اگر بنیانگذار `context_window` مدل را تنظیم
کند، اندازهٔ بخش بازبینی از همان پیروی می‌کند:

```python
review_window_for(context_window)
   None / <2048  →  6,000      (fallback محافظه‌کارانه)
   8,192         →  8,192
   32,768        →  32,768
   131,072       →  131,072
   2,000,000     →  200,000    (سقف ایمنی هر فراخوانی)
```

اندازهٔ بخش فقط **تعداد فراخوانی** را تعیین می‌کند، نه پوشش. کل سند همیشه
کامل خوانده می‌شود.

### اثبات زنده (پروژهٔ کامل، `context_window=131072` روی qa_reviewer)

| واحد | بخش | پوشش |
|---|---|---|
| Strategy | 1 | 10,834 / 10,834 |
| Research | 1 | 46,297 / 46,297 |
| Delivery | 1 | 10,834 / 10,834 |
| Design | 1 | 46,294 / 46,294 |
| Engineering | 1 | 46,309 / 46,309 |
| Finance | 1 | 46,305 / 46,305 |
| Legal | 1 | 46,298 / 46,298 |
| Product | 1 | 46,299 / 46,299 |
| Content | 1 | 46,297 / 46,297 |

```
TOTAL: 345,767 / 345,767 = 100.0%   in 9 QA calls
baseline at 6,000/call would need:  48 calls
```

`status: completed` — هر ۹ واحد در یک فراخوانی بازبینی شدند.

```
pytest tests/ → 760 passed
```
