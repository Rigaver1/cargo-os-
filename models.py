from __future__ import annotations

"""
Data models for 1688 cargo manager application.
Выделены в отдельный модуль, чтобы обойти лимиты холста и упростить поддержку.
Ничего в логике не меняем — только структура.
"""

from dataclasses import dataclass, field
from typing import List, Dict, Optional


# === Ценообразование ===
@dataclass
class PriceTier:
    """Ступенчатая цена: от min_qty — price_cny (в юанях)."""
    min_qty: int
    price_cny: float


# === Вариация товара (цвет/размер и т.д.) ===
@dataclass
class Variation:
    """Одна вариация товара.
    options — произвольные опции, например {"Цвет": "Черный", "Размер": "XL"}.
    """
    sku: str
    options: Dict[str, str]
    image: Optional[str] = None
    price_cny: Optional[float] = None
    stock: Optional[int] = None


# === Упаковка ===
@dataclass
class Packaging:
    unit_weight_kg: Optional[float] = None
    unit_volume_m3: Optional[float] = None
    carton_qty: Optional[int] = None
    carton_weight_kg: Optional[float] = None
    carton_size_cm: Optional[str] = None  # формат: "60x40x40"


# === Поставщик ===
@dataclass
class SupplierInfo:
    name: str
    url: str
    level: Optional[str] = None          # напр. «金牌» (значки/бейджи)
    years: Optional[int] = None
    verified: Optional[bool] = None
    rating: Optional[float] = None
    address: Optional[str] = None
    business_type: Optional[str] = None
    contact: Optional[str] = None
    recent_transactions: Optional[str] = None

    # Контакты из вкладки «联系方式» (если удалось распарсить)
    phone: Optional[str] = None
    mobile: Optional[str] = None
    fax: Optional[str] = None
    contact_person: Optional[str] = None


# === Товар ===
@dataclass
class ProductData:
    product_url: str
    title: str
    category_path: str
    main_image: str

    gallery: List[str] = field(default_factory=list)

    price_min_cny: Optional[float] = None
    price_max_cny: Optional[float] = None
    price_tiers: List[PriceTier] = field(default_factory=list)

    moq: Optional[int] = None
    ship_from: Optional[str] = None

    specs: Dict[str, str] = field(default_factory=dict)
    variations: List[Variation] = field(default_factory=list)

    packaging: Packaging = field(default_factory=Packaging)
    supplier: Optional[SupplierInfo] = None


# === Логистический калькулятор (параметры) ===
@dataclass
class LogisticsParams:
    cny_rate_rub: float = 13.0            # курс CNY→RUB
    commission_pct: float = 5.0           # комиссия, %
    inland_cny_per_kg: float = 2.0        # внутренняя логистика по Китаю, CNY/кг
    intl_rub_per_kg: float = 280.0        # международная логистика, RUB/кг
    customs_duty_pct: float = 0.0         # пошлина, %
    vat_pct: float = 20.0                 # НДС, %


__all__ = [
    "PriceTier",
    "Variation",
    "Packaging",
    "SupplierInfo",
    "ProductData",
    "LogisticsParams",
]
