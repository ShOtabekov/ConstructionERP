import base64

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..tools import client_pack as cp


class _PreviewRollback(Exception):
    pass


def _report_html(report, info, preview):
    c = report["counts"]
    head = (_("Так изменится программа после установки пакета:") if preview
            else _("Пакет установлен."))
    rows = [
        (_("Блоки: новые / обновлены"), "%s / %s" % (c["buildings_new"], c["buildings_upd"])),
        (_("Квартиры и магазины: новые"), c["units_new"]),
        (_("Свободные квартиры: обновлены"), c["units_upd"]),
        (_("Проданные и забронированные: не тронуты"), c["units_kept"]),
        (_("Удалены (свободные, которых нет в пакете)"), c["units_removed"]),
        (_("Шаблоны договоров"), c["templates"]),
    ]
    table = Markup("").join(
        Markup("<tr><td>%s</td><td class='text-end'><b>%s</b></td></tr>") % (a, b)
        for a, b in rows)
    html = Markup(
        "<p><b>%s</b> %s — версия %s от %s</p>"
        "<p>%s</p><table class='table table-sm' style='max-width:560px'>%s</table>"
    ) % (escape(info.get("project") or ""), escape(info.get("client")),
         info.get("version"), info.get("date"), head, table)
    if info.get("notes"):
        html += Markup("<p><b>%s</b><br/>%s</p>") % (
            _("Что нового:"), Markup("<br/>").join(escape(n) for n in info["notes"].split("\n")))

    def block(title, items, css):
        if not items:
            return Markup("")
        lis = Markup("").join(Markup("<li>%s</li>") % escape(i) for i in items[:60])
        more = Markup("<li>… ещё %s</li>") % (len(items) - 60) if len(items) > 60 else Markup("")
        return Markup("<div class='alert %s'><b>%s</b><ul class='mb-0'>%s%s</ul></div>") % (
            css, title, lis, more)

    html += block(_("Не изменены, потому что уже проданы или забронированы:"),
                  report["protected"], "alert-warning")
    html += block(_("Обратите внимание:"), report["warnings"], "alert-info")
    html += block(_("Будут удалены:") if preview else _("Удалены:"),
                  report["removed"], "alert-danger")
    return html


class ConstructionPackExportWizard(models.TransientModel):
    _name = "construction.pack.export.wizard"
    _description = "Экспорт пакета ЖК"

    project_id = fields.Many2one("construction.project", string="ЖК", required=True)
    pack_code = fields.Char(string="Код клиента", required=True,
                            help="Латиницей: alim, rahmoniyon. Один код — один клиент.")
    next_version = fields.Integer(string="Версия пакета", compute="_compute_next_version")
    notes = fields.Text(string="Что изменилось",
                        help="Каждый пункт с новой строки — клиент увидит это перед установкой.")
    key_path = fields.Char(string="Секретный ключ",
                           default=lambda self: cp.find_private_key() or cp.DEFAULT_KEY)
    state = fields.Selection([("start", "start"), ("done", "done")], default="start")
    package = fields.Binary(string="Пакет", attachment=False, readonly=True)
    package_name = fields.Char()
    info_file = fields.Binary(string="Описание для интернета", attachment=False, readonly=True)
    info_name = fields.Char()
    result_html = fields.Html(sanitize=False, readonly=True)

    @api.onchange("project_id")
    def _onchange_project(self):
        if self.project_id and not self.pack_code:
            self.pack_code = self.project_id.pack_code

    @api.depends("project_id")
    def _compute_next_version(self):
        for wiz in self:
            wiz.next_version = (wiz.project_id.pack_version or 0) + 1

    def action_build(self):
        self.ensure_one()
        if not self.env.user.has_group("base.group_system"):
            raise UserError(_("Пакеты выпускает только администратор Actually_team."))
        code = (self.pack_code or "").strip().lower()
        if not cp.CODE_RE.match(code):
            raise UserError(_("Код клиента — латинские буквы, цифры, «-» или «_», например alim."))
        other = self.env["construction.project"].search(
            [("pack_code", "=", code), ("id", "!=", self.project_id.id)], limit=1)
        if other:
            raise UserError(_("Код «%(code)s» уже у ЖК «%(name)s».", code=code, name=other.name))
        key = cp.find_private_key(self.key_path)
        if not key:
            raise UserError(_(
                "Не найден секретный ключ. Укажите путь к private_key.txt "
                "(обычно C:\\Users\\<пользователь>\\StroyERP-keys\\private_key.txt). "
                "Пакеты выпускаются только на компьютере Actually_team."))
        project = self.project_id
        version = (project.pack_version or 0) + 1
        project.pack_code = code
        pack, images = project._pack_collect()
        data, info = cp.build_package(pack, images, code, version, self.notes, key)
        json_url, zip_url = cp.channel_urls(code)
        online = dict(info, url=zip_url)
        import json
        project.write({"pack_version": version})
        self.env["construction.pack.history"].create({
            "project_id": project.id, "direction": "export", "version": version,
            "notes": self.notes or False,
            "summary": _("Блоков: %(b)s, квартир и магазинов: %(u)s, шаблонов: %(t)s, картинок: %(i)s",
                         b=len(pack["buildings"]),
                         u=sum(len(b["apartments"]) for b in pack["buildings"]),
                         t=len(pack["templates"]), i=len(images)),
        })
        self.write({
            "state": "done",
            "package": base64.b64encode(data),
            "package_name": "StroyERP-pack-%s.zip" % code,
            "info_file": base64.b64encode(json.dumps(online, ensure_ascii=False, indent=1).encode()),
            "info_name": "pack-%s.json" % code,
            "result_html": Markup(
                "<p>Пакет <b>%s</b>, версия <b>%s</b> готов (%s КБ).</p>"
                "<p><b>С флешки:</b> скачайте <code>StroyERP-pack-%s.zip</code> и у клиента откройте "
                "«Обновление программы → Пакет данных ЖК → Из файла».</p>"
                "<p><b>Через интернет:</b> на GitHub в <code>stroyerp-updates</code> откройте выпуск "
                "с тегом <code>pack-%s</code> (первый раз — создайте его), удалите старые файлы и "
                "загрузите оба: <code>StroyERP-pack-%s.zip</code> и <code>pack-%s.json</code>. "
                "Отметьте его как <i>Pre-release</i>, чтобы он не стал «последней версией программы».</p>"
            ) % (code, version, len(data) // 1024, code, code, code, code),
        })
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id,
                "view_mode": "form", "target": "new"}


class ConstructionPackImportWizard(models.TransientModel):
    _name = "construction.pack.import.wizard"
    _description = "Установка пакета ЖК"

    source = fields.Selection([("file", "Из файла"), ("online", "Через интернет")],
                              string="Откуда", default="file", required=True)
    package = fields.Binary(string="Файл пакета (.zip)", attachment=False)
    package_name = fields.Char()
    client_code = fields.Char(
        string="Код клиента",
        default=lambda self: self.env["construction.project"].search(
            [("pack_code", "!=", False)], limit=1).pack_code)
    update_company = fields.Boolean(string="Обновить реквизиты компании", default=True)
    remove_missing = fields.Boolean(
        string="Удалить свободные квартиры, которых нет в пакете", default=False)
    force = fields.Boolean(string="Установить, даже если версия не новее")
    state = fields.Selection([("start", "start"), ("preview", "preview"), ("done", "done")],
                             default="start")
    result_html = fields.Html(sanitize=False, readonly=True)
    project_id = fields.Many2one("construction.project", readonly=True)

    def _check_rights(self):
        user = self.env.user
        if not (user.has_group("base.group_system")
                or user.has_group("construction_core.group_construction_admin")):
            raise UserError(_("Устанавливать пакеты может администратор или директор."))

    def _reopen(self):
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id,
                "view_mode": "form", "target": "new"}

    def _read(self):
        if not self.package:
            raise UserError(_("Выберите файл пакета."))
        try:
            return cp.read_package(base64.b64decode(self.package))
        except ValueError as e:
            raise UserError(str(e))

    def _run(self, preview):
        info, pack, images = self._read()
        Project = self.env["construction.project"].sudo()
        kwargs = dict(update_company=self.update_company, remove_missing=self.remove_missing,
                      force=self.force)
        if preview:
            report = None
            try:
                with self.env.cr.savepoint():
                    report = Project._pack_apply(info, pack, images, **kwargs)
                    raise _PreviewRollback()
            except _PreviewRollback:
                pass
            self.env.invalidate_all()
            return info, report
        return info, Project._pack_apply(info, pack, images, **kwargs)

    def action_download(self):
        self.ensure_one()
        self._check_rights()
        code = (self.client_code or "").strip().lower()
        if not cp.CODE_RE.match(code):
            raise UserError(_("Укажите код клиента (его даёт Actually_team), например alim."))
        try:
            info = cp.fetch_info(code)
        except LookupError as e:
            raise UserError(str(e))
        except Exception as e:
            raise UserError(_("Не удалось связаться с сервером пакетов. Проверьте интернет.\n%s", e))
        project = self.env["construction.project"].sudo().search(
            [("pack_uid", "=", info.get("uid"))], limit=1)
        if project and project.pack_version >= int(info["version"]) and not self.force:
            raise UserError(_("Установлена последняя версия пакета (%s). Новее нет.",
                              project.pack_version))
        try:
            data = cp.download(info["url"])
        except Exception as e:
            raise UserError(_("Не удалось скачать пакет.\n%s", e))
        self.write({"package": base64.b64encode(data),
                    "package_name": "StroyERP-pack-%s.zip" % code})
        return self.action_check()

    def action_check(self):
        self.ensure_one()
        self._check_rights()
        info, report = self._run(preview=True)
        self.write({"state": "preview", "result_html": _report_html(report, info, True)})
        return self._reopen()

    def action_apply(self):
        self.ensure_one()
        self._check_rights()
        info, report = self._run(preview=False)
        project = self.env["construction.project"].browse(report["project_id"])
        html = _report_html(report, info, False)
        self.env["construction.pack.history"].sudo().create({
            "project_id": project.id, "direction": "import", "version": int(info["version"]),
            "notes": info.get("notes") or False,
            "summary": "; ".join("%s: %s" % kv for kv in report["counts"].items()),
        })
        self.write({"state": "done", "result_html": html, "project_id": project.id})
        return self._reopen()

    def action_open_project(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "construction.project",
                "res_id": self.project_id.id, "view_mode": "form", "target": "current"}
