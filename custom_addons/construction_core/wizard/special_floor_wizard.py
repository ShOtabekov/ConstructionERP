from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class ConstructionSpecialFloorWizard(models.TransientModel):
    """Особые этажи: заменить квартиры типового этажа на этажах
    floor_from…floor_to своей планировкой (пентхаус и т. п.).
    Недостающие этажи создаются (например, 10-й этаж над типовыми)."""

    _name = "construction.special.floor.wizard"
    _description = "Особые этажи"

    building_id = fields.Many2one(
        "construction.building", string="Блок", required=True,
        default=lambda self: self.env.context.get("default_building_id"),
    )
    name = fields.Char(string="Название", required=True, default="Пентхаус")
    floor_from = fields.Integer(string="С этажа", required=True)
    floor_to = fields.Integer(string="По этаж", required=True)
    price_per_sqm_usd = fields.Float(
        string="Цена за м²",
        help="Можно оставить пустой и задать позже через «Цены».",
    )
    line_ids = fields.One2many(
        "construction.special.floor.line", "wizard_id", string="Квартиры этажа",
    )
    info = fields.Char(compute="_compute_info")

    @api.onchange("building_id")
    def _onchange_building(self):
        if self.building_id and not self.floor_from:
            top = max(self._floors().mapped("number") or [0])
            self.floor_from = self.floor_to = top or 1

    @api.onchange("floor_from")
    def _onchange_floor_from(self):
        if self.floor_from and (not self.floor_to or self.floor_to < self.floor_from):
            self.floor_to = self.floor_from

    def _floors(self):
        return self.env["construction.floor"].search(
            [("building_id", "=", self.building_id.id)])

    def _units_in_range(self):
        return self.env["construction.apartment"].with_context(active_test=False).search([
            ("building_id", "=", self.building_id.id),
            ("floor_id.number", ">=", self.floor_from),
            ("floor_id.number", "<=", self.floor_to),
        ])

    @api.depends("building_id", "floor_from", "floor_to", "line_ids")
    def _compute_info(self):
        for wiz in self:
            if not (wiz.building_id and wiz.floor_from and wiz.floor_to):
                wiz.info = False
                continue
            existing = wiz._units_in_range()
            floors = wiz.floor_to - wiz.floor_from + 1
            wiz.info = _(
                "Этажей: %(floors)s. Сейчас на них квартир: %(old)s — будут заменены на %(new)s.",
                floors=floors, old=len(existing), new=len(wiz.line_ids) * floors,
            )

    # ------------------------------------------------------------------

    def _check_free(self, units):
        busy = units.filtered(lambda u: u.state != "free")
        if busy:
            raise UserError(_(
                "На этих этажах есть занятые квартиры: %s. Особые этажи можно задать "
                "только пока все квартиры на них свободны.",
                ", ".join(busy.mapped("number")[:10])))
        for model in ("construction.reservation", "construction.contract"):
            if model in self.env and "apartment_id" in self.env[model]._fields:
                if self.env[model].sudo().with_context(active_test=False).search_count(
                        [("apartment_id", "in", units.ids)]):
                    raise UserError(_(
                        "На квартиры этих этажей уже были брони или договоры — "
                        "заменить их нельзя."))

    def _next_through_number(self):
        numbers = self.env["construction.apartment"].with_context(active_test=False).search(
            [("building_id", "=", self.building_id.id)]).mapped("number")
        return max([int(n) for n in numbers if n and n.isdigit()] or [0])

    def action_apply(self):
        self.ensure_one()
        building = self.building_id
        if self.floor_from < 1 or self.floor_to < self.floor_from or self.floor_to > 99:
            raise ValidationError(_("Проверьте диапазон этажей."))
        if not self.line_ids:
            raise ValidationError(_("Добавьте хотя бы одну квартиру этажа."))
        for line in self.line_ids:
            if line.area_total <= 0 or (line.unit_type == "apartment" and line.rooms < 1):
                raise ValidationError(_("У каждой квартиры укажите комнаты и площадь."))

        units = self._units_in_range()
        self._check_free(units)
        old_layouts = units.mapped("layout_id").filtered("floor_plan_id")
        units.unlink()
        # особые планировки, которые остались без квартир, — убрать
        for plan in old_layouts.mapped("floor_plan_id"):
            if not plan.layout_ids.apartment_ids:
                plan.unlink()

        entrance = building.env["construction.entrance"].search(
            [("building_id", "=", building.id)], limit=1)
        if not entrance:
            entrance = self.env["construction.entrance"].create(
                {"name": "Подъезд 1", "code": "1", "building_id": building.id})
        floors = {f.number: f for f in self._floors()}
        missing = [n for n in range(self.floor_from, self.floor_to + 1) if n not in floors]
        for floor in self.env["construction.floor"].create(
                [{"number": n, "entrance_id": entrance.id} for n in missing]):
            floors[floor.number] = floor

        plan = self.env["construction.floor.plan"].create({
            "name": self.name,
            "building_id": building.id,
            "floor_from": self.floor_from,
            "floor_to": self.floor_to,
        })
        lines = self.line_ids.sorted("sequence")
        layouts = self.env["construction.unit.layout"].create([{
            "building_id": building.id,
            "floor_plan_id": plan.id,
            "sequence": index,
            "unit_type": line.unit_type,
            "rooms": line.rooms if line.unit_type == "apartment" else 0,
            "area_total": line.area_total,
        } for index, line in enumerate(lines, 1)])

        counter = self._next_through_number()
        values = []
        for number in range(self.floor_from, self.floor_to + 1):
            for layout in layouts:
                counter += 1
                values.append({
                    "floor_id": floors[number].id,
                    "unit_type": layout.unit_type,
                    "layout_id": layout.id,
                    "number": ("%d%02d" % (number, layout.sequence)
                               if building.numbering == "floor" else str(counter)),
                    "rooms": layout.rooms,
                    "area_total": layout.area_total,
                    "price_per_sqm_usd": self.price_per_sqm_usd,
                })
        self.env["construction.apartment"].create(values)
        return plan.action_open_plan_editor()


class ConstructionSpecialFloorLine(models.TransientModel):
    _name = "construction.special.floor.line"
    _description = "Особые этажи: квартира"
    _order = "sequence, id"

    wizard_id = fields.Many2one(
        "construction.special.floor.wizard", required=True, ondelete="cascade")
    sequence = fields.Integer(string="Позиция", default=1)
    unit_type = fields.Selection(
        [("apartment", "Квартира"), ("shop", "Магазин")],
        string="Тип", default="apartment", required=True)
    rooms = fields.Integer(string="Комнат", default=3)
    area_total = fields.Float(string="Площадь, м²", digits=(12, 2))
