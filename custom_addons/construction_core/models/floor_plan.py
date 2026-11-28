from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ConstructionFloorPlan(models.Model):
    """Особые этажи блока: своя планировка для диапазона этажей
    (пентхаус, двухуровневые квартиры, технический этаж и т. п.).

    Квартиры типового этажа — планировки блока без floor_plan_id;
    квартиры особых этажей — планировки с этим floor_plan_id.
    """

    _name = "construction.floor.plan"
    _description = "Особые этажи"
    _order = "building_id, floor_from, id"

    name = fields.Char(string="Название", required=True, default="Пентхаус")
    building_id = fields.Many2one(
        "construction.building", string="Блок", required=True,
        ondelete="cascade", index=True,
    )
    floor_from = fields.Integer(string="С этажа", required=True)
    floor_to = fields.Integer(string="По этаж", required=True)
    image = fields.Image(string="План этажа", max_width=2400, max_height=2400)
    layout_ids = fields.One2many(
        "construction.unit.layout", "floor_plan_id", string="Квартиры этажа",
    )
    floors_label = fields.Char(compute="_compute_floors_label")

    @api.depends("floor_from", "floor_to")
    def _compute_floors_label(self):
        for plan in self:
            if plan.floor_from == plan.floor_to:
                plan.floors_label = _("%s этаж", plan.floor_from)
            else:
                plan.floors_label = _("%(a)s–%(b)s этажи", a=plan.floor_from, b=plan.floor_to)

    @api.constrains("floor_from", "floor_to", "building_id")
    def _check_floors(self):
        for plan in self:
            if plan.floor_from < 1 or plan.floor_to < plan.floor_from:
                raise ValidationError(_("Проверьте диапазон этажей."))
            other = self.search([
                ("building_id", "=", plan.building_id.id),
                ("id", "!=", plan.id),
                ("floor_from", "<=", plan.floor_to),
                ("floor_to", ">=", plan.floor_from),
            ], limit=1)
            if other:
                raise ValidationError(_(
                    "Этажи %(floors)s уже заняты особой планировкой «%(name)s».",
                    floors=other.floors_label, name=other.name))

    def action_open_plan_editor(self):
        self.ensure_one()
        action = self.building_id.action_open_plan_editor()
        action["params"]["floor_plan_id"] = self.id
        return action
