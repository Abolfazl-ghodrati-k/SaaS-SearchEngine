"""Catalog-based queries and judgments frozen before ranking capture.

Positive definitions use source department/category and title evidence. The
rules are deliberately narrow and are scored as automated catalog judgments.
"""

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Scenario:
    family: str
    query: str
    category: str
    required_title: str = ""
    related_title: str = ""
    substitute_title: str = ""
    mode: str = "all_words"
    must_not_be_empty: bool = True
    exact: bool = False
    protected: str | None = None
    brand_from: str | None = None


HOLDOUT = {"shampoo", "backpack", "speaker", "shoes", "category-traps", "exact-product"}

SCENARIOS = (
    Scenario("tablet", "تبلت", "^تبلت$", related_title="تبلت", mode="any_words"),
    Scenario("tablet", "تبلت اپل", "^تبلت$", "(?:اپل|ipad)", "تبلت"),
    Scenario("tablet", "تبلت اپل ۶۴ گیگابایت", "^تبلت$", "اپل.*64 گیگابایت", "تبلت"),
    Scenario("tablet", "تبلت هوآوی", "^تبلت$", "(?:هوآوی|هواوی|matepad)", "تبلت"),
    Scenario("notebook", "دفتر مشق", "دفتر و کاغذ", "دفتر مشق", "دفتر"),
    Scenario("notebook", "دفترچه یادداشت", "دفتر و کاغذ", "^دفتر(?:چه)? یادداشت", "دفتر"),
    Scenario("notebook", "دفتر نت موسیقی", "دفتر و کاغذ", "دفتر نت", "دفتر"),
    Scenario("pens", "خودکار", "نوشت افزار", "^خودکار", related_title="خودکار", mode="any_words"),
    Scenario("pens", "خودکار چهار رنگ", "نوشت افزار", "^خودکار.*(?:چهار|4) رنگ", "خودکار"),
    Scenario("pens", "خودكار كلارو", "نوشت افزار", "^خودکار.*کلارو", "خودکار"),
    Scenario(
        "charger",
        "شارژر دسته پلی استیشن",
        "لوازم جانبی کنسول بازی",
        "(?=.*شارژر)(?=.*دسته)(?=.*(?:پلی استیشن|ps[45]))",
        "شارژر",
    ),
    Scenario("charger", "شارژر کواد کوپتر", "اسباب بازی", "شارژر.*کواد", "شارژر"),
    Scenario("perfume", "عطر جیبی مردانه", "^عطر", "(?:عطر|پرفیوم).*جیبی.*مردانه", "عطر"),
    Scenario("perfume", "عطر جیبی زنانه", "^عطر", "(?:عطر|پرفیوم).*جیبی.*زنانه", "عطر"),
    Scenario("perfume", "عطر ژک ساف", "^عطر", "ژک ساف", "عطر"),
    Scenario("coffee", "قهوه فوری", "مواد غذایی", "^قهوه .*فوری", "^قهوه ", "^قهوه "),
    Scenario("coffee", "رنگ مو قهوه ای", "آرایش مو", "رنگ مو.*قهوه", "قهوه"),
    Scenario("camping", "کتری سفری", "لوازم کمپینگ", "کتری", "کتری"),
    Scenario("shampoo", "شامپو مو", "شامپو و مراقبت مو", "شامپو", "شامپو"),
    Scenario("shampoo", "شامپو لورآل", "شامپو و مراقبت مو", "شامپو.*لورآل", "شامپو"),
    Scenario("shampoo", "شامپو بدن دورو", "بهداشت و مراقبت بدن", "شامپو.*دورو", "شامپو"),
    Scenario("backpack", "کوله پشتی", ".*", "^کوله پشتی", "^(?:کوله پشتی|بند کوله پشتی)"),
    Scenario("backpack", "كوله پشتي دخترانه", ".*", "^کوله پشتی.*دخترانه", "^کوله پشتی"),
    Scenario(
        "backpack", "کوله‌پشتی نشنال جئوگرافیک", ".*", "^کوله پشتی.*نشنال جئوگرافیک", "^کوله پشتی"
    ),
    Scenario("speaker", "اسپیکر مانیتور", "تجهیزات استودیویی", "^اسپیکر مانیتور", "اسپیکر"),
    Scenario(
        "speaker", "اسپیکر مانیتور مکی", "تجهیزات استودیویی", "^اسپیکر مانیتور.*مکی", "اسپیکر"
    ),
    Scenario("speaker", "کابل اسپیکر", "تجهیزات استودیویی", "^کابل.*اسپیکر", "اسپیکر"),
    Scenario("shoes", "کفش زنانه", "^کفش", "^کفش.*زنانه", "کفش"),
    Scenario("shoes", "کفش مردانه", "^کفش", "^کفش.*مردانه", "کفش"),
    Scenario("shoes", "بند کفش", "^کفش", "^بند کفش", "کفش"),
    Scenario(
        "category-traps",
        "گوشی موبایل",
        "^گوشی موبایل",
        related_title="^(?:حلقه|پایه|کاور|قاب) نگهدارنده.*گوشی موبایل",
        must_not_be_empty=False,
    ),
    Scenario("category-traps", "زیردریایی اتمی", "^زیردریایی اتمی$", must_not_be_empty=False),
    Scenario("category-traps", "ژغپطکژص", "^ژغپطکژص$", mode="any_words", must_not_be_empty=False),
    Scenario(
        "exact-product", "apple iPad 2022 WIFI 64", "^تبلت$", exact=True, protected="dk-10003241"
    ),
    Scenario("exact-product", "iPad Pro 11 2021 5G", "^تبلت$", exact=True, protected="dk-5561272"),
    Scenario(
        "exact-product",
        "تبلت ۶۴ گیگ",
        "^تبلت$",
        exact=True,
        protected="dk-10003241",
        brand_from="dk-7746660",
        must_not_be_empty=False,
    ),
)

_FOLD = str.maketrans("كيى۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩\u200c", "کیی01234567890123456789 ")


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).translate(_FOLD).casefold().split())


def grade(scenario: Scenario, product: dict, brand: str | None) -> tuple[int, bool]:
    attributes = product["attributes"]
    title = normalize(product["title"])
    if scenario.protected and product["item_id"] != scenario.protected:
        return 0, True
    if brand and product["brand"] != brand:
        return 0, True
    if re.search(scenario.category, normalize(attributes["source_category"])):
        if re.search(scenario.required_title, title):
            return 3, False
        if scenario.substitute_title and re.search(scenario.substitute_title, title):
            return 2, False
    return int(bool(scenario.related_title and re.search(scenario.related_title, title))), False
