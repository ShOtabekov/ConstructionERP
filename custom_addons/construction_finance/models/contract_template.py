"""Шаблоны договоров и приложений по ЖК.

Текст шаблона — обычный документ (можно таблицей в две колонки RU | TJ)
с полями вида {{номер_договора}}. При печати поля заменяются данными
договора. У каждого застройщика — свой текст, без программиста.
"""
import base64
import re

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .print_docs import money, ru_date, tj_date

FIELD_RE = re.compile(r"\{\{\s*([\w]+)\s*\}\}", re.UNICODE)

# (ключ, описание) — показывается в форме шаблона как подсказка
TEMPLATE_FIELDS = [
    ("номер_договора", "Номер договора"),
    ("дата_договора", "Дата договора: 16.03.2026"),
    ("дата_ru", "Дата прописью: «16» марта 2026 г."),
    ("дата_tj", "Дата по-таджикски: «16» марти соли 2026"),
    ("клиент", "ФИО покупателя"),
    ("паспорт_серия", "Паспорт: серия"),
    ("паспорт_номер", "Паспорт: номер"),
    ("паспорт", "Паспорт: серия и номер вместе"),
    ("паспорт_кем_выдан", "Паспорт: кем выдан"),
    ("паспорт_дата", "Паспорт: дата выдачи"),
    ("адрес_клиента", "Место жительства покупателя"),
    ("телефон_клиента", "Телефон покупателя"),
    ("жк", "Название ЖК"),
    ("адрес_жк", "Адрес ЖК"),
    ("блок", "Блок"),
    ("этаж", "Этаж"),
    ("номер_квартиры", "Номер квартиры / магазина"),
    ("помещение", "Полное название: Блок А 06 этаж квартира 03"),
    ("комнат", "Количество комнат"),
    ("площадь", "Площадь по договору, м²"),
    ("цена_м2", "Цена за м²"),
    ("сумма", "Сумма договора"),
    ("сумма_прописью", "Сумма прописью (рус.)"),
    ("сумма_прописью_tj", "Сумма прописью (тадж.)"),
    ("валюта", "Валюта: сомони / долларов США"),
    ("первый_взнос", "Первый взнос"),
    ("остаток", "Сумма после первого взноса"),
    ("курс", "Курс USD/TJS по договору"),
    ("компания", "Название продавца"),
    ("директор", "Руководитель (Фамилия И.О.)"),
    ("график", "Таблица графика платежей"),
]


class ConstructionContractTemplate(models.Model):
    _name = "construction.contract.template"
    _description = "Шаблон договора"
    _order = "sequence, id"

    name = fields.Char(string="Название", required=True)
    kind = fields.Selection(
        [("contract", "Договор"), ("annex", "Приложение")],
        string="Вид", required=True, default="contract",
    )
    project_id = fields.Many2one(
        "construction.project", string="ЖК",
        help="Пусто — шаблон для всех ЖК.",
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    font_size = fields.Integer(string="Размер шрифта", default=11)
    body = fields.Html(
        string="Текст", sanitize_style=True,
        help="Поля в двойных фигурных скобках, например {{номер_договора}}, "
             "при печати заменяются данными договора.",
    )
    import_file = fields.Binary(string="Загрузить из файла (.html)", attachment=False)
    import_filename = fields.Char()
    fields_help = fields.Html(compute="_compute_fields_help", sanitize=False)

    def _compute_fields_help(self):
        rows = Markup("").join(
            Markup("<tr><td><code>{{%s}}</code></td><td>%s</td></tr>") % (key, label)
            for key, label in TEMPLATE_FIELDS
        )
        html = Markup(
            "<table class='table table-sm'><thead><tr><th>Поле</th><th>Что подставится</th>"
            "</tr></thead><tbody>%s</tbody></table>"
        ) % rows
        for template in self:
            template.fields_help = html

    @api.onchange("import_file")
    def _onchange_import_file(self):
        if not self.import_file:
            return
        raw = base64.b64decode(self.import_file)
        for encoding in ("utf-8-sig", "cp1251"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise UserError(_("Не удалось прочитать файл."))
        match = re.search(r"<body[^>]*>(.*)</body>", text, re.S | re.I)
        self.body = match.group(1) if match else text
        self.import_file = False

    @api.model
    def _find(self, project, kind):
        """Шаблон этого ЖК, иначе общий (без ЖК)."""
        own = self.search([("kind", "=", kind), ("project_id", "=", project.id)], limit=1) \
            if project else self.browse()
        return own or self.search([("kind", "=", kind), ("project_id", "=", False)], limit=1)


class ConstructionContractPrintTemplate(models.Model):
    _inherit = "construction.contract"

    has_contract_template = fields.Boolean(compute="_compute_has_templates")
    has_annex_template = fields.Boolean(compute="_compute_has_templates")

    def _compute_has_templates(self):
        Template = self.env["construction.contract.template"]
        for contract in self:
            contract.has_contract_template = bool(Template._find(contract.project_id, "contract"))
            contract.has_annex_template = bool(Template._find(contract.project_id, "annex"))

    # ------------------------------------------------------------------

    def _template_values(self):
        self.ensure_one()
        partner = self.partner_id
        apt = self.apartment_id
        project = self.project_id
        tjs = project.sale_currency == "tjs"
        code = "TJS" if tjs else "USD"
        plan = self.payment_plan_id
        deposit = plan.deposit_usd if plan else 0.0
        passport = " ".join(p for p in (partner.passport_series, partner.passport_number) if p)
        return {
            "номер_договора": self.number_print or self.name or "",
            "дата_договора": self.contract_date.strftime("%d.%m.%Y") if self.contract_date else "",
            "дата_ru": ru_date(self.contract_date),
            "дата_tj": tj_date(self.contract_date),
            "клиент": partner.name or "",
            "паспорт_серия": partner.passport_series or "",
            "паспорт_номер": partner.passport_number or "",
            "паспорт": passport,
            "паспорт_кем_выдан": partner.passport_issued_by or "",
            "паспорт_дата": (partner.passport_issue_date.strftime("%d.%m.%Y")
                             if partner.passport_issue_date else ""),
            "адрес_клиента": partner.residence or partner.contact_address_inline or "",
            "телефон_клиента": partner.phone or "",
            "жк": project.name or "",
            "адрес_жк": project.location or "",
            "блок": apt.building_id.name or "",
            "этаж": str(apt.floor_id.number or ""),
            "номер_квартиры": apt.number or "",
            "помещение": apt.name or "",
            "комнат": str(apt.rooms or ""),
            "площадь": money(self.area_total),
            "цена_м2": money(self.contract_price_per_sqm),
            "сумма": money(self.price_usd),
            "сумма_прописью": self._amount_words(self.price_usd, code),
            "сумма_прописью_tj": self._tj_money_words(self.price_usd, code),
            "валюта": "сомони" if tjs else "долларов США",
            "первый_взнос": money(deposit),
            "остаток": money(self.price_usd - deposit),
            "курс": "%g" % (self.exchange_rate or 0.0),
            "компания": (project.company_id or self.env.company).name or "",
            "директор": project.director_short or "",
        }

    def _schedule_table(self):
        self.ensure_one()
        plan = self.payment_plan_id
        if not plan:
            return Markup("")
        cur = "сом." if self.project_id.sale_currency == "tjs" else "$"
        cell = "border:1px solid #000;padding:2px 6px"
        lines = plan.schedule_ids.sorted(lambda l: (l.due_date, l.id))
        rows = Markup("").join(
            Markup("<tr><td style='%s;text-align:center'>%s</td><td style='%s'>%s</td>"
                   "<td style='%s;text-align:right'>%s %s</td></tr>")
            % (cell, i, cell, line.due_date.strftime("%d.%m.%Y"), cell, money(line.amount_usd), cur)
            for i, line in enumerate(lines, 1)
        )
        return Markup(
            "<table style='width:100%%;border-collapse:collapse'>"
            "<thead><tr><th style='%s;width:8%%'>№</th><th style='%s'>Срок / Мӯҳлат</th>"
            "<th style='%s;text-align:right'>Сумма / Маблағ</th></tr></thead>"
            "<tbody>%s</tbody><tfoot><tr><th colspan='2' style='%s'>Итого / Ҳамагӣ</th>"
            "<th style='%s;text-align:right'>%s %s</th></tr></tfoot></table>"
        ) % (cell, cell, cell, rows, cell, cell, money(sum(lines.mapped("amount_usd"))), cur)

    def _render_contract_template(self, kind):
        """HTML шаблона с подставленными полями (для печатной формы)."""
        self.ensure_one()
        template = self.env["construction.contract.template"]._find(self.project_id, kind)
        if not template:
            return Markup("")
        values = self._template_values()
        schedule = self._schedule_table()

        def repl(match):
            key = match.group(1)
            if key == "график":
                return str(schedule)
            if key in values:
                return str(escape(values[key]))
            return match.group(0)

        return Markup(FIELD_RE.sub(repl, str(template.body or "")))

    def _template_font_size(self, kind):
        template = self.env["construction.contract.template"]._find(self.project_id, kind)
        return template.font_size or 11

    def action_print_template_contract(self):
        if not self.env["construction.contract.template"]._find(self.project_id, "contract"):
            raise UserError(_("Для этого ЖК нет шаблона договора. Добавьте его: Продажи → Шаблоны договоров."))
        return self.env.ref("construction_finance.action_report_contract_template").report_action(self)

    def action_print_template_annex(self):
        if not self.env["construction.contract.template"]._find(self.project_id, "annex"):
            raise UserError(_("Для этого ЖК нет шаблона приложения."))
        return self.env.ref("construction_finance.action_report_annex_template").report_action(self)
