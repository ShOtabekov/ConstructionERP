"""Валюта продаж ЖК: USD или сомони.

Поля *_usd в моделях хранят суммы в валюте продаж ЖК (имена исторические).
exchange_rate документов — всегда курс USD/TJS (сомони за 1 доллар).
"""


def cur_code(currency):
    """res.currency -> 'usd' / 'tjs'."""
    return "tjs" if currency and currency.name == "TJS" else "usd"


def to_base(base, amount, currency, rate):
    """Сумма в валюте currency ('usd'/'tjs') -> в валюте продаж base."""
    if currency == base:
        return amount
    if not rate or rate <= 0:
        return 0.0
    return amount / rate if base == "usd" else amount * rate


def from_base(base, amount, currency, rate):
    """Сумма в валюте продаж base -> в валюте currency."""
    if currency == base:
        return amount
    if not rate or rate <= 0:
        return 0.0
    return amount * rate if base == "usd" else amount / rate
