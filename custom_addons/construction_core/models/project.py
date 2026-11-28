from odoo import api, models, fields
from odoo.exceptions import ValidationError

from ..tools.money import from_base, to_base


class ConstructionProject(models.Model):
    _name = "construction.project"
    _description = "Construction Project"
    _order = "name"

    name = fields.Char(
        string="Project Name",
        required=True
    )

    code = fields.Char(
        string="Project Code",
        required=True,
        copy=False
    )

    location = fields.Char(
        string="Location"
    )

    description = fields.Text(
        string="Description"
    )

    start_date = fields.Date(
        string="Start Date"
    )

    end_date = fields.Date(
        string="End Date"
    )

    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("in_progress", "In Progress"),
            ("completed", "Completed"),
            ("cancelled", "Cancelled"),
        ],
        string="Status",
        default="draft",
        required=True
    )

    company_id = fields.Many2one(
        "res.company",
        string="Company",
        default=lambda self: self.env.company,
        required=True
    )

    usd_tjs_rate = fields.Float(
        string="USD/TJS Exchange Rate",
        digits=(12, 6),
        help="One rate for the whole complex: TJS for 1 USD. "
             "Used to show TJS prices. Reservations and contracts "
             "fix the rate at the moment of confirmation.",
    )

    sale_currency = fields.Selection(
        [("usd", "Доллар США (USD)"), ("tjs", "Сомони (TJS)")],
        string="Валюта продаж",
        default="usd",
        required=True,
        help="В этой валюте ведутся цены, договоры, графики, долги и отчёты ЖК. "
             "Оплату можно принять и в другой валюте — по курсу.",
    )
    sale_currency_id = fields.Many2one(
        "res.currency", string="Валюта", compute="_compute_sale_currency_id",
    )
    sale_rate = fields.Float(
        string="Сомони за единицу валюты продаж",
        compute="_compute_sale_rate", store=True, digits=(12, 6),
        help="Для ЖК в долларах — курс USD/TJS, для ЖК в сомони — 1.",
    )

    rate_date = fields.Date(
        string="Rate Date",
        help="Date the exchange rate was last updated.",
    )

    @api.depends("sale_currency")
    def _compute_sale_currency_id(self):
        usd = self.env.ref("base.USD")
        tjs = self.env.ref("base.TJS")
        for project in self:
            project.sale_currency_id = tjs if project.sale_currency == "tjs" else usd

    @api.depends("sale_currency", "usd_tjs_rate")
    def _compute_sale_rate(self):
        for project in self:
            project.sale_rate = 1.0 if project.sale_currency == "tjs" else project.usd_tjs_rate

    # --- деньги в валюте продаж ЖК ------------------------------------
    def _to_base(self, amount, currency, rate=None):
        """Сумма в валюте currency ('usd'/'tjs') -> в валюте продаж ЖК.
        rate — курс USD/TJS, по умолчанию курс ЖК."""
        self.ensure_one()
        return to_base(self.sale_currency or "usd", amount, currency, rate or self.usd_tjs_rate)

    def _from_base(self, amount, currency, rate=None):
        """Сумма в валюте продаж ЖК -> в валюте currency ('usd'/'tjs')."""
        self.ensure_one()
        return from_base(self.sale_currency or "usd", amount, currency, rate or self.usd_tjs_rate)

    def _fmt_money(self, amount, digits=2):
        """$ 24 440.00 или 500 100.00 сом."""
        text = ("{:,.%df}" % digits).format(amount or 0.0).replace(",", " ")
        if self and self[:1].sale_currency == "tjs":
            return "%s сом." % text
        return "$ %s" % text

    def _currency_label(self):
        return "сомони" if self[:1].sale_currency == "tjs" else "USD"

    @api.constrains("usd_tjs_rate")
    def _check_usd_tjs_rate(self):
        for project in self:
            if project.usd_tjs_rate < 0:
                raise ValidationError(
                    "USD/TJS exchange rate cannot be negative."
                )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("usd_tjs_rate") and not vals.get("rate_date"):
                vals["rate_date"] = fields.Date.context_today(self)
        return super().create(vals_list)

    def write(self, vals):
        if "sale_currency" in vals:
            for project in self:
                if project.sale_currency != vals["sale_currency"] and self.env[
                        "construction.apartment"].sudo().with_context(active_test=False).search_count(
                        [("project_id", "=", project.id), ("state", "!=", "free")]):
                    raise ValidationError(
                        "Валюту продаж нельзя менять, когда в ЖК уже есть брони или продажи.")
        if "usd_tjs_rate" in vals and "rate_date" not in vals:
            vals["rate_date"] = fields.Date.context_today(self)
        return super().write(vals)

    _code_company_unique = models.Constraint(
        "UNIQUE(code, company_id)",
        "Project code must be unique per company!",
    )

