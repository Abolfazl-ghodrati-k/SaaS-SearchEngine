"""Reproducible Persian products; all fields map to actual canonical families."""

import random

SEED = 20261009
PROFILES = [
    (
        "pars",
        "Pars Digital",
        ["گوشی سامسونگ", "لپ تاپ لنوو", "هدفون بی‌سیم", "ساعت هوشمند", "شارژر سریع"],
        ["موبایل", "لپ‌تاپ", "هدفون", "ساعت هوشمند", "لوازم جانبی"],
    ),
    (
        "aria",
        "Aria Fashion",
        ["پیراهن مردانه", "مانتو زنانه", "کفش پیاده‌روی", "کیف چرمی", "لباس ورزشی"],
        ["پوشاک مردانه", "پوشاک زنانه", "کفش", "کیف", "لباس ورزشی"],
    ),
    (
        "khaneh",
        "Khaneh Market",
        ["ماشین لباسشویی", "ظرف آشپزخانه", "قهوه ساز", "جارو برقی", "چراغ خانه"],
        ["لوازم خانگی", "لوازم آشپزخانه", "قهوه‌ساز", "نظافت منزل", "تجهیزات خانه"],
    ),
]


def generate(index: int, count: int = 500) -> list[dict]:
    rng = random.Random(SEED + index)
    slug, _, names, _ = PROFILES[index]
    products = []
    for i in range(count):
        text = names[i % 5]
        model = f"M{i % 40:02d}"
        digits = str(i % 40)
        if i % 3 == 0:
            digits = digits.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
        title = f"{text} {model} مدل {digits}"
        if i % 7 == 0:
            title = title.replace("ی", "ي").replace("ک", "ك")
        if i % 11 == 0:
            title = title.replace(" ", "  ")
        products.append(
            {
                "item_id": f"PRD-{i + 1:04d}",
                "title": title,
                "brand": "brand-" + str(i % 5),
                "category": "category-" + str(i % 5),
                "description": f"کالای با کیفیت {text} با ضمانت؛ فروشگاه {slug}؛ شناسه {model}",
                "price_amount": rng.randrange(100, 100000) * 10000,
                "stock_state": "out_of_stock" if i % 13 == 0 else "in_stock",
                "color": ["مشکی", "سفید", "آبی"][i % 3],
            }
        )
    # Identical external IDs and identical titles/brands, yet separate incarnations.
    products[0].update(title="گوشی سامسونگ A55", description="کالای مشترک آزمایشی", brand="brand-0")
    # Matched field lengths and one occurrence make the score competition explicit.
    for offset, title, brand, description in [
        (1, "آزمونرتبه", "brand-neutral", "نمونه"),
        (2, "نمونه", "brand-rank", "نمونه"),
        (3, "نمونه", "brand-neutral", "آزمونرتبه"),
        (4, "آزمونرتبه", "brand-neutral", "آزمونرتبه"),
    ]:
        products[offset].update(title=title, brand=brand, description=description)
    products[5].update(title=f"نشانگر {slug} Sentinel", description="کالای قابل ردیابی مستقل")
    return products


def fields(weights: tuple[int, int, int]) -> list[dict]:
    result = [
        {"name": name, "path": path, "type": "text", "searchable": True, "weight": weight}
        for name, path, weight in zip(
            ("title", "brand", "description"),
            ("title", "brand_name", "description"),
            weights,
            strict=True,
        )
    ]
    for name, path, kind in [
        ("identifier", "item_id", "keyword"),
        ("source", "source_id", "keyword"),
        ("category", "category_ids", "keyword"),
        ("stock", "offers.stock_state", "keyword"),
        ("price", "offers.price_amount", "long"),
    ]:
        result.append(
            {
                "name": name,
                "path": path,
                "type": kind,
                "filterable": True,
                "facetable": True,
                "sortable": True,
            }
        )
    result[3].update(searchable=True, weight=1)
    return result
