# AI Company OS — راهنمای فارسی

یک «شرکت هوش مصنوعی» کامل که روی **[OpenAgents](https://github.com/openagents-org/openagents)** ساخته شده
است: یک مدیرعامل هوش مصنوعی، دوازده متخصص، گفت‌وگوی واقعی بین خودشان، نقد و اصلاح متقابل،
دروازه کیفیت، و **خودبهبودی تدریجی هر Agent**. همه‌چیز Open Source و قابل Self-host است.

## اجرای سریع (بدون کلید API)

```bash
pip install -r requirements.txt
python -m ai_company.server          # http://localhost:8088
```

مرورگر را باز کنید، روی **+ New request** بزنید و بنویسید: «یک کسب‌وکار آنلاین جدید طراحی کن».
همین. ۱۳ Agent و ۱۲ سند دانش به‌صورت خودکار ساخته می‌شوند.

مدل پیش‌فرض `mock` است: یک موتور آفلاین و قطعی که **کل خط تولید** (برنامه‌ریزی، دورهای گفت‌وگو،
نقد، پاسخ، رأی، دروازه کیفیت، تکامل) را واقعاً اجرا می‌کند تا بدون هزینه و بدون اینترنت قابل
آزمایش باشد. برای مدل واقعی:

```bash
# Ollama (محلی و رایگان)
export COMPANY_LLM_PROVIDER=openai-compatible
export COMPANY_LLM_BASE_URL=http://localhost:11434/v1
export COMPANY_LLM_MODEL=llama3.1:8b
python -m ai_company.server
```

## چه چیزی واقعاً کار می‌کند (تست‌شده)

| خواسته | وضعیت |
|---|---|
| Founder + CEO + ۱۲ متخصص (استراتژیست، پژوهشگر، PM، طراح، معمار، برنامه‌نویس، کپی‌رایتر، مارکتینگ، مالی، QA، PM پروژه، حقوقی) | ✅ ۱۳ Agent با تعریف YAML مستقل |
| گفت‌وگوی واقعی چندعاملی، پاسخ مستقیم به همکار، مخالفت، نقد، اصلاح | ✅ به‌همراه ارجاع `reply_to` و رأی‌گیری با موضع موافق/مخالف |
| درخواست مستقیم Agent از Agent (`agent.handoff`) | ✅ مثال: «@researcher لطفاً فرض هزینه جابه‌جایی را با شواهد بسنج» |
| دانش اختصاصی + RAG + ارجاع به منبع برای هر Agent | ✅ با دامنه (scope)، سطح دسترسی، جست‌وجوی ترکیبی و ورود اسناد PDF/DOCX/MD/CSV |
| مدل محلی و قابل تعویض برای هر Agent | ✅ Ollama / vLLM / OpenAI-compatible / Anthropic |
| خودبهبودی Agent با نسخه‌بندی و بازگشت (rollback) | ✅ درس‌ها، مهارت‌ها، وصله پرامپت، نسخه +۱، ذخیره در `agents/*.yaml` |
| داشبورد، سازمان، Workspace، Agents، Projects، Knowledge، Decisions | ✅ رابط وب کامل + API + جریان زنده SSE |
| کنترل و امنیت (تأیید Founder، توکن، بودجه، ثبت مصرف) | ✅ دروازه Founder، Guard اقدامات حساس، بودجه سخت‌گیرانه |
| Docker Compose + مستندات + تست واقعی | ✅ ۴۲ تست، `docker compose up --build` |
| پایه بودن واقعی OpenAgents | ✅ شبکه واقعی، مود `company_bridge`، رفت‌وبرگشت دوطرفه تست‌شده |

## ساختار گفت‌وگو

```
درخواست Founder
  → CEO: برنامه، تیم، وظایف، موضوع تصمیم‌ها
  → دور ۱: شروع بحث توسط CEO، سپس هر متخصص در پاسخ به یک همکار
  → دور N: نقد (QA/مالی/حقوقی/معمار) → پاسخ مستقیم طرف مقابل → اصلاح
  → دور N: درخواست‌های مستقیم بین Agentها (handoff) و پاسخ آن‌ها
  → رأی‌گیری روی تصمیم‌ها (موضع + دلیل؛ اختلاف پنهان نمی‌شود)
  → تولید خروجی + دروازه کیفیت QA (approve / request_changes)
  → جمع‌بندی CEO + گزارش نهایی + درخواست تأیید Founder
  → تکامل: هر Agent درس‌ها و مهارت‌هایش را به‌روزرسانی می‌کند (نسخه جدید)
```

## تأیید سریع

```bash
python -m pytest tests -q      # 42 passed
python scripts/demo_company.py # همان سناریوی پذیرش، در ترمینال
```

## مستندات کامل

- [architecture.md](architecture.md) — معماری و جریان داده
- [openagents-integration.md](openagents-integration.md) — دقیقاً کجا از OpenAgents استفاده شده
- [agents.md](agents.md) — ساخت/ویرایش Agent، مدل اختصاصی، ابزارها
- [self-improvement.md](self-improvement.md) — خودبهبودی و بازگشت
- [knowledge.md](knowledge.md) — دانش، RAG، ورود اسناد، WeKnora
- [models.md](models.md) — مدل محلی و ابری
- [operations.md](operations.md) — Self-host، Docker، پشتیبان‌گیری، امنیت
- [api.md](api.md) — مرجع API
- [testing.md](testing.md) — نتایج واقعی تست‌ها
- [licenses.md](licenses.md) — مجوز همه وابستگی‌ها
- [roadmap-and-limits.md](roadmap-and-limits.md) — محدودیت‌های صادقانه

## محدودیت‌های صادقانه

- مدل پیش‌فرض آفلاین است و متن آن قالبی است؛ کیفیت نوشتار واقعی به مدل واقعی (Ollama/vLLM) نیاز دارد.
- «خودبهبودی» تعریف Agent را تغییر می‌دهد، نه وزن‌های مدل (هیچ fine-tune‌ای انجام نمی‌شود).
- تک‌شرکتی و تک‌پردازشی است (sqlite + bus درون‌فرآیندی)؛ برای مقیاس، Postgres و broker لازم است.
- Studio آپ‌استریم به `npm install` نیاز دارد؛ رابط اصلی محصول، کنسول خود شرکت است.
