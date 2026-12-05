# گزارش تست جامع سیستم — ۲۷ نوامبر ۲۰۲۶

این سند نتیجهٔ یک تست end-to-end واقعی است، نه توضیح معماری. برای هر ادعا، دستوری یا فیلدی که آن را اثبات می‌کند ذکر شده است.

## چه چیزی تست شد

سرور روی پورت ۸۱۰۰ با یک مدل **غیرشبیه‌ساز** (OpenAI-compatible، محلی روی پورت ۸۵۰۰) بالا آمد. تأیید هویت مدل، اولین کاری بود که انجام شد، چون سرور mock هم ظاهراً «کار می‌کند»:

```
GET /api/config  →  provider=openai-compatible, model=stand-in-orchestrator, simulated=False
GET /api/dashboard → usage: 251 calls, simulated_calls: 0
```

`simulated_calls: 0` یعنی هیچ‌کدام از ۲۵۱ فراخوانی، پاسخ ساختگی موتور mock نبود.

## نتیجه: چه چیزی درست کار کرد

| بخش | نتیجه | شاهد |
|---|---|---|
| آمادگی CEO | **passed، امتیاز ۹.۰ از ۷** | `/api/agents/ceo/readiness` → `simulated: False` |
| برنامه‌ریزی CEO | تیم ۷ نفره ساخت | `team: [ceo, business_strategist, researcher, financial_analyst, product_manager, copywriter, qa_reviewer]` |
| واحدهای دپارتمانی | **۵ واحد از Strategy تا Content، همه approved** | `proj_22abbd1fa4` → `status: completed` |
| تحویل واحد به واحد | متن تأییدشدهٔ واحد قبل، کلمه‌به‌کلمه می‌رسد | لاگ `handoff_present=True`؛ واحد اول `first_unit=True` |
| گیت کیفیت | تأیید بدون نقل‌قول دقیق **رد می‌شود** | ۶ دور، پیام `Approval did not include an exact quote` |
| نقش هر ایجنت | هر ایجنت هویت و دپارتمان جدا دارد | Kian/Researcher/Insight، Sharareh/Financial Analyst/Finance، Parisa/QA/Quality |
| مشاوره | `POST /api/consult` → ۲۰۰ | پاسخ در `message.text` |
| حافظهٔ مشترک | نوشتن، جست‌وجو، نامزد تأیید | `/api/memory/points` سپس `/search` → ۱ نتیجه با `score: 0.83` |
| دانش | آپلود + مطالعهٔ سند | `doc_bb5c1d71a181206c75d4` (shared) → `study_ad8997ed37` → `ready` |
| founder entry | پروژهٔ تازه از ایده، تا پایان | `proj_67e72ca487` → `completed` |
| مکث/ادامه | مستقل و برگشت‌پذیر | pause → `paused`، resume → `planning` |
| لغو | دائمی | `cancel` → ۲۰۰، سپس `resume` → **۴۰۹** |
| UI | گردش کار مستند به‌عنوان پیش‌فرض | `tests/ui_workflow_mode.cjs` → **PASS** |

آخرین خط گزارش نهایی خود سیستم: «Model approvals do not prove factual accuracy or goal attainment.» این جمله دقیق است و من هم ادعای بیشتری نمی‌کنم.

## باگی که تست پیدا کرد و رفع شد

**آپلود دانش هر دامنه‌ای را می‌پذیرفت، حتی دامنه‌ای که هیچ ایجنتی اجازهٔ خواندنش را نداشت.**

```
POST /api/knowledge/upload  scope=company        → 200 پذیرفته شد
POST /api/knowledge/upload  scope=nonsense-xyz   → 200 پذیرفته شد
```

سند ذخیره و نمایه می‌شد، رابط کاربری «ذخیره شد» نشان می‌داد، و بعد:

```
POST /api/document-studies  {doc_id, agent_id: researcher}
→ 400 "This agent cannot access the document in the selected scope"
```

هیچ ایجنتی هرگز نمی‌توانست آن سند را بخواند، چون `knowledge_scopes` هیچ ایجنتی آن مقدار را ندارد. سند بی‌صدا زندانی می‌شد و بنیان‌گذار فکر می‌کرد فایلش در سیستم است.

**رفع** (`bf9b640`): متد `validate_scope` در `ai_company/core/knowledge.py` قبل از نمایه‌سازی اجرا می‌شود و فقط این‌ها را می‌پذیرد: `shared`، یک `agent:<id>` موجود، یک `project:<id>` موجود، یا هر دامنه‌ای که یک ایجنت فعال واقعاً دارد. بقیه با پیام روشن رد می‌شوند:

```
scope=nonsense-xyz   → 400 No agent can read scope 'nonsense-xyz'. Use shared, an existing project or agent namespace, or one of ...
scope=shared         → 200 ok → shared
scope=agent:researcher → 200 ok → agent:researcher
scope=research       → 200 ok → research
```

۴ تست جدید در `tests/test_knowledge_scope_validation.py` این رفتار را قفل می‌کند.

## تست‌ها

```
pytest -q                        → 712 passed (708 قبلی + ۴ تست جدید)
node tests/ui_workflow_mode.cjs  → PASS روی همان سرور واقعی
CI (3.10, 3.11, 3.12)            → سبز پس از رفع تست ناپایدار
Windows x64 preview              → سبز
```

## چیزهایی که این تست **اثبات نمی‌کند** — مهم است بخوانید

۱. **کیفیت پاسخ مدل تست نشد.** مدلی که استفاده کردم یک stand-in است که برای هر درخواست JSON معتبر برمی‌گرداند. وقتی از چهار ایجنت مختلف یک سؤال یکسان پرسیدم، هر چهار پاسخ **عیناً یکسان** بود: «Bounded reply from the stand-in.» این ضعف شبیه‌ساز من است، نه سیستم. اثبات کردم که هر ایجنت *پرامپت* نقشی متفاوتی می‌گیرد، اما اینکه مدل واقعی با آن پرامپت پاسخ *بهتری* بدهد، اینجا تست نشد.

۲. **متن سند در هر ۵ واحد تکرار شد**، چون شبیه‌ساز من متن واحد قبل را نمی‌خواند. مکانیزم تحویل (handoff) با لاگ اثبات شد، اما اینکه مدل واقعی محتوای واحد قبل را *بفهمد و بهبود دهد*، تست نشد.

۳. **یک تست ناپایدار پیدا و رفع شد** — و مهم‌تر: آن تست **اصلاً چیزی را که ادعا می‌کرد نمی‌سنجید**.

   `test_workspace_capacity_wait_uses_the_same_run_deadline` روی ۳.۱۲ گاهی شکست می‌خورد و روی همان SHA در اجرای مجدد سبز می‌شد. با گرفتن annotation از GitHub نامش مشخص شد (`tests/test_workspace_agents.py:67`).

   مشکل دو لایه بود:
   - **لایهٔ ناپایداری**: انتظار ظرفیت ۰.۷ ثانیه و نوبت ۰.۶ ثانیه بود در برابر بودجهٔ ۱ ثانیه، و assertion انتهایی `usage["seconds"] < 2.5` روی **زمان واقعی دیوار** بود. روی runner دوهسته‌ای پرترافیک، زمان‌بندی می‌تواند از ۲.۵ بگذرد.
   - **لایهٔ جدی‌تر**: تست **هیچ‌وقت خاصیت خودش را نمی‌سنجید**. `0.7s < 1s` همیشه تمام می‌شود، پس چه انتظار ظرفیت با مهلت مشترک باشد چه بدون آن، نتیجه یکی بود: همان خطا، همان زمان، همان پاس.

   اثباتش با **جهش (mutation)**: `budget.wait_for()` را از فراخوانی انتظار ظرفیت حذف کردم — تست همچنان **سبز** ماند. یعنی یک باگ واقعی می‌توانست بی‌صدا وارد شود.

   **رفع** (`fe89844`): انتظار ظرفیت به ۳ ثانیه (بیشتر از بودجه) تغییر کرد تا بی‌مهلت‌بودن قابل مشاهده باشد، و assertion به «انتظار باید کوتاه شود» تغییر کرد نه «کل زمان زیر ۲.۵». هر دو پیام مجاز شمرده می‌شوند، چون وقتی انتظار از بودجه طولانی‌تر است پیام درست `Resource limits blocked...` است.

   اعتبارسنجی نهایی: با جهش، تست حالا با `assert 3.009 < 2.5` **شکست می‌خورد**؛ با کد سالم، ۵ اجرای پیاپی و ۳ اجرا زیر بار ۴ پردازش مشغول، همه پاس.

۴. **مدل واقعی کیفیت تجاری ندارد.** کافی‌ست یک مدل محلی یا مدل ابری خودتان را وصل کنید و همین مسیر را اجرا کنید تا این دو مورد (۱ و ۲) هم سنجیده شود. سیستم آماده است؛ آنچه کم است، مدل است.

## فایل‌های مرتبط

- کد رفع: `ai_company/core/knowledge.py` (`validate_scope`)، `ai_company/api/app.py` (دو نقطهٔ ورود)
- تست: `tests/test_knowledge_scope_validation.py`
- کامیت‌ها: `bf9b640` (رفع دامنهٔ دانش)، `fe89844` (رفع تست ناپایدار)، `078a3a4` و `e3515a1` (گزارش‌ها)
- اسکریپت تست: `/tmp/full2.py` (پروژهٔ کامل)، `/tmp/full3.py` (همهٔ زیرسیستم‌ها)، `/tmp/smart_llm.py` (مدل stand-in با `/stats`)
