"""Deterministic diverse stage catalogs; the original 500 fixtures stay unchanged."""

import argparse
import hashlib
import json
import random
from pathlib import Path

from catalogs import PROFILES, SEED, generate


def generate_scaled(index, count):
    if count not in (500, 5000, 50000):
        raise ValueError("Only the declared S1/S2/S3 stages are admitted")
    products = generate(index)
    rng = random.Random(SEED + 100 + index)
    slug, _, names, _ = PROFILES[index]
    colors = ["مشکی", "سفید", "آبی", "قرمز", "نقره‌ای", "سبز", "خاکستری", "کرم"]
    descriptors = ["حرفه‌ای", "اقتصادی", "سبک", "تقویت‌شده", "کلاسیک", "Premium", "Plus", "جدید"]
    materials = ["پلیمر", "فلز", "پارچه", "چرم مصنوعی", "ترکیبی", "سرامیک", "شیشه"]
    for i in range(500, count):
        category = i % 5
        color = colors[rng.randrange(len(colors))]
        model = f"M{i % 40:02d}"
        series = f"{slug.upper()}-{i // 40:04d}"
        year = str(2020 + i % 7)
        digits = str(i % 40)
        if i % 3 == 0:
            digits = digits.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
        title = f"{names[category]} {model} {descriptors[i % len(descriptors)]} مدل {digits} سری {series} رنگ {color}"
        if i % 7 == 0:
            title = title.replace("ی", "ي").replace("ک", "ك")
        if i % 11 == 0:
            title = title.replace(" ", "  ")
        products.append(
            {
                "item_id": f"PRD-{i + 1:04d}",
                "title": title,
                "brand": "brand-" + str(i % 5),
                "category": "category-" + str(category),
                "description": f"کالای {names[category]}؛ مجموعه {series} سال {year}؛ جنس {materials[i % len(materials)]}؛ بسته {1 + i % 6} عددی؛ ضمانت {6 + i % 25} ماه؛ فروشگاه {slug}؛ شناسه {model}؛ {color}",
                "price_amount": rng.randrange(100, 100000) * 10000,
                "stock_state": "out_of_stock" if i % 13 == 0 else "in_stock",
                "color": color,
                "model_identifier": series,
            }
        )
    return products


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    manifest = []
    for count in (500, 5000, 50000):
        for index, (slug, _, _, _) in enumerate(PROFILES):
            products = generate_scaled(index, count)
            encoded = (
                json.dumps(products, ensure_ascii=False, separators=(",", ":")) + "\n"
            ).encode()
            path = args.output / f"{slug}-{count}.json"
            path.write_bytes(encoded)
            manifest.append(
                {
                    "customer": slug,
                    "products": count,
                    "sha256": hashlib.sha256(encoded).hexdigest(),
                    "bytes": len(encoded),
                    "unique_titles": len({p["title"] for p in products}),
                    "original_500_preserved": products[:500] == generate(index),
                }
            )
    (args.output / "manifest.json").write_text(
        json.dumps({"seed": SEED, "stages": manifest}, indent=2)
    )
    print(json.dumps(manifest), flush=True)


if __name__ == "__main__":
    main()
