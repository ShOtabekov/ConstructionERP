"""Данные для 3D-вида ЖК: этажи, квартиры, их контуры в метрах."""
import base64
import io
import json
import math

from odoo import api, models


def _aspect(image_b64):
    """Отношение высоты плана к ширине (по картинке плана)."""
    if not image_b64:
        return None
    try:
        from PIL import Image
        with Image.open(io.BytesIO(base64.b64decode(image_b64))) as im:
            w, h = im.size
        return h / w if w else None
    except Exception:
        return None


def _strips(units, width, depth):
    """Без контуров: квартиры полосами вдоль двух фасадов, по площади."""
    n = len(units)
    front = units[: (n + 1) // 2]
    back = units[(n + 1) // 2:][::-1]
    out = {}
    for row, y0, y1 in ((front, depth * 0.55, depth), (back, 0.0, depth * 0.45)):
        total = sum(max(u["area"], 1.0) for u in row) or 1.0
        x = 0.0
        for u in row:
            w = width * max(u["area"], 1.0) / total
            out[u["id"]] = [[x, y0], [x + w, y0], [x + w, y1], [x, y1]]
            x += w
    return out


class ConstructionProject3D(models.Model):
    _inherit = "construction.project"

    @api.model
    def get_3d_data(self, project_id=False):
        Building = self.env["construction.building"]
        domain = [("project_id", "=", int(project_id))] if project_id else []
        buildings = Building.search(domain, order="project_id, code, id")
        Apartment = self.env["construction.apartment"]
        result = []
        aspect_cache = {}
        for building in buildings:
            apartments = Apartment.search([("building_id", "=", building.id)])
            if not apartments:
                continue
            by_floor = {}
            for apt in apartments:
                by_floor.setdefault(apt.floor_id.number, []).append(apt)
            floors = []
            # габарит блока — по самому большому (типовому) этажу и плану блока
            if ("building", building.id) not in aspect_cache:
                aspect_cache[("building", building.id)] = _aspect(building.floor_plan_image) or 0.5
            aspect = min(max(aspect_cache[("building", building.id)], 0.25), 1.6)
            max_area = max(sum(a.area_total or 0 for a in u) for u in by_floor.values()) or 300.0
            width = math.sqrt(max_area / 0.8 / aspect)
            depth = width * aspect
            for number in sorted(by_floor):
                units = sorted(by_floor[number], key=lambda a: (a.layout_id.sequence or 0, a.number))
                info = [{"id": a.id, "area": a.area_total or 0} for a in units]
                polys = None
                if all(a.layout_id.plan_polygon for a in units):
                    polys = {}
                    for a in units:
                        try:
                            pts = json.loads(a.layout_id.plan_polygon)
                            polys[a.id] = [[p[0] / 100 * width, p[1] / 100 * depth] for p in pts]
                        except (ValueError, TypeError, IndexError):
                            polys = None
                            break
                if polys is None:
                    polys = _strips(info, width, depth)
                floors.append({
                    "number": number,
                    "width": round(width, 2),
                    "depth": round(depth, 2),
                    "units": [{
                        "id": a.id,
                        "number": a.number,
                        "name": a.name,
                        "state": a.state,
                        "type": a.unit_type,
                        "rooms": a.rooms,
                        "area": a.area_total,
                        "poly": [[round(x, 3), round(y, 3)] for x, y in polys[a.id]],
                    } for a in units],
                })
            result.append({"id": building.id, "name": building.name, "floors": floors})
        projects = self.search([])
        return {
            "buildings": result,
            "projects": [{"id": p.id, "name": p.name} for p in projects],
        }
