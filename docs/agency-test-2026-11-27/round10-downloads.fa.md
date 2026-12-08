# دانلود واقعی، چند موتور جست‌وجو، و تصمیم بنیان‌گذار

دور دهم سه شکافی را می‌بندد که در دور نهم صادقانه اعلام کرده بودم «تست نشده».

---

## ۱. دانلود واقعی — اثبات‌شده

قبلاً فقط allowlist و رد شدن دامنهٔ ناشناس تست شده بود. حالا یک فایل واقعی از
PyPI دانلود شد:

| | |
|---|---|
| منبع | `files.pythonhosted.org` (بستهٔ `six` 1.17.0) |
| حجم | ۱۱٬۰۵۰ بایت |
| SHA-256 | گرفته و ثبت شد |
| وضعیت | `quarantined` |
| اجرا | **`executed: False`** |
| اعتبار فایل | wheel واقعی، ۶ فایل داخلش |

بعد از تأیید بنیان‌گذار روی سرور زنده:

```
state: approved | executed: False
unpacked to: ...-contents
contents on disk: six.py, six-1.17.0.dist-info
```

**هیچ‌چیز اجرا نشد.** تأیید یعنی «این فایل را باز کن تا ببینم چیست»، نه «نصبش کن».

---

## ۲. یک موتور جست‌وجو، تک‌نقطهٔ شکست بود

اگر شبکهٔ شرکت یا یک فیلتر ملی DuckDuckGo را ببندد، **کل ریسرچ از کار
می‌افتد**. حالا چهار موتور به ترتیب امتحان می‌شوند و اولین پاسخ‌دهنده برنده است:

| # | موتور | میزبان |
|---|---|---|
| ۱ | DuckDuckGo | `html.duckduckgo.com` |
| ۲ | Brave | `search.brave.com` |
| ۳ | Startpage | `www.startpage.com` |
| ۴ | Mojeek | `www.mojeek.com` |

هر کدام میزبان جداست، پس بستن یکی یعنی بستن همه نیست. و گزارش صادق است:
`engine` می‌گوید کدام جواب داد، `tried` می‌گوید کدام‌ها رد شدند.

روی این sandbox هر چهار مسدودند، و حالا پیام دقیق است:

```
Public web search is unreachable from this machine
(duckduckgo:ConnectError, brave:ConnectError, startpage:ConnectError, mojeek:ConnectError).
Check that the server can reach the internet.
```

قبلاً این پیام «temporarily unavailable» بود — بی‌فایده.

---

## ۳. یک باگ واقعی: خطای SSL پنهان می‌شد

`find_software` هر خطای یک منبع را می‌بلعید. روی این ماشین گواهی TLS برای
`api.github.com` معتبر نبود، و نتیجه‌اش این بود:

```
count: 0        ← خواننده فکر می‌کند «چنین بسته‌ای وجود ندارد»
```

در حالی که واقعیت این بود: «شبکهٔ این ماشین به GitHub وصل نمی‌شود». حالا:

```
count: 2 | source_errors: ['github:ConnectError']
```

این تفاوت بین «نبود» و «ندیدن» است — و در گزارش پروژه دیده می‌شود.

---

## ۴. قرنطینه بن‌بست نبود

| endpoint | کار |
|---|---|
| `GET /api/downloads` | همهٔ فایل‌های دریافت‌شده با digest، منبع و وضعیت |
| `POST /api/downloads/{id}/decision` | `{"approve": true/false, "note": "..."}` |

- **تأیید** → آرشیو باز می‌شود تا محتوایش را ببینید. نه نصب، نه اجرا، نه اضافه
  شدن به PATH.
- **رد** → فایل از دیسک حذف می‌شود.

### حملهٔ path traversal مسدود شد

آرشیوی که عضو `../../escaped.txt` دارد، یک «نوشتن در هر جای دیسک» است. کد
قبل از extract همهٔ مسیرها را بررسی می‌کند و در صورت خطر `ResearchError`
می‌دهد. تست `test_a_malicious_archive_cannot_write_outside_its_folder` این را
pin کرده است.

---

## اثبات

**pytest:** **۸۰۱ passed** (۶ تست تازه در `test_research_and_learning.py`).

**سرور زنده:** دانلود واقعی → `GET /api/downloads` → تأیید → باز شدن روی دیسک،
همه از طریق API واقعی.

---

## محدودیت‌ها

- جست‌وجوی وب در این sandbox با **هر چهار موتور** شکست خورد (شبکهٔ محدود).
  کد درست است و مسیر fallback تست واحد دارد، ولی جست‌وجوی واقعی روی این ماشین
  دیده نشد.
- GitHub از این ماشین با خطای گواهی TLS رد می‌شود؛ PyPI کار می‌کند.
- باز کردن آرشیو فقط برای `.whl` و `.zip` پیاده شده. فرمت‌های دیگر
  (`.tar.gz`، `.exe`) در قرنطینه می‌مانند و فقط digestشان ثبت می‌شود.
