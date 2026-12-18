"""Small versioned language rules. Targets are phrases, never tenant category IDs."""

from types import MappingProxyType
from typing import Annotated

from pydantic import Field

from search_platform.category_intelligence.contracts import Contract, Identifier, Label


class ProductTypeRule(Contract):
    rule_id: Identifier
    sources: Annotated[tuple[Label, ...], Field(min_length=1, max_length=16)]
    targets: Annotated[tuple[Label, ...], Field(min_length=1, max_length=8)]
    parents: Annotated[tuple[Label, ...], Field(max_length=4)] = ()
    coherent_variants: bool = False


DEFAULT_RULES = (
    ProductTypeRule(
        rule_id="suitcases",
        sources=("چمدان", "suitcase"),
        targets=("چمدان", "suitcase"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="wallets",
        sources=("کیف پول", "کیفپول", "wallet"),
        targets=("کیف پول", "کیفپول", "wallet"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="mascara",
        sources=("ریمل", "mascara"),
        targets=("ریمل", "mascara"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="hearing-aids",
        sources=("سمعک", "hearing aid"),
        targets=("سمعک", "سمعک و لوازم جانبی", "hearing aid"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="camping-tent",
        sources=("چادر مسافرتی", "چادر کوهنوردی", "چادر کمپینگ"),
        targets=("چادر مسافرتی", "چادر کوهنوردی", "چادر کمپینگ", "تجهیزات اسکان"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="sleeping-bag",
        sources=("کیسه خواب کوهنوردی", "کیسه خواب کمپینگ", "کیسه خواب مسافرتی"),
        targets=("کیسه خواب کوهنوردی", "کیسه خواب مسافرتی", "کیسه خواب کمپینگ", "تجهیزات اسکان"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="school-supplies",
        sources=("لوازم تحریر", "نوشت افزار", "نوشتافزار"),
        targets=("لوازم تحریر", "نوشت افزار", "نوشتافزار"),
    ),
    ProductTypeRule(
        rule_id="lipstick",
        sources=("رژ لب", "رژلب", "lipstick"),
        targets=("رژ لب", "رژلب", "lipstick"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="fragrance",
        sources=("عطر", "ادکلن", "ادکلون", "پرفیوم", "perfume"),
        targets=("عطر", "ادکلن", "پرفیوم", "perfume"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="wristwatch",
        sources=("ساعت مچی", "wristwatch"),
        targets=(
            "ساعت مچی",
            "ساعت مردانه",
            "ساعت زنانه",
            "ساعت پسرانه",
            "ساعت دخترانه",
            "wristwatch",
        ),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="socks",
        sources=("جوراب", "socks"),
        targets=("جوراب", "socks"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="scarf",
        sources=("روسری",),
        targets=("روسری", "شال و روسری"),
        coherent_variants=True,
    ),
    ProductTypeRule(rule_id="shawl", sources=("شال",), targets=("شال",), coherent_variants=True),
    ProductTypeRule(
        rule_id="tshirt",
        sources=("تی شرت", "تیشرت", "tshirt"),
        targets=("تی شرت", "تیشرت", "tshirt"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="backpack",
        sources=("کوله پشتی", "کولهپشتی", "backpack"),
        targets=("کوله پشتی", "کولهپشتی", "کیف و کوله سفری", "backpack"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="clippers",
        sources=("ناخن گیر", "ناخنگیر"),
        targets=("ناخن گیر", "ناخنگیر"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="shaver",
        sources=("ریش تراش", "ریشتراش", "ماشین اصلاح صورت"),
        targets=("ریش تراش", "ریشتراش", "ماشین اصلاح صورت", "اصلاح موی صورت"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="moisturizer",
        sources=("مرطوب کننده", "مرطوبکننده"),
        targets=("مرطوب کننده", "کرم مرطوب کننده"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="sunscreen",
        sources=("ضد آفتاب", "ضدآفتاب", "sunscreen"),
        targets=("ضد آفتاب", "کرم ضد آفتاب", "ضدآفتاب", "sunscreen"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="palette-senses",
        sources=("پالت",),
        targets=("پالت", "پالت رنگ", "پالت سایه", "سایه چشم"),
        coherent_variants=False,
    ),
    ProductTypeRule(
        rule_id="sleeve-senses",
        sources=("ساق",),
        targets=("ساق", "جوراب و ساق", "ساق دست", "ساق پا"),
        coherent_variants=False,
    ),
    ProductTypeRule(
        rule_id="shoes",
        sources=("کفش", "shoes", "shoe"),
        targets=("کفش", "shoes", "shoe"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="shampoo",
        sources=("شامپو", "shampoo"),
        targets=("شامپو", "shampoo"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="pen-ambiguous",
        sources=("قلم",),
        targets=("قلم", "خودکار", "خودکار و روان نویس", "قلم لمسی", "قلم مو", "قلم موی ناخن"),
    ),
    ProductTypeRule(
        rule_id="sneakers",
        sources=("کتونی", "کتانی", "اسنیکر", "sneakers"),
        targets=("کتانی", "کفش ورزشی", "کفش اسپرت", "sneakers"),
        parents=("کفش", "shoes"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="mobile-phone",
        sources=("موبایل", "گوشی", "smartphone", "mobile phone"),
        targets=("گوشی موبایل", "گوشی همراه", "تلفن همراه", "موبایل", "smartphone", "mobile phone"),
        parents=("گوشی",),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="phone-case",
        sources=("قاب گوشی", "کاور گوشی", "قاب موبایل", "phone case"),
        targets=("قاب گوشی", "کاور گوشی", "کیف و کاور گوشی", "قاب موبایل", "phone case"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="laptop",
        sources=("لپتاپ", "لپ تاپ", "laptop"),
        targets=("لپ تاپ", "لپتاپ", "رایانه همراه", "laptop"),
        parents=("کامپیوتر",),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="headphones",
        sources=("هدفون", "headphones"),
        targets=("هدفون", "headphones"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="earphones",
        sources=("هندزفری", "earphones"),
        targets=("هندزفری", "هدفون و هدست و هندزفری", "earphones"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="keyboard",
        sources=("کیبورد", "keyboard"),
        targets=("کیبورد", "صفحه کلید", "keyboard"),
    ),
    ProductTypeRule(
        rule_id="charger",
        sources=("شارژر", "شارژر گوشی", "شارژر موبایل", "phone charger"),
        targets=("شارژر گوشی", "شارژر موبایل", "شارژر", "charger"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="battery",
        sources=("باتری", "باتری گوشی", "phone battery"),
        targets=("باتری", "battery"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="storage",
        sources=("هارد", "هارد لپتاپ", "ssd"),
        targets=("هارد", "حافظه ssd", "ssd"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="tablet",
        sources=("تبلت", "tablet"),
        targets=("تبلت", "tablet"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="ballpoint",
        sources=("خودکار", "ballpoint pen"),
        targets=("خودکار", "خودکار و روان نویس", "ballpoint pen"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="mouse",
        sources=("ماوس", "computer mouse"),
        targets=("ماوس", "موشواره", "computer mouse"),
        coherent_variants=True,
    ),
    ProductTypeRule(
        rule_id="mous-ambiguous", sources=("موس",), targets=("موس", "ماوس", "موس مو", "موشواره")
    ),
    ProductTypeRule(
        rule_id="clothing",
        sources=("لباس", "پوشاک", "clothing"),
        targets=("لباس", "پوشاک", "clothing", "clothe"),
    ),
)

# These transformations are inference features only. They never rewrite a search request.
MODIFIER_ALIASES = MappingProxyType(
    {
        "مردونه": "مردانه",
        "زنونه": "زنانه",
        "بچگونه": "بچگانه",
        "پسرونه": "پسرانه",
        "دخترونه": "دخترانه",
        "نوزادی": "نوزاد",
        "اقایان": "مردانه",
        "بانوان": "زنانه",
        "زمستونی": "زمستانی",
        "تابستونی": "تابستانی",
        "men": "مردانه",
        "mens": "مردانه",
        "women": "زنانه",
        "womens": "زنانه",
    }
)
FUNCTION_WORDS = frozenset(("و", "با", "از", "در", "به", "برای", "the", "and", "for", "of", "with"))
NEUTRAL_WORDS = frozenset(
    (
        "مشکی",
        "سیاه",
        "سفید",
        "قرمز",
        "ابی",
        "سبز",
        "زرد",
        "بنفش",
        "صورتی",
        "طوسی",
        "سرمهای",
        "خردلی",
        "نارنجی",
        "زرشکی",
        "فیروزهای",
        "کرمی",
        "خوب",
        "باکیفیت",
        "اصل",
        "راحت",
        "xxl",
        "xl",
        "xs",
        "oversize",
        "oversized",
        "waterproof",
        "cotton",
        "matte",
        "خاکستری",
        "black",
        "white",
        "red",
        "blue",
        "green",
        "yellow",
        "pink",
        "purple",
        "کوچیک",
        "کوچک",
        "بزرگ",
        "small",
        "little",
        "big",
        "large",
        "ارزان",
        "ارزون",
        "گران",
        "جدید",
        "مدل",
        "طرح",
        "سایز",
        "بسته",
        "عدد",
        "عددی",
        "کد",
        "model",
        "pack",
        "خرید",
        "میخوام",
        "میخواهم",
        "لطفا",
        "یک",
        "یه",
        "محصول",
        "کالا",
        "زیر",
        "بالای",
        "تا",
        "قیمت",
        "تومان",
        "ریال",
        "هزار",
        "میلیون",
    )
)
REFINEMENTS = frozenset(
    ("مردانه", "زنانه", "دخترانه", "پسرانه", "بچگانه", "نوزاد", "ورزشی", "رسمی")
)
NEGATIONS = frozenset(("نه", "بدون", "نمیخوام", "نمیخواهم"))
ACCESSORIES = frozenset(
    (
        "قاب",
        "کاور",
        "کیف",
        "محافظ",
        "گلس",
        "باتری",
        "شارژر",
        "کابل",
        "قطعه",
        "قطعات",
        "لوازم",
        "پایه",
        "استند",
    )
)


# Extra attributes can qualify a known type. They never supply a type on their own.
TYPE_MODIFIERS = frozenset(
    (
        "نخی",
        "پنبه",
        "کتان",
        "نخ",
        "استیل",
        "چرمی",
        "پشمی",
        "ابریشمی",
        "تاشو",
        "دیجیتال",
        "دیجیتالی",
        "عقربه",
        "برقی",
        "فانتزی",
        "مجلسی",
        "زمستانی",
        "تابستانی",
        "طبی",
        "اسپرت",
        "ساده",
        "نرم",
        "مات",
        "مخملی",
        "ملایم",
        "تلخ",
        "خنک",
        "ضداب",
        "spf",
        "edp",
        "usb",
    )
)
NEUTRAL_PHRASES = (
    ("بی", "سیم"),
    ("قهوه", "ای"),
    ("سرمه", "ای"),
    ("فیروزه", "ای"),
    ("ضد", "اب"),
    ("درجه", "یک"),
    ("عقربه", "ای"),
    ("حرفه", "ای"),
    ("استین", "بلند"),
    ("استین", "کوتاه"),
    ("پیاده", "روی"),
)


# Reviewed fallback nouns and spelling targets for the legacy frequency route.
# The separate title-position route learns product names from the tenant.
PROFILE_NOUNS = frozenset(
    (
        "پازل",
        "مانتو",
        "فلاسک",
        "سشوار",
        "دستکش",
        "روسری",
        "گواش",
        "چتر",
        "روروک",
        "کالسکه",
        "مسواک",
        "ریمل",
        "هدفون",
        "بلوز",
        "هودی",
        "کتری",
        "قوری",
        "ماهیتابه",
        "ترازو",
        "ماگ",
        "پیانو",
        "گیتار",
        "ویولن",
        "مداد",
        "دفتر",
        "خودنویس",
        "خودکار",
        "جوراب",
        "کاپشن",
        "صندل",
        "دمپایی",
        "مبل",
        "میز",
        "صندلی",
    )
)


# Permit one Persian sound-alike substitution or one extra repeated letter.
HOMOPHONES = ("سصث", "زذضظ", "تط", "قغ", "حه")


ATTRIBUTE_TERMS = frozenset(
    (
        "چرمی",
        "چرم",
        "طبیعی",
        "مصنوعی",
        "نخی",
        "حریر",
        "مخمل",
        "جیر",
        "نرم",
        "سفت",
        "بیضی",
        "گرد",
        "مستطیل",
        "بلند",
        "کوتاه",
        "نازک",
        "ضخیم",
        "سبک",
        "ضداب",
    )
)
