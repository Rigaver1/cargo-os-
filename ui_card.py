from __future__ import annotations
"""
PySide6 GUI (карточка товара + загрузчик) — тот самый интерфейс, который тебе понравился.
Мы НЕ убирали PySide6 из проекта — мы разнесли код по файлам.
Этот модуль содержит весь UI и напрямую использует PySide6.

Зависимости по проекту:
- models.py — dataclass-модели
- parsers_1688.py — парсинг HTML 1688
- translate_zh_ru.py — перевод спецификаций zh→ru (опционально)
- cdp_client_v_2_reuse_tab.py — работа с открытой сессией Chrome DevTools 9222 (опционально)
"""

import json
import time
import requests
from dataclasses import asdict, replace
from typing import Optional, List, Dict

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QScrollArea, QLineEdit,
    QGridLayout, QGroupBox, QMessageBox, QSizePolicy, QSpacerItem, QInputDialog
)

from models import ProductData, Packaging, SupplierInfo, Variation, PriceTier
from parsers_1688 import parse_product_from_html

# === опциональные модули ===
try:
    from translate_zh_ru import translate_specs_zh_ru
except Exception:
    def translate_specs_zh_ru(specs: dict) -> dict:
        return specs  # no-op, если модуль ещё не подключили

try:
    from cdp_client import cdp_open_or_navigate, cdp_get_html, cdp_fetch_contacts_html
    CDP_AVAILABLE = True
except Exception:
    CDP_AVAILABLE = False


# === Виджет карточки товара ===
class ProductCard(QFrame):
    jsonRequested = Signal(dict)
    openInBrowser = Signal(str)
    supplierRequested = Signal(str)  # supplier URL

    def __init__(self, data: ProductData, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.data = data
        self.setObjectName("ProductCard")
        self.setFrameShape(QFrame.StyledPanel)
        self.setStyleSheet(
            "#ProductCard { border: 1px solid #e5e7eb; border-radius: 12px; }\n"
            "QGroupBox { font-weight: 600; border: 1px solid #f0f0f0; border-radius: 8px; margin-top: 12px; }\n"
            "QGroupBox::title { subcontrol-origin: margin; left: 10px; top: -6px; padding: 0 4px; background: #fff; }\n"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # Header: image + title / labels
        header = QHBoxLayout()
        self.img = QLabel(); self.img.setFixedSize(120, 120); header.addWidget(self.img)
        right = QVBoxLayout()
        self.title_lbl = QLabel(); self.title_lbl.setWordWrap(True); right.addWidget(self.title_lbl)
        self.cat_lbl = QLabel(); self.cat_lbl.setStyleSheet("color:#6b7280"); right.addWidget(self.cat_lbl)
        self.badges = QHBoxLayout(); self.badges.addStretch(1); right.addLayout(self.badges)
        btns = QHBoxLayout()
        self.info_btn = QPushButton("Инфо о товаре")
        self.supp_btn = QPushButton("Инфо о производителе")
        self.browser_btn = QPushButton("Открыть в браузере")
        self.json_btn = QPushButton("Скопировать JSON")
        self.info_btn.clicked.connect(self._on_info)
        self.supp_btn.clicked.connect(self._on_supplier)
        self.browser_btn.clicked.connect(lambda: self.openInBrowser.emit(self.data.product_url))
        self.json_btn.clicked.connect(self._copy_json)
        for b in (self.info_btn, self.supp_btn, self.browser_btn, self.json_btn):
            b.setCursor(Qt.PointingHandCursor); btns.addWidget(b)
        right.addLayout(btns)
        header.addLayout(right, 1)
        root.addLayout(header)

        # Gallery
        self.gallery_scroll = QScrollArea(); self.gallery_scroll.setWidgetResizable(True); root.addWidget(self.gallery_scroll)

        # Price block
        self.price_box = QGroupBox("Цена и наличие"); self.price_layout = QVBoxLayout(self.price_box); root.addWidget(self.price_box)

        # Variations
        self.var_box = QGroupBox("Вариации"); self.var_layout = QVBoxLayout(self.var_box); root.addWidget(self.var_box)

        # Specs with translate controls
        self.spec_box = QGroupBox("Спецификации"); spec_v = QVBoxLayout(self.spec_box)
        tools = QHBoxLayout()
        self.btn_tr_specs = QPushButton("Перевести (zh→ru)")
        self.btn_orig_specs = QPushButton("Оригинал")
        self.btn_tr_specs.clicked.connect(self._on_translate_specs)
        self.btn_orig_specs.clicked.connect(self._on_specs_original)
        for b in (self.btn_tr_specs, self.btn_orig_specs):
            b.setCursor(Qt.PointingHandCursor); tools.addWidget(b)
        tools.addStretch(1); spec_v.addLayout(tools)
        self.spec_grid = QGridLayout(); self.spec_grid.setColumnStretch(1, 1); spec_v.addLayout(self.spec_grid)
        root.addWidget(self.spec_box)

        # Packaging
        self.pack_box = QGroupBox("Упаковка"); self.pack_grid = QGridLayout(self.pack_box); root.addWidget(self.pack_box)

        # Supplier
        self.sup_box = QGroupBox("Поставщик"); self.sup_grid = QGridLayout(self.sup_box); root.addWidget(self.sup_box)

        # Logistics mini-calc
        log_box = QGroupBox("Мини-калькулятор логистики (RUB)"); l_l = QGridLayout(log_box)
        self.rate_inp = QLineEdit("13.0"); self.com_inp = QLineEdit("5"); self.inland_inp = QLineEdit("2")
        self.intl_inp = QLineEdit("280"); self.duty_inp = QLineEdit("0"); self.vat_inp = QLineEdit("20")
        self.result_lbl = QLabel("—")
        labels = ["Курс CNY→RUB","Комиссия, %","Китай, CNY/кг","Междунар., RUB/кг","Пошлина, %","НДС, %"]
        for i, w in enumerate([self.rate_inp,self.com_inp,self.inland_inp,self.intl_inp,self.duty_inp,self.vat_inp]):
            l_l.addWidget(QLabel(labels[i]), i, 0); l_l.addWidget(w, i, 1)
        calc_btn = QPushButton("Рассчитать себестоимость / шт"); calc_btn.clicked.connect(self._calc_cost)
        l_l.addWidget(calc_btn, 6, 0, 1, 2); l_l.addWidget(self.result_lbl, 7, 0, 1, 2); root.addWidget(log_box)

        self.set_data(data)

    # === public ===
    def set_data(self, data: ProductData):
        self._orig_specs = dict(data.specs or {})
        self.data = data
        # header
        self._set_image(self.img, self.data.main_image)
        self.title_lbl.setText(f"<b>{self._html_escape(self.data.title)}</b>")
        self.cat_lbl.setText(self._html_escape(self.data.category_path))
        self._refresh_badges()
        # gallery
        galw = QWidget(); gal = QHBoxLayout(galw); gal.setContentsMargins(6,6,6,6); gal.setSpacing(8)
        for url in (self.data.gallery or [])[:12]:
            ph = QLabel(); ph.setFixedSize(90,90); self._set_image(ph, url); gal.addWidget(ph)
        self.gallery_scroll.setWidget(galw); self.gallery_scroll.setFixedHeight(110 if self.data.gallery else 0)
        # price
        self._clear_layout(self.price_layout)
        if self.data.price_tiers:
            tbl = QTableWidget(len(self.data.price_tiers), 2); tbl.setHorizontalHeaderLabels(["От (шт)", "Цена, CNY"])
            tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
            for r, t in enumerate(self.data.price_tiers):
                tbl.setItem(r,0,QTableWidgetItem(str(t.min_qty))); tbl.setItem(r,1,QTableWidgetItem(f"{t.price_cny:.2f}"))
            self.price_layout.addWidget(tbl)
        else:
            self.price_layout.addWidget(QLabel(self._fmt_price_range(self.data)))
        # variations
        self._clear_layout(self.var_layout)
        if self.data.variations:
            
            # --- Таблица 1: Фото | Цвет | Размер | Цена | Остаток ---
            headers1 = ["Фото","Цвет","Размер","Цена","Остаток"]
            t1 = QTableWidget(len(self.data.variations), len(headers1)); t1.setHorizontalHeaderLabels(headers1)
            t1.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)

            for r, v in enumerate(self.data.variations):
                # фото
                lbl = QLabel(); lbl.setFixedSize(40,40)
                try:
                    self._set_image(lbl, getattr(v, "image", None) or "")
                except Exception:
                    pass
                t1.setCellWidget(r, 0, lbl)

                color = v.options.get("Цвет", v.options.get("颜色","-"))
                size  = v.options.get("Размер", v.options.get("尺码", v.options.get("尺寸","-")))
                t1.setItem(r,1,QTableWidgetItem(color))
                t1.setItem(r,2,QTableWidgetItem(size))
                t1.setItem(r,3,QTableWidgetItem(self._fmt_opt(v.price_cny)))
                t1.setItem(r,4,QTableWidgetItem(self._fmt_opt(v.stock)))

            self.var_layout.addWidget(t1)

            # --- Таблица 2: Габариты/объём/вес по вариациям ---
            def _num_from_specs(keys):
                import re as _re
                for k in keys:
                    val = (self.data.specs or {}).get(k)
                    if not val: continue
                    m = _re.search(r'([0-9]+(?:[.,][0-9]+)?)', str(val))
                    if m:
                        return float(m.group(1).replace(',', '.'))
                return None

            headers2 = ["Цвет","Размер","Длина, см","Ширина, см","Высота, см","Объём, см³","Вес, г"]
            t2 = QTableWidget(len(self.data.variations), len(headers2)); t2.setHorizontalHeaderLabels(headers2)
            t2.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)

            pk = self.data.packaging or Packaging()
            # приоритет — packaging.unit_* ; если нет — пытаться из specs
            length_cm = pk.unit_length_cm if pk.unit_length_cm is not None else _num_from_specs(["长","长度","鞋长","内长","鞋内长","鞋垫长","Length"])
            width_cm  = pk.unit_width_cm  if pk.unit_width_cm  is not None else _num_from_specs(["宽","宽度","鞋宽","Width"])
            height_cm = pk.unit_height_cm if pk.unit_height_cm is not None else _num_from_specs(["高","高度","鞋高","Height"])

            volume_cm3 = None
            if getattr(pk, "unit_volume_m3", None):
                try:
                    volume_cm3 = int(round(pk.unit_volume_m3 * 1_000_000))
                except Exception:
                    volume_cm3 = None
            elif all(x is not None for x in (length_cm, width_cm, height_cm)):
                try:
                    volume_cm3 = int(round(float(length_cm)*float(width_cm)*float(height_cm)))
                except Exception:
                    volume_cm3 = None

            weight_g = None
            if getattr(pk, "unit_weight_kg", None) is not None:
                try:
                    weight_g = int(round(pk.unit_weight_kg * 1000))
                except Exception:
                    weight_g = None

            for r, v in enumerate(self.data.variations):
                color = v.options.get("Цвет", v.options.get("颜色","-"))
                size  = v.options.get("Размер", v.options.get("尺码", v.options.get("尺寸","-")))
                t2.setItem(r,0,QTableWidgetItem(color))
                t2.setItem(r,1,QTableWidgetItem(size))
                t2.setItem(r,2,QTableWidgetItem(self._fmt_opt(length_cm)))
                t2.setItem(r,3,QTableWidgetItem(self._fmt_opt(width_cm)))
                t2.setItem(r,4,QTableWidgetItem(self._fmt_opt(height_cm)))
                t2.setItem(r,5,QTableWidgetItem(self._fmt_opt(volume_cm3)))
                t2.setItem(r,6,QTableWidgetItem(self._fmt_opt(weight_g)))

            self.var_layout.addWidget(t2)
        # specs
        self._clear_layout(self.spec_grid); row=0
        for k, val in list(self.data.specs.items())[:40]:
            self.spec_grid.addWidget(QLabel(f"<b>{self._html_escape(k)}</b>"), row, 0)
            self.spec_grid.addWidget(QLabel(self._html_escape(str(val))), row, 1); row+=1
        # packaging
        self._clear_layout(self.pack_grid); pk = self.data.packaging or Packaging()
        pack_pairs = [("Вес 1 шт, кг", self._fmt_opt(pk.unit_weight_kg)),
                      ("Объём 1 шт, м³", self._fmt_opt(pk.unit_volume_m3)),
                      ("Кол-во в коробке", self._fmt_opt(pk.carton_qty)),
                      ("Вес короба, кг", self._fmt_opt(pk.carton_weight_kg)),
                      ("Размер короба, см", self._fmt_opt(pk.carton_size_cm))]
        r=0
        for k,v in pack_pairs:
            self.pack_grid.addWidget(QLabel(k+":"), r, 0); self.pack_grid.addWidget(QLabel(v), r, 1); r+=1
        # supplier
        self._clear_layout(self.sup_grid)
        if self.data.supplier:
            s = self.data.supplier
            pairs=[("Рейтинг", self._fmt_opt(s.rating)),
                   ("Стаж", self._fmt_opt(s.years, suffix=" лет")),
                   ("Адрес", self._fmt_opt(s.address)),
                   ("Телефон", self._fmt_opt(getattr(s,'phone',None))),
                   ("Мобильный", self._fmt_opt(getattr(s,'mobile',None))),
                   ("Факс", self._fmt_opt(getattr(s,'fax',None))),
                   ("Контакт", self._fmt_opt(getattr(s,'contact_person', s.contact))),
                   ("Тип", self._fmt_opt(s.business_type)),
                   ("Верификация", "Да" if s.verified else "Нет" if s.verified is not None else "-"),
                   ("Сделки (90д)", self._fmt_opt(getattr(s,'recent_transactions', None)))]
            r=0
            for k,v in pairs:
                self.sup_grid.addWidget(QLabel(k+":"), r, 0); self.sup_grid.addWidget(QLabel(v), r, 1); r+=1

    # === events ===
    def _on_translate_specs(self):
        try:
            tr = translate_specs_zh_ru(self._orig_specs)
            self.data = replace(self.data, specs=tr)
            self.set_data(self.data)
        except Exception as e:
            QMessageBox.critical(self, "Перевод", str(e))

    def _on_specs_original(self):
        try:
            self.data = replace(self.data, specs=self._orig_specs)
            self.set_data(self.data)
        except Exception as e:
            QMessageBox.critical(self, "Перевод", str(e))

    def _on_info(self):
        QMessageBox.information(self, "Инфо", "Это карточка товара. Доп. действия можно повесить сюда.")

    def _on_supplier(self):
        if self.data.supplier and self.data.supplier.url:
            self.supplierRequested.emit(self.data.supplier.url)
            QDesktopServices.openUrl(QUrl(self.data.supplier.url))
        else:
            QMessageBox.information(self, "Поставщик", "URL поставщика не задан")

    def _copy_json(self):
        data_json = json.dumps(asdict(self.data), ensure_ascii=False, indent=2)
        QGuiApplication.clipboard().setText(data_json)
        QMessageBox.information(self, "Готово", "JSON скопирован в буфер обмена")
        self.jsonRequested.emit(asdict(self.data))

    def _calc_cost(self):
        try:
            base_cny = self.data.price_min_cny or (self.data.variations[0].price_cny if self.data.variations else None)
            if base_cny is None:
                self.result_lbl.setText("Нет цены для расчёта"); return
            rate = float(self.rate_inp.text()); com = float(self.com_inp.text())/100.0
            inland = float(self.inland_inp.text()); intl = float(self.intl_inp.text())
            duty = float(self.duty_inp.text())/100.0; vat = float(self.vat_inp.text())/100.0
            weight_kg = self.data.packaging.unit_weight_kg or 0.5
            purchase_rub = base_cny * rate
            with_commission = purchase_rub * (1 + com)
            inland_rub = inland * weight_kg * rate
            intl_rub = intl * weight_kg
            subtotal = with_commission + inland_rub + intl_rub
            with_duty = subtotal * (1 + duty)
            final = with_duty * (1 + vat)
            self.result_lbl.setText(f"Себестоимость ~ {final:,.0f} ₽ / шт".replace(",", " "))
        except Exception as e:
            self.result_lbl.setText(f"Ошибка расчёта: {e}")

    # === utils ===
    def _clear_layout(self, layout):
        while layout.count():
            it = layout.takeAt(0)
            if it.widget(): it.widget().deleteLater()

    def _pill(self, text: str) -> QLabel:
        w = QLabel(text); w.setStyleSheet("padding:4px 8px; background:#f3f4f6; border-radius:999px; font-size:12px;"); return w

    def _html_escape(self, s: str) -> str:
        return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def _fmt_opt(self, v, suffix: str = "") -> str:
        if v is None or v == "": return "-"
        try:
            if isinstance(v, float): return f"{v:.2f}{suffix}"
            return f"{v}{suffix}"
        except Exception: return str(v)

    def _fmt_price_range(self, data: ProductData) -> str:
        lo, hi = data.price_min_cny, data.price_max_cny
        if lo and hi:
            if abs(lo - hi) < 1e-6: return f"Цена: {lo:.2f} CNY"
            return f"Цена: {lo:.2f}–{hi:.2f} CNY"
        if lo: return f"Цена от {lo:.2f} CNY"
        if hi: return f"До {hi:.2f} CNY"
        return "Цена: —"

    def _refresh_badges(self):
        while self.badges.count():
            it = self.badges.takeAt(0)
            if it.widget(): it.widget().deleteLater()
        moq = self.data.moq or 0
        price_range = self._fmt_price_range(self.data)
        self.badges.addWidget(self._pill(f"MOQ: {moq}"))
        self.badges.addWidget(self._pill(price_range))
        self.badges.addWidget(self._pill(f"Отправка из: {self.data.ship_from or '-'}"))
        self.badges.addStretch(1)

    def _set_image(self, label: QLabel, url: str):
        try:
            if not url:
                label.clear(); return
            resp = requests.get(url, timeout=8)
            px = QPixmap()
            if px.loadFromData(resp.content):
                label.setPixmap(px.scaled(label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        except Exception:
            pass


# === Окно загрузчика (верхнее меню НЕ меняем по твоей просьбе) ===
class ProductLoader(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('PySide6 Product Card For Cargo Manager')
        root = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel('Ссылка:'))
        self.url_inp = QLineEdit(); self.url_inp.setPlaceholderText('https://detail.1688.com/offer/xxxxxxxx.html')
        row.addWidget(self.url_inp, 1)
        self.btn_fetch = QPushButton('Забрать (requests)')
        self.btn_cdp = QPushButton('Из Chrome 9222')
        self.btn_paste = QPushButton('Вставить HTML')
        for b in (self.btn_fetch, self.btn_cdp, self.btn_paste):
            b.setCursor(Qt.PointingHandCursor)
            row.addWidget(b)
        if not CDP_AVAILABLE:
            self.btn_cdp.setEnabled(False)
            self.btn_cdp.setToolTip('cdp_client.py не подключён — кнопка временно выключена')
        root.addLayout(row)

        self.status = QLabel('Готов'); self.status.setStyleSheet('color:#6b7280'); root.addWidget(self.status)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); root.addWidget(self.scroll, 1)

        empty = ProductData(product_url='', title='—', category_path='', main_image='', gallery=[])
        self.card = ProductCard(empty)
        wrap = QWidget(); wl = QVBoxLayout(wrap); wl.addWidget(self.card); wl.addItem(QSpacerItem(0,20,QSizePolicy.Minimum,QSizePolicy.Expanding))
        self.scroll.setWidget(wrap)

        # События
        self.btn_fetch.clicked.connect(self.load_via_requests)
        self.btn_cdp.clicked.connect(self.load_via_cdp)
        self.btn_paste.clicked.connect(self.load_via_paste)
        self.card.supplierRequested.connect(self.fetch_supplier_contacts)

    def _headers(self) -> Dict[str, str]:
        return {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8,ru;q=0.7',
        }

    def _update_card(self, html: str, url: str):
        data = parse_product_from_html(html, product_url=url)
        self.card.set_data(data)

    # === Загрузчики ===
    def load_via_requests(self):
        url = self.url_inp.text().strip()
        if not url:
            QMessageBox.warning(self, 'Нет ссылки', 'Вставь ссылку на товар 1688'); return
        self.status.setText('Качаю страницу…'); QApplication.processEvents()
        try:
            r = requests.get(url, headers=self._headers(), timeout=20); r.encoding = r.encoding or 'utf-8'
            self._update_card(r.text, url); self.status.setText('Готово ✅ (requests)')
        except Exception as e:
            self.status.setText('Ошибка'); QMessageBox.critical(self, 'Загрузка', str(e))

    def load_via_cdp(self):
        if not CDP_AVAILABLE:
            QMessageBox.information(self, 'CDP', 'cdp_client.py ещё не подключён'); return
        url = self.url_inp.text().strip()
        if not url:
            QMessageBox.warning(self, 'Нет ссылки', 'Вставь ссылку на товар 1688'); return
        try:
            self.status.setText('CDP: открываю страницу…'); QApplication.processEvents()
            ws_url = cdp_open_or_navigate(url)
            self.status.setText('CDP: получаю HTML…'); QApplication.processEvents()
            html = cdp_get_html(ws_url, wait_ms=1500)
            if not html: raise RuntimeError('Пустой HTML из CDP')
            self._update_card(html, url); self.status.setText('Готово ✅ (CDP 9222)')
        except Exception as e:
            self.status.setText('Ошибка'); QMessageBox.critical(self, 'CDP', str(e))

    def load_via_paste(self):
        try:
            html, ok = QInputDialog.getMultiLineText(self, 'Вставь HTML', 'Вставь исходник страницы:')
            if not ok or not html.strip(): return
            url = self.url_inp.text().strip() or 'https://detail.1688.com/offer/unknown.html'
            self._update_card(html, url); self.status.setText('Готово ✅ (вставка HTML)')
        except Exception as e:
            self.status.setText('Ошибка'); QMessageBox.critical(self, 'Вставка', str(e))

    # === Контакты поставщика (кнопка «Инфо о производителе») ===
    def fetch_supplier_contacts(self, supplier_url: str):
        if not supplier_url:
            QMessageBox.information(self, 'Поставщик', 'URL поставщика не задан'); return
        if not CDP_AVAILABLE:
            QMessageBox.information(self, 'CDP', 'cdp_client.py ещё не подключён — парсинг контактов недоступен'); return
        try:
            self.status.setText('CDP: открываю страницу поставщика…'); QApplication.processEvents()
            html = cdp_fetch_contacts_html(supplier_url)
            if not html:
                raise RuntimeError('Не получил HTML вкладки контактов')
            from parsers_1688 import parse_1688_supplier_contacts
            info = parse_1688_supplier_contacts(html)
            if not info:
                raise RuntimeError('Не нашёл блок контактов на странице')
            cur = self.card.data
            sup = cur.supplier or SupplierInfo(name='—', url=supplier_url)
            sup = replace(
                sup,
                address=info.get('address', sup.address),
                phone=info.get('phone', getattr(sup, 'phone', None)),
                mobile=info.get('mobile', getattr(sup, 'mobile', None)),
                fax=info.get('fax', getattr(sup, 'fax', None)),
                contact_person=info.get('contact_person', getattr(sup, 'contact_person', None)),
                name=info.get('company', sup.name)
            )
            self.card.set_data(replace(cur, supplier=sup))
            self.status.setText('Контакты поставщика обновлены ✅')
        except Exception as e:
            self.status.setText('Ошибка контактов'); QMessageBox.critical(self, 'Контакты', str(e))


if __name__ == '__main__':
    import sys
    app = QApplication(sys.argv)
    win = ProductLoader(); win.resize(1060, 860); win.show()
    if len(sys.argv) > 1:
        win.url_inp.setText(sys.argv[1]); win.load_via_requests()
    sys.exit(app.exec())
