"""Пакет данных ЖК: сборка в «мастерской» и установка у клиента."""
import base64
import hashlib
import uuid

from odoo import _, api, fields, models
from odoo.exceptions import UserError

PROJECT_FIELDS = [
    "name", "code", "location", "description", "sale_currency", "usd_tjs_rate",
    "seller_name_tj", "director_name", "director_short", "contract_city_tj",
    "object_address_tj", "seller_address_tj", "permit_text_tj", "completion_text_tj",
    "chief_accountant", "cashier_name", "termination_penalty_mode",
    "termination_penalty_value",
]
COMPANY_FIELDS = ["name", "vat", "phone", "email", "website", "street", "street2", "city", "zip"]


class ConstructionProjectPack(models.Model):
    _inherit = "construction.project"

    pack_uid = fields.Char(string="ID пакета", copy=False, index=True, readonly=True)
    pack_code = fields.Char(
        string="Код клиента", copy=False,
        help="Латиницей, например alim. Это имя канала пакета: pack-alim.",
    )
    pack_version = fields.Integer(string="Версия пакета", copy=False, readonly=True)
    pack_date = fields.Datetime(string="Пакет установлен", copy=False, readonly=True)
    pack_history_ids = fields.One2many(
        "construction.pack.history", "project_id", string="История пакетов")

    def action_pack_export(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Экспорт пакета ЖК"),
            "res_model": "construction.pack.export.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_project_id": self.id},
        }

    # ------------------------------------------------------------------
    # Сборка
    # ------------------------------------------------------------------
    def _pack_collect(self):
        """-> (pack dict, images {name: bytes})."""
        self.ensure_one()
        images = {}

        def img(value):
            if not value:
                return None
            raw = base64.b64decode(value)
            ext = "png" if raw[:4] == b"\x89PNG" else ("webp" if raw[8:12] == b"WEBP" else "jpg")
            name = "%s.%s" % (hashlib.sha1(raw).hexdigest(), ext)
            images[name] = raw
            return name

        project = self.with_context(bin_size=False, active_test=False)
        company = project.company_id or self.env.company
        if not project.pack_uid:
            self.pack_uid = str(uuid.uuid4())

        def layout_data(layout):
            return {
                "sequence": layout.sequence,
                "unit_type": layout.unit_type,
                "rooms": layout.rooms,
                "area_total": layout.area_total,
                "plan_x": layout.plan_x,
                "plan_y": layout.plan_y,
                "plan_polygon": layout.plan_polygon or None,
                "plan_image": img(layout.plan_image),
            }

        buildings = []
        Building = self.env["construction.building"].with_context(bin_size=False, active_test=False)
        for building in Building.search([("project_id", "=", self.id)], order="code, id"):
            entrances = self.env["construction.entrance"].with_context(active_test=False).search(
                [("building_id", "=", building.id)], order="sequence, id")
            floors = self.env["construction.floor"].search(
                [("building_id", "=", building.id)], order="number")
            typical = building.layout_ids.sorted("sequence")
            plans = self.env["construction.floor.plan"].with_context(bin_size=False).search(
                [("building_id", "=", building.id)], order="floor_from")
            apartments = self.env["construction.apartment"].with_context(active_test=False).search(
                [("building_id", "=", building.id)], order="floor_number, number")
            buildings.append({
                "code": building.code,
                "name": building.name,
                "address": building.address or None,
                "description": building.description or None,
                "numbering": building.numbering,
                "floor_plan_image": img(building.floor_plan_image),
                "entrances": [{"code": e.code or str(e.id), "name": e.name,
                               "sequence": e.sequence} for e in entrances],
                "floors": [{"entrance": f.entrance_id.code or str(f.entrance_id.id),
                            "number": f.number} for f in floors],
                "layouts": [layout_data(l) for l in typical],
                "floor_plans": [{
                    "name": p.name, "floor_from": p.floor_from, "floor_to": p.floor_to,
                    "image": img(p.image),
                    "layouts": [layout_data(l) for l in p.layout_ids.sorted("sequence")],
                } for p in plans],
                "apartments": [{
                    "number": a.number,
                    "floor": a.floor_id.number,
                    "entrance": a.entrance_id.code or str(a.entrance_id.id),
                    "unit_type": a.unit_type,
                    "rooms": a.rooms,
                    "area_total": a.area_total,
                    "area_living": a.area_living,
                    "price_per_sqm": a.price_per_sqm_usd,
                    "description": a.description or None,
                    "layout": ({
                        "plan": ("%s-%s" % (a.layout_id.floor_plan_id.floor_from,
                                            a.layout_id.floor_plan_id.floor_to)
                                 if a.layout_id.floor_plan_id else None),
                        "sequence": a.layout_id.sequence,
                    } if a.layout_id else None),
                } for a in apartments],
            })

        Template = self.env["construction.contract.template"].with_context(active_test=False)
        templates = [{
            "name": t.name, "kind": t.kind, "sequence": t.sequence,
            "font_size": t.font_size, "body": t.body or "", "active": t.active,
        } for t in Template.search([("project_id", "=", self.id)], order="sequence, id")]

        pack = {
            "uid": self.pack_uid,
            "company": dict({k: company[k] or None for k in COMPANY_FIELDS},
                            logo=img(company.with_context(bin_size=False).logo)),
            "project": dict({k: project[k] if project[k] is not False else None
                             for k in PROJECT_FIELDS if k in project._fields},
                            images=[{"name": i.name or None, "sequence": i.sequence,
                                     "image": img(i.image_1920)}
                                    for i in project.image_ids.sorted("sequence")]),
            "buildings": buildings,
            "templates": templates,
        }
        return pack, images

    # ------------------------------------------------------------------
    # Установка
    # ------------------------------------------------------------------
    @api.model
    def _pack_apply(self, info, pack, images, update_company=True, remove_missing=False,
                    force=False):
        """Создать/обновить ЖК из пакета. -> report dict.
        Проданные и забронированные квартиры не меняются."""
        report = {
            "created": [], "updated": [], "protected": [], "removed": [], "warnings": [],
            "counts": {"buildings_new": 0, "buildings_upd": 0, "units_new": 0,
                       "units_upd": 0, "units_kept": 0, "units_removed": 0,
                       "templates": 0},
        }
        counts = report["counts"]

        def img(name):
            if not name:
                return False
            raw = images.get(name)
            return base64.b64encode(raw) if raw else False

        def clean(vals):
            return {k: (v if v is not None else False) for k, v in vals.items()}

        Project = self.with_context(active_test=False)
        project = Project.search([("pack_uid", "=", pack["uid"])], limit=1)
        version = int(info["version"])
        if project and project.pack_version and version <= project.pack_version and not force:
            raise UserError(_(
                "У «%(name)s» уже установлена версия пакета %(cur)s, а в файле — %(new)s. "
                "Новее пакета нет.", name=project.name, cur=project.pack_version, new=version))

        pvals = {k: v for k, v in clean(pack["project"]).items()
                 if k in self._fields and k != "images"}
        has_sales = False
        if project:
            has_sales = bool(self.env["construction.apartment"].sudo().with_context(
                active_test=False).search_count([("project_id", "=", project.id),
                                                  ("state", "!=", "free")]))
            if has_sales and pvals.get("sale_currency") and pvals["sale_currency"] != project.sale_currency:
                report["warnings"].append(_(
                    "Валюта продаж в пакете другая, но в ЖК уже есть продажи — валюта не изменена."))
                pvals.pop("sale_currency")
            project.write(pvals)
        else:
            pvals.update(pack_uid=pack["uid"], company_id=self.env.company.id)
            project = self.create(pvals)
            report["created"].append(_("ЖК «%s»", project.name))
        project.pack_code = info["client"]

        if update_company and pack.get("company"):
            cvals = {k: v for k, v in clean(pack["company"]).items() if k in COMPANY_FIELDS and v}
            logo = img(pack["company"].get("logo"))
            if logo:
                cvals["logo"] = logo
            if cvals:
                self.env.company.sudo().write(cvals)

        # фото ЖК — заменяются целиком
        if pack["project"].get("images") is not None:
            project.image_ids.unlink()
            self.env["construction.project.image"].create([{
                "project_id": project.id, "name": i.get("name") or False,
                "sequence": i.get("sequence") or 10, "image_1920": img(i["image"]),
            } for i in pack["project"]["images"] if img(i["image"])])

        Apartment = self.env["construction.apartment"].with_context(active_test=False)
        Layout = self.env["construction.unit.layout"]
        busy_models = [m for m in ("construction.reservation", "construction.contract")
                       if m in self.env]

        def has_docs(apartments):
            ids = set()
            for model in busy_models:
                recs = self.env[model].sudo().with_context(active_test=False).search(
                    [("apartment_id", "in", apartments.ids)])
                ids |= set(recs.mapped("apartment_id").ids)
            return ids

        for bdata in pack["buildings"]:
            Building = self.env["construction.building"].with_context(active_test=False)
            building = Building.search([("project_id", "=", project.id),
                                        ("code", "=", bdata["code"])], limit=1)
            bvals = clean({
                "name": bdata["name"], "address": bdata.get("address"),
                "description": bdata.get("description"),
                "numbering": bdata.get("numbering") or "floor",
                "floor_plan_image": img(bdata.get("floor_plan_image")),
            })
            if building:
                building.write(bvals)
                counts["buildings_upd"] += 1
            else:
                building = Building.create(dict(bvals, project_id=project.id, code=bdata["code"]))
                counts["buildings_new"] += 1
                report["created"].append(_("Блок «%s»", building.name))

            # подъезды и этажи
            Entrance = self.env["construction.entrance"].with_context(active_test=False)
            entrances = {}
            for edata in bdata["entrances"]:
                ent = Entrance.search([("building_id", "=", building.id),
                                       ("code", "=", edata["code"])], limit=1)
                if not ent:
                    ent = Entrance.search([("building_id", "=", building.id)], limit=1) \
                        if len(bdata["entrances"]) == 1 else Entrance
                if ent:
                    ent.write({"name": edata["name"], "sequence": edata.get("sequence") or 1,
                               "code": edata["code"]})
                else:
                    ent = Entrance.create({"name": edata["name"], "code": edata["code"],
                                           "sequence": edata.get("sequence") or 1,
                                           "building_id": building.id})
                entrances[edata["code"]] = ent
            Floor = self.env["construction.floor"]
            floors = {}
            for f in Floor.search([("building_id", "=", building.id)]):
                floors[(f.entrance_id.id, f.number)] = f
            for fdata in bdata["floors"]:
                ent = entrances[fdata["entrance"]]
                key = (ent.id, fdata["number"])
                if key not in floors:
                    floors[key] = Floor.create({"number": fdata["number"], "entrance_id": ent.id})

            # планировки: типовой этаж и особые этажи
            def sync_layouts(items, floor_plan):
                existing = {l.sequence: l for l in Layout.search([
                    ("building_id", "=", building.id),
                    ("floor_plan_id", "=", floor_plan.id if floor_plan else False)])}
                result = {}
                for ldata in items:
                    vals = clean({
                        "unit_type": ldata["unit_type"], "rooms": ldata["rooms"],
                        "area_total": ldata["area_total"], "plan_x": ldata.get("plan_x") or 0,
                        "plan_y": ldata.get("plan_y") or 0,
                        "plan_polygon": ldata.get("plan_polygon"),
                        "plan_image": img(ldata.get("plan_image")),
                    })
                    layout = existing.pop(ldata["sequence"], None)
                    if layout:
                        layout.write(vals)
                    else:
                        layout = Layout.create(dict(vals, building_id=building.id,
                                                    sequence=ldata["sequence"],
                                                    floor_plan_id=floor_plan.id if floor_plan else False))
                    result[ldata["sequence"]] = layout
                for layout in existing.values():
                    if not layout.apartment_ids:
                        layout.unlink()
                return result

            layouts = {None: sync_layouts(bdata["layouts"], None)}
            FloorPlan = self.env["construction.floor.plan"]
            for pdata in bdata.get("floor_plans", []):
                plan = FloorPlan.search([("building_id", "=", building.id),
                                         ("floor_from", "=", pdata["floor_from"]),
                                         ("floor_to", "=", pdata["floor_to"])], limit=1)
                pvals = {"name": pdata["name"], "image": img(pdata.get("image"))}
                if plan:
                    plan.write(pvals)
                else:
                    plan = FloorPlan.create(dict(pvals, building_id=building.id,
                                                 floor_from=pdata["floor_from"],
                                                 floor_to=pdata["floor_to"]))
                layouts["%s-%s" % (pdata["floor_from"], pdata["floor_to"])] = \
                    sync_layouts(pdata["layouts"], plan)

            # квартиры
            current = {a.number: a for a in Apartment.search([("building_id", "=", building.id)])}
            docs = has_docs(Apartment.browse([a.id for a in current.values()]))
            new_vals = []
            for adata in bdata["apartments"]:
                ent = entrances[adata["entrance"]]
                floor = floors[(ent.id, adata["floor"])]
                lref = adata.get("layout")
                layout = layouts.get(lref["plan"], {}).get(lref["sequence"]) if lref else None
                vals = clean({
                    "floor_id": floor.id, "unit_type": adata["unit_type"],
                    "rooms": adata["rooms"], "area_total": adata["area_total"],
                    "area_living": adata.get("area_living") or 0,
                    "price_per_sqm_usd": adata.get("price_per_sqm") or 0,
                    "description": adata.get("description"),
                    "layout_id": layout.id if layout else False,
                })
                apt = current.pop(adata["number"], None)
                if not apt:
                    new_vals.append(dict(vals, number=adata["number"]))
                    continue
                free = apt.state == "free" and apt.id not in docs
                if free:
                    changed = {k: v for k, v in vals.items()
                               if (apt[k].id if hasattr(apt[k], "id") else apt[k]) != v}
                    if changed:
                        apt.write(changed)
                        counts["units_upd"] += 1
                else:
                    # проданная / забронированная: только привязка к плану
                    if apt.layout_id.id != vals["layout_id"]:
                        apt.write({"layout_id": vals["layout_id"]})
                    diff = [label for key, label in (("area_total", _("площадь")),
                                                     ("rooms", _("комнаты")),
                                                     ("price_per_sqm_usd", _("цена")))
                            if apt[key] != vals[key]]
                    counts["units_kept"] += 1
                    if diff:
                        report["protected"].append(_(
                            "%(name)s — продана/забронирована, не изменена (%(what)s)",
                            name=apt.name, what=", ".join(diff)))
            if new_vals:
                Apartment.create(new_vals)
                counts["units_new"] += len(new_vals)
            for apt in current.values():
                if remove_missing and apt.state == "free" and apt.id not in docs:
                    report["removed"].append(apt.name)
                    apt.unlink()
                    counts["units_removed"] += 1
                else:
                    report["warnings"].append(_(
                        "%s — есть в программе, но нет в пакете (оставлена)", apt.name))

        # шаблоны договоров
        Template = self.env["construction.contract.template"].with_context(active_test=False)
        for tdata in pack.get("templates", []):
            tpl = Template.search([("project_id", "=", project.id), ("kind", "=", tdata["kind"]),
                                   ("name", "=", tdata["name"])], limit=1)
            tvals = {"body": tdata["body"], "sequence": tdata.get("sequence") or 10,
                     "font_size": tdata.get("font_size") or 11,
                     "active": tdata.get("active", True)}
            if tpl:
                tpl.write(tvals)
            else:
                Template.create(dict(tvals, name=tdata["name"], kind=tdata["kind"],
                                     project_id=project.id))
            counts["templates"] += 1

        project.write({"pack_version": version, "pack_date": fields.Datetime.now()})
        report["project_id"] = project.id
        report["project_name"] = project.name
        return report


class ConstructionPackHistory(models.Model):
    _name = "construction.pack.history"
    _description = "История пакетов ЖК"
    _order = "date desc, id desc"

    project_id = fields.Many2one("construction.project", required=True, ondelete="cascade")
    direction = fields.Selection([("export", "Выгружен"), ("import", "Установлен")],
                                 string="Действие", required=True)
    version = fields.Integer(string="Версия")
    date = fields.Datetime(string="Когда", default=fields.Datetime.now)
    user_id = fields.Many2one("res.users", string="Кто", default=lambda self: self.env.user)
    notes = fields.Text(string="Что изменилось")
    summary = fields.Text(string="Итог")
