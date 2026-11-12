"""Versioned, deterministic introductory IRR pricing; no floating-point money."""

import hashlib
import unicodedata
from typing import Any

TARIFF_VERSION = "irr-intro-v1"
AGREEMENT_VERSION = "prepaid-irr-2026-11-v1"
DEFAULT_SIZE = 20
RATES = {
    "base_rial": 10,
    "per_result_rial": 1,
    "per_query_word_rial": 2,
    "per_filter_rial": 5,
    "per_facet_rial": 2,
}
AGREEMENT_TEXT = """قرارداد استفاده از سرویس جستجو — نسخه prepaid-irr-2026-11-v1
این سرویس بر پایه کیف پول پیش‌پرداخت به ریال ایران (IRR) است. این قرارداد،
پرداخت پس از مصرف (pay as you go / بدهی یا صورتحساب پس‌پرداخت) نیست.
کاربر ابتدا کیف پول را شارژ می‌کند و هزینه هر درخواست جستجوی موفق از موجودی
کسر می‌شود. موجودی منفی و مصرف اعتباری مجاز نیست. در صورت کافی نبودن موجودی،
جستجو انجام نمی‌شود و کاربر باید کیف پول را دوباره شارژ کند.
تعرفه مقدماتی irr-intro-v1 برای هر صفحه: ۱۰ ریال پایه + ۱ ریال به ازای هر
نتیجه در اندازه صفحه درخواستی + ۲ ریال به ازای هر واژه غیرخالی پرس‌وجو +
۵ ریال به ازای هر شرط فیلتر + ۲ ریال به ازای هر فست درخواستی.
اندازه صفحه پیش‌فرض ۲۰ است؛ هزینه اندازه صفحه است و به تعداد نتایج برگشتی
بستگی ندارد. جستجوی موفق بدون نتیجه نیز هزینه دارد. فیلتر in یا range یک
شرط محسوب می‌شود. هر صفحه بعدی همان تعرفه تثبیت‌شده صفحه نخست را دارد.
فست‌های پیش‌فرض v2 هزینه اضافه ندارند؛ تنها تعداد فست‌هایی که صریحاً در
facet_groups یا facets درخواست می‌شوند در تعرفه محاسبه می‌شود. هر صفحه بیشترِ مقادیر فست با اندازه
۵۰ و یک فست، بدون واژه یا فیلتر جدید، ۶۲ ریال هزینه دارد.
آزادسازی مکان‌نما رایگان است. درخواست نامعتبر یا ناموفق هزینه نهایی ندارد؛
رزرو آن بازگردانده می‌شود. رزرو ناتمام پس از ۱۲۰ ثانیه در مراجعه بعدی به
کیف پول یا جستجو بازگردانده می‌شود. تکرار درخواست با کلید یکسان و بدنه یکسان
دوباره هزینه ندارد؛ برای درخواست ناموفق و بازگردانده‌شده کلید جدید لازم است.
قیمت و متن پذیرفته‌شده با نسخه ثبت می‌شوند. تغییر تعرفه مستلزم نسخه قرارداد
و پذیرش مجدد است. این نسخه صرفاً هزینه جستجو دارد و هزینه اشتراک دوره‌ای،
مالیات یا کارمزد اضافی ندارد. اطلاعات قرارداد و رسیدها از API قابل دریافت‌اند.
درگاه mock فقط برای توسعه است: پرداخت و بازپرداخت شبیه‌سازی می‌شوند، پول واقعی
منتقل نمی‌شود و رسید mock صورتحساب مالیاتی نیست. بازپرداخت mock فقط تا سقف
مبلغ پرداخت و موجودی قابل مصرف کیف پول انجام می‌شود.
پذیرش با نام اعلام‌شده، شناسه حساب، زمان، نسخه و هش متن ثبت می‌شود؛ این ثبت
پذیرش الکترونیکی است و امضای دیجیتال گواهی‌شده ارائه نمی‌کند.
"""
AGREEMENT_DIGEST = "sha256:" + hashlib.sha256(AGREEMENT_TEXT.encode()).hexdigest()


def tariff() -> dict[str, Any]:
    return {
        "version": TARIFF_VERSION,
        "currency": "IRR",
        "billing_model": "prepaid_wallet",
        "rates": RATES,
        "default_page_size": DEFAULT_SIZE,
        "maximum_page_size": 100,
        "minimum_topup_rial": 1000,
        "maximum_topup_rial": 1000000000,
        "facet_more_rial": 62,
        "cursor_release_rial": 0,
        "agreement_version": AGREEMENT_VERSION,
        "competitor_price_verified": False,
    }


def quote(q: str, size: int, filters: int, facets: int) -> dict[str, Any]:
    words = len(unicodedata.normalize("NFC", q).split())
    parts = {
        "base_rial": RATES["base_rial"],
        "page_rial": size * RATES["per_result_rial"],
        "query_rial": words * RATES["per_query_word_rial"],
        "filters_rial": filters * RATES["per_filter_rial"],
        "facets_rial": facets * RATES["per_facet_rial"],
    }
    return {
        "tariff_version": TARIFF_VERSION,
        "currency": "IRR",
        "page_size": size,
        "query_words": words,
        "filter_count": filters,
        "facet_count": facets,
        "components": parts,
        "total_rial": sum(parts.values()),
    }
