from __future__ import annotations
"""
Парсер HTML карточки 1688 под текущий UI (ui_card.py).

Экспорт:
- parse_product_from_html(html: str, product_url: str = "") -> ProductData
- parse_1688_supplier_contacts(html: str) -> dict

Фокус правки: надёжно доставать URL и имя поставщика из блока
<div class="shop-container"> ... <a class="shop-company-name" href="..."> <h1 title="..."> ...
и парсить контакты с вкладки «联系方式».
"""
from dataclasses import replace
from typing import List, Dict, Optional
from urllib.parse import urljoin
import re

from bs4 import BeautifulSoup

from models import ProductData, Packaging, SupplierInfo, Variation, PriceTier


_num = re.compile(r"\d+")
_money = re.compile(r"([0-9]+(?:\.[0-9]+)?)")


def _text(el) -> str:
    if not el:
        return ""
    return re.sub(r"\s+", " ", el.get_text(strip=True))


def _float(txt: str) -> Optional[float]:
    m = _money.search(txt or "")
    return float(m.group(1)) if m else None


def _int(txt: str) -> Optional[int]:
    m = _num.search(txt or "")
    return int(m.group(0)) if m else None


# ---------------- Product ----------------

def parse_product_from_html(html: str, product_url: str = "") -> ProductData:
    soup = BeautifulSoup(html or "", "html.parser")

    # Title / category (минимум — берём из <title>)
    title = _text(soup.select_one('h1')) or (soup.title.string.strip() if soup.title else "—")
    category_path = _text(soup.select_one('.breadcrumb, .category-path'))

    # Main image / gallery (пробуем превью)
    main_img = ""
    img = soup.select_one('img.preview-img, .main-image img, .images img')
    if img and img.get('src'):
        main_img = img['src']

    gallery: List[str] = []
    for im in soup.select('div img'):
        src = (im.get('src') or '').strip()
        if src and src.startswith('http') and src not in gallery:
            gallery.append(src)
        if len(gallery) >= 12:
            break

    # Price tiers
    price_min = None
    price_max = None
    tiers: List[PriceTier] = []
    price_box = soup.select_one('#mainPrice .price-component.step-price, #mainPrice .price-component.range-price')
    if price_box:
        parts = price_box.select('.price-comp')
        for p in parts:
            ptxt = _text(p.select_one('.price-info'))
            price = _float(ptxt)
            qty_txt = _text(p.find('p'))
            qty = _int(qty_txt)
            if price is not None:
                if qty is None:
                    qty = 1
                tiers.append(PriceTier(min_qty=qty, price_cny=price))
                price_min = price if price_min is None else min(price_min, price)
                price_max = price if price_max is None else max(price_max, price)
    # Fallback: одиночная цена
    if price_min is None:
        solo = soup.select_one('#mainPrice .price-info, #mainPrice')
        if solo:
            val = _float(_text(solo))
            if val is not None:
                price_min = price_max = val

    # MOQ
    moq = None
    moq_el = soup.select_one('#mainPrice .price-component p span, #mainPrice .price-component p')
    moq = _int(_text(moq_el)) if moq_el else None

    # Ship from
    ship_from = _text(soup.select_one('#shippingServices .location')) or None

    # Specs (商品属性)
    specs: Dict[str, str] = {}
    for row in soup.select('.od-collapse-module .ant-descriptions-row'):
        ths = row.select('th')
        tds = row.select('td')
        for i in range(0, min(len(ths), len(tds))):
            k = _text(ths[i])
            v = _text(tds[i])
            if k:
                specs[k] = v

    # Variations (skuSelection)
    variations: List[Variation] = []
    for i, it in enumerate(soup.select('#skuSelection .expand-view-item')):
        label = _text(it.select_one('.item-label'))
        price = _float(_text(it.select_one('.item-price-stock')))
        stock_txts = [el.get('data') or '' for el in it.select('.item-price-stock od-text')]
        stock = None
        # запасной вариант: текст внутри "库存xxx个"
        if stock is None:
            st = _text(it)
            m = re.search(r"库存(\d+)个", st)
            if m:
                stock = int(m.group(1))
        img = it.select_one('img')
        image = img.get('src') if img and img.get('src') else None
        options = {'颜色': label} if label else {}
        variations.append(Variation(sku=f'VAR-{i+1}', options=options, image=image, price_cny=price, stock=stock))

    # Packaging (包装信息) — вес в граммах -> кг
    packaging = Packaging()
    w = _text(soup.select_one('.module-od-product-pack-info table tbody td, .module-od-product-pack-info .field-value'))
    if w:
        fw = _float(w)
        if fw is not None:
            packaging = replace(packaging, unit_weight_kg=(fw / 1000.0))

    # Supplier (shop/factory) — robust search across page
    supplier = None

    def _mk_supplier(name: str, href: str) -> Optional[SupplierInfo]:
        if not href:
            return None
        href = urljoin(product_url or '', href.strip())
        nm = (name or '').strip() or '-'
        return SupplierInfo(name=nm, url=href)

    # 1) Пробуем стандартный блок шапки магазина
    container = soup.select_one('div.shop-container') or soup
    link = container.select_one('a.shop-company-name, a[data-trace="SHOP_CREDIT"]')
    if link:
        h1 = link.find('h1')
        name = (h1.get('title') or '').strip() if h1 and h1.has_attr('title') else _text(h1) or _text(link)
        supplier = _mk_supplier(name, link.get('href'))

    # 2) Любая ссылка на creditdetail.htm (часто там карточка компании)
    if not supplier:
        l2 = soup.select_one('a[href*="creditdetail.htm"]')
        if l2:
            h1 = l2.find('h1')
            name = (h1.get('title') or '').strip() if h1 and h1.has_attr('title') else _text(h1) or _text(l2)
            supplier = _mk_supplier(name, l2.get('href'))

    # 3) Кнопки «进店铺 / 进工厂» как запасной вариант
    if not supplier:
        l3 = soup.select_one('a[data-trace="SHOP_HOME_PAGE"], a[data-trace="SHOP_FACTORY_PAGE"]')
        if l3:
            h1 = (soup.select_one('div.shop-container h1[title]') or
                  soup.select_one('div.shop-container h1') or l3.find('h1'))
            name = (h1.get('title') or '').strip() if h1 and h1.has_attr('title') else _text(h1) or _text(l3)
            supplier = _mk_supplier(name, l3.get('href'))

    # 4) Любая ссылка на поддомен *.1688.com с offerId — иногда только он есть в шапке
    if not supplier:
        l4 = soup.select_one('a[href*=".1688.com/"][href*="offerId="]')
        if l4:
            supplier = _mk_supplier(_text(l4), l4.get('href'))


    return ProductData(
        product_url=product_url or '',
        title=title or '—',
        category_path=category_path or '',
        main_image=main_img or '',
        gallery=gallery,
        price_min_cny=price_min,
        price_max_cny=price_max,
        price_tiers=tiers,
        moq=moq,
        ship_from=ship_from,
        specs=specs,
        variations=variations,
        packaging=packaging,
        supplier=supplier,
    )


# ---------------- Contacts (联系方式) ----------------

def parse_1688_supplier_contacts(html: str) -> Dict[str, str]:
    """Парсит контакты со страницы/вкладки «联系方式».
    Возвращает dict: company, phone, mobile, fax, address, contact_person
    """
    soup = BeautifulSoup(html or '', 'html.parser')

    out: Dict[str, str] = {}

    # company — ближайший блок после заголовка «联系方式»
    h = None
    for el in soup.find_all(text=True):
        if isinstance(el, str) and '联系方式' in el:
            h = el
            break
    if h:
        # следующий видимый блок-текст
        cur = soup.find(string=h)
        while cur and (cur.parent is not None):
            nxt = cur.parent.find_next_sibling()
            if not nxt:
                cur = cur.parent
                continue
            txt = _text(nxt)
            if txt and not txt.endswith('：'):
                out['company'] = txt
                break
            cur = nxt

    def pick(label: str) -> Optional[str]:
        # ищем элемент, чьё содержимое равно «标签：» или «标签»
        cand = soup.find(lambda tag: tag and tag.name in ('div','span','td','th') and _text(tag) in (label, f'{label}：'))
        if cand:
            sib = cand.find_next_sibling()
            if sib:
                return _text(sib) or None
        # запасной: регэксп по тексту
        m = re.search(rf'{label}[:：]\s*([^\n\r]+)', soup.get_text("\n"))
        return m.group(1).strip() if m else None

    out['phone'] = pick('电话') or ''
    out['mobile'] = pick('手机') or ''
    out['fax'] = pick('传真') or ''
    out['address'] = pick('地址') or ''

    # контактное лицо — фраза, оканчивающаяся на 女士/先生
    person = soup.find(lambda tag: tag and tag.get_text(strip=True).endswith(('女士','先生')))
    if person:
        out['contact_person'] = person.get_text(strip=True)

    # подчистим «暂无»
    for k,v in list(out.items()):
        if v and v.strip() in ('暂无','--'):
            out[k] = ''

    return out
