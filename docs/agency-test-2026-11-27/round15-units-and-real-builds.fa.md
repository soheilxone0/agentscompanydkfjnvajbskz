# دور ۱۵ — واحد یعنی چند ایجنت، و درخواست نرم‌افزاری یعنی نرم‌افزار

تاریخ: ۲۰۲۶-۱۱-۲۷ · شاخه: `arena/232097dc-agentscompanydkfjnvajbskz`

دو ایراد شما در این دور بسته شد:

1. **«باید هر درخواستی که دارم دقیق و کامل انجام بشه»** — درخواست GTA دیگر سند تولید نمی‌کند؛ فایل واقعی روی دیسک نوشته می‌شود و اجرا/بررسی می‌شود.
2. **«واحد هست که هر واحد متشکل از چند ایجنت هست»** — هر واحد حالا سه صندلی جدا دارد: رئیس، نویسنده، بازبین؛ و بازبین واحد با کنترل کیفیت یکی نیست.

---

## ۱. واحد = چند ایجنت

### مشکل واقعی که پیدا شد

شرکت ۱۳ ایجنت در ۱۱ دپارتمان دارد. گروه‌بندی بر اساس دپارتمان یعنی:

| دپارتمان | تعداد عضو |
|---|---|
| Strategy | ۱ |
| Insight | ۱ |
| Finance | ۱ |
| Legal | ۱ |
| Delivery | ۱ |
| Design | ۱ |
| Product | ۱ |
| Quality | ۱ |
| Engineering | ۲ |
| Marketing | ۲ |

یعنی **۹ واحد از ۱۱ واحد تک‌نفره‌اند**. یک نفر هم رئیس بود، هم نویسنده. تأیید هم از بیرون واحد می‌آمد (QA و هیئت مدیران) که هدف واحد را ندیده بود.

بازبین اولیه‌ای که نوشتم (`qa_reviewer` به‌عنوان بازبین واحد) باگ را بدتر کرد: در اجرای واقعی، همان ایجنت هم `unit review` زد و هم `quality control` — **یک امضا دو بار**. این در لاگ واقعی دیده شد، نه در نظریه.

### راه‌حل: `ai_company/org/units.py`

تابع `staff_squad` سه صندلی را با سه ایجنت متفاوت پر می‌کند و **منبع** هر صندلی را ثبت می‌کند:

- **رئیس (manager)**: مدیر اعلام‌شده در واحد، که نویسنده نباشد. اگر نبود، مدیرعامل chair می‌شود (خط گزارش واقعی، نه همتای ساختگی).
- **نویسنده (producer)**: تحویل‌دهنده.
- **بازبین (reviewer)**: اول از داخل واحد، بعد مدیر واحد همسایه، بعد متخصص واحد دیگر، و **در آخر** نیمکت کیفیت.

اگر واحد نتواند سه ایجنت بدهد، `StaffingShortfall` نام صندلی خالی را می‌گوید؛ واحد بی‌صدا از یک نفر با سه کلاه ساخته نمی‌شود.

### نتیجه در اجرای واقعی (پروژهٔ `proj_97af7c1402`)

```
Strategy     | product_manager:unit review -> qa_reviewer:quality control -> ceo:department manager -> researcher:peer board fallback
Research     | product_manager:unit review -> qa_reviewer:quality control -> ceo:department manager -> project_manager:peer board fallback
Engineering  | software_architect:unit review -> qa_reviewer:quality control -> ceo:department manager -> financial_analyst:peer board fallback
Content      | marketing_specialist:unit review -> qa_reviewer:quality control -> ceo:department manager -> business_strategist:peer board fallback
```

چهار ایجنت متفاوت برای هر واحد. `squad_line` هم در وضعیت پروژه ذخیره می‌شود تا در رابط کاربری دیده شود:

```
Engineering unit (3 agents) -- chair: ceo, writes: developer, reviews: software_architect
```

**نکتهٔ صادقانه:** این شرکت هنوز ۱۳ ایجنت دارد، پس واحد ۳ نفره از ترکیب «عضو دپارتمان + رئیس + بازبین همتا» ساخته می‌شود، نه از سه متخصص هم‌رشته. افزودن متخصصان بیشتر به فهرست، تصمیم محصولی است؛ مکانیزم حالا هر تعدادی را درست می‌چیند.

## ۲. درخواست نرم‌افزاری = نرم‌افزار واقعی

### `ai_company/core/build_lab.py` (جدید)

| بخش | کار |
|---|---|
| `write_files` | رد path traversal و مسیر مطلق؛ سقف ۲۰۰ فایل / ۲ مگابایت هر فایل / ۲۰ مگابایت کل |
| `detect_runtime` | `node` / `python` / `static` |
| `run_build` | فقط اسکریپت‌های اعلام‌شده در `package.json` یا entry شناخته‌شده؛ سقف ۱۲۰ ثانیه؛ خروج غیرصفر = **نتیجه**، نه استثنا |
| `inspect_static` | شمارش canvas/script/تصویر + عنوان صفحه |
| `probe_game` | **اجرای واقعی بازی در node** با context ضبط‌کننده |
| `generate_project` | مدل فایل می‌نویسد → build اجرا می‌شود → شواهد برمی‌گردد |

### باگ‌هایی که در مسیر پیدا و رفع شد

**۱) هر `.js` به node می‌رفت.** یک بازی مرورگری سالم با `index.html` + `game.js` به `node game.js` فرستاده می‌شد، جایی که `document` وجود ندارد، و build «شکست‌خورده» گزارش می‌شد. حالا صفحه اولویت دارد.

**۲) کلید API کوتاه محتوا را نابود می‌کرد.** کلید تستی `x` باعث شد `index.html` به `inde[REDACTED].html` تبدیل شود و پروژه هرگز ساخته نشود. علت: `text.replace(api_key, ...)`. حالا `redact_secret` فقط رشته‌های ≥ ۱۲ کاراکتر را ریدکت می‌کند.

**۳) بازبین واحد همان QA بود.** بازبینی واحد اول اجرا می‌شود؛ اگر رد کند، QA و هیئت اجرا نمی‌شوند تا نویسنده اصلاح کند.

**۴) `gather` بدون مدل صدا زده می‌شد** در مسیر دپارتمانی؛ build هرگز اجرا نمی‌شد. حالا `llm`، `request`، `budget` پاس داده می‌شوند و نتیجهٔ build رویداد `build.completed` / `build.failed` در اتاق می‌سازد.

### اثبات واقعی، نه ادعا

بازی تولیدشده در node اجرا شد:

```
frames: 6 | draws: 28 | rects: 21
text on screen: Score 0, Score 1, Score 2, Score 3, Score 4, Score 5
verdict: the game loop runs and paints
```

فایل‌های واقعی روی دیسک در `/tmp/realtest22/builds/proj_97af7c1402/`:

- `index.html` — canvas 800×600 + بارگذاری `game.js`
- `game.js` — حلقهٔ بازی، ورودی کلید، ماشین نارنجی، شمارندهٔ امتیاز

**محدودیت اعلام‌شده:** اسکرین‌شات ممکن نیست (مرورگر در این میزبان نصب نیست و دانلود مسدود است). به‌جای تظاهر به دیدن تصویر، اسکریپت با context ضبط‌کننده اجرا می‌شود و می‌گوید چند فریم و چند شکل رسم شد. این ضعیف‌تر از اسکرین‌شات است و همین‌طور گزارش می‌شود.

## ۳. تست

`tests/test_units_and_builds.py` — **۱۶ تست جدید:**

| تست | چه چیزی را قفل می‌کند |
|---|---|
| `test_a_driving_game_is_written_and_probed_not_just_described` | فایل + اجرای واقعی + verdict |
| `test_a_broken_script_is_reported_rather_than_called_a_game` | اسکریپت خراب، بازی نامیده نمی‌شود |
| `test_a_page_is_not_sent_to_node_just_because_it_has_a_script` | باگ ۱ |
| `test_a_short_api_key_does_not_corrupt_model_output` | باگ ۲ |
| `test_a_unit_reviewer_is_never_the_agent_who_then_does_quality_control` | باگ ۳ |
| `test_every_unit_has_three_different_agents` | ممیزی همهٔ ۱۰ واحد |
| `test_the_departmental_pipeline_assigns_a_real_unit_reviewer` | مسیر کامل: lane `unit review` قبل از `quality control` |
| `test_a_software_request_builds_files_instead_of_writing_a_document` | فایل روی دیسک + رویداد `build.completed` |

**کل مجموعه: 835 passed** (قبلاً 819) در ۳۱۷ ثانیه.

## ۴. چه چیزی هنوز کامل نیست

- **اسکرین‌شات/vision روی بازی** در این میزبان ممکن نیست؛ `probe_game` جای آن را می‌گیرد و صریح می‌گوید چه اندازه ضعیف‌تر است.
- **واحد ۳ نفره از ۱۳ ایجنت** ساخته می‌شود؛ برای تیم‌های بزرگ‌تر، فقط فهرست ایجنت‌ها باید بزرگ‌تر شود — مکانیزم آماده است.
- بازی تولیدشده **یک برش کوچک** است (حرکت + امتیاز)، نه GTA کامل؛ پرامپت صریح می‌گوید «کوچک‌ترین چیزی که واقعاً اجرا می‌شود».
