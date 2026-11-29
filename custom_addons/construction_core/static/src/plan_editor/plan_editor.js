/** @odoo-module **/

import { Component, onWillStart, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { loadPDFJSAssets } from "@web/core/utils/pdfjs";

// Наибольшая сторона сохраняемой картинки (как max_width/max_height полей)
const FLOOR_MAX_SIDE = 2400;
const UNIT_MAX_SIDE = 1600;

const clamp = (v) => Math.min(100, Math.max(0, Math.round(v * 100) / 100));

function loadImage(src) {
    return new Promise((resolve, reject) => {
        const img = new Image();
        img.onload = () => resolve(img);
        img.onerror = () => reject(new Error("Не удалось открыть картинку"));
        img.src = src;
    });
}

function readAsDataURL(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
    });
}

/**
 * Редактор плана этажа блока: загрузка плана (JPG/PNG/PDF, с обрезкой),
 * расстановка квартир типового этажа кликом и перетаскиванием,
 * планировки отдельных квартир.
 */
export class PlanEditor extends Component {
    static template = "construction_core.PlanEditor";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");

        this.planRef = useRef("plan");
        this.cropRef = useRef("crop");
        this.fileRef = useRef("file");

        const params = this.props.action?.params || {};
        const context = this.props.action?.context || {};
        this.buildingId = params.building_id || context.active_id || false;
        this.startVariant = params.floor_plan_id || 0;

        this.state = useState({
            loading: true,
            error: null,
            building: null,
            variants: [],
            variantId: 0,
            layouts: [],
            selectedId: null,
            dirty: {},
            saving: false,
            closeArmed: false,
            upload: null,
            imageVersion: 1,
            copySources: [],
            copyOpen: false,
            mode: "point",      // "point" — метка, "contour" — обвод квартиры
            draft: [],          // точки контура, который сейчас рисуется
        });
        this.drag = null;
        this.cropDrag = null;
        this.pdf = null;

        onWillStart(() => this.load());
    }

    // ------------------------------------------------------------------
    // Данные
    // ------------------------------------------------------------------

    async load() {
        if (!this.buildingId) {
            this.state.error = "Откройте редактор из карточки блока (кнопка «Расставить квартиры на плане»).";
            this.state.loading = false;
            return;
        }
        try {
            await this.loadBuilding();
            await this.loadVariants();
            this.state.copySources = await this.orm.call(
                "construction.building", "plan_copy_sources", [[this.buildingId]]);
            if (this.state.variants.some((v) => v.id === this.startVariant)) {
                this.state.variantId = this.startVariant;
            }
            const layouts = await this.orm.searchRead(
                "construction.unit.layout",
                [["building_id", "=", this.buildingId]],
                ["sequence", "name", "unit_type", "rooms", "area_total",
                 "plan_x", "plan_y", "plan_image", "apartment_count", "floor_plan_id",
                 "plan_polygon"],
                { order: "sequence, id", context: { bin_size: true } },
            );
            this.state.layouts = layouts.map((l) => ({
                id: l.id,
                sequence: l.sequence,
                name: l.name,
                x: l.plan_x || 0,
                y: l.plan_y || 0,
                hasPlan: Boolean(l.plan_image),
                count: l.apartment_count,
                variantId: l.floor_plan_id ? l.floor_plan_id[0] : 0,
                polygon: this.parsePolygon(l.plan_polygon),
            }));
            this.selectFirstOfVariant();
        } catch (error) {
            this.state.error = error.data?.message || error.message || String(error);
        } finally {
            this.state.loading = false;
        }
    }

    async loadBuilding() {
        const [building] = await this.orm.read(
            "construction.building",
            [this.buildingId],
            ["name", "project_id", "write_date", "floor_plan_image"],
            { context: { bin_size: true } },
        );
        if (!building) {
            throw new Error("Блок не найден");
        }
        this.state.building = building;
    }

    async loadVariants() {
        const plans = await this.orm.searchRead(
            "construction.floor.plan",
            [["building_id", "=", this.buildingId]],
            ["name", "floors_label", "image", "write_date"],
            { order: "floor_from, id", context: { bin_size: true } },
        );
        const b = this.state.building;
        this.state.variants = [
            {
                id: 0,
                label: "Типовой этаж",
                url: b.floor_plan_image
                    ? `/web/image/construction.building/${b.id}/floor_plan_image?unique=${encodeURIComponent(b.write_date)}`
                    : "",
            },
            ...plans.map((p) => ({
                id: p.id,
                label: `${p.name} · ${p.floors_label}`,
                url: p.image
                    ? `/web/image/construction.floor.plan/${p.id}/image?unique=${encodeURIComponent(p.write_date)}`
                    : "",
            })),
        ];
    }

    get variant() {
        return this.state.variants.find((v) => v.id === this.state.variantId) || this.state.variants[0];
    }

    get planUrl() {
        return this.variant ? this.variant.url : "";
    }

    get visibleLayouts() {
        return this.state.layouts.filter((l) => l.variantId === this.state.variantId);
    }

    selectFirstOfVariant() {
        const list = this.visibleLayouts;
        const first = list.find((l) => !this.isPlaced(l)) || list[0];
        this.state.selectedId = first ? first.id : null;
    }

    switchVariant(variant) {
        this.state.variantId = variant.id;
        this.selectFirstOfVariant();
    }

    // ------------------------------------------------------------------
    // Список квартир
    // ------------------------------------------------------------------

    get selected() {
        return this.state.layouts.find((l) => l.id === this.state.selectedId) || null;
    }

    get placedCount() {
        return this.visibleLayouts.filter((l) => this.isPlaced(l)).length;
    }

    get dirtyCount() {
        return Object.keys(this.state.dirty).length;
    }

    isPlaced(layout) {
        return Boolean(layout.x || layout.y);
    }

    unitPlanUrl(layout) {
        return `/web/image/construction.unit.layout/${layout.id}/plan_image?unique=${this.state.imageVersion}`;
    }

    select(layout) {
        if (this.state.selectedId !== layout.id) {
            this.state.draft = [];
        }
        this.state.selectedId = layout.id;
    }

    selectNextUnplaced(after) {
        const list = this.visibleLayouts;
        const start = list.findIndex((l) => l.id === after.id);
        for (let i = 1; i <= list.length; i++) {
            const candidate = list[(start + i) % list.length];
            if (!this.isPlaced(candidate)) {
                this.state.selectedId = candidate.id;
                return;
            }
        }
    }

    setPosition(layout, x, y) {
        layout.x = x;
        layout.y = y;
        this.state.dirty[layout.id] = true;
        this.state.closeArmed = false;
    }

    parsePolygon(text) {
        try {
            const pts = JSON.parse(text || "[]");
            return Array.isArray(pts) && pts.length >= 3 ? pts : [];
        } catch {
            return [];
        }
    }

    points(list) {
        return list.map((p) => `${p[0]},${p[1]}`).join(" ");
    }

    setMode(mode) {
        this.state.mode = mode;
        this.state.draft = [];
    }

    finishContour() {
        const layout = this.selected;
        if (!layout || this.state.draft.length < 3) {
            this.notification.add("Отметьте хотя бы 3 угла квартиры.", { type: "warning" });
            return;
        }
        const pts = this.state.draft.map((p) => [p[0], p[1]]);
        layout.polygon = pts;
        // метка — в центре контура (для списка «на плане» и старых карточек)
        const cx = pts.reduce((s, p) => s + p[0], 0) / pts.length;
        const cy = pts.reduce((s, p) => s + p[1], 0) / pts.length;
        layout.x = clamp(cx);
        layout.y = clamp(cy);
        this.state.dirty[layout.id] = true;
        this.state.closeArmed = false;
        this.state.draft = [];
        const next = this.visibleLayouts.find((l) => !l.polygon.length && l.id !== layout.id);
        if (next) {
            this.state.selectedId = next.id;
        }
    }

    undoPoint() {
        this.state.draft.pop();
    }

    clearContour(layout) {
        layout.polygon = [];
        this.state.dirty[layout.id] = true;
        this.state.draft = [];
    }

    removeMarker(layout) {
        layout.polygon = [];
        this.setPosition(layout, 0, 0);
        this.state.selectedId = layout.id;
    }

    // ------------------------------------------------------------------
    // План: клик и перетаскивание
    // ------------------------------------------------------------------

    pointToPercent(ev, el) {
        const rect = el.getBoundingClientRect();
        return {
            x: clamp(((ev.clientX - rect.left) / rect.width) * 100),
            y: clamp(((ev.clientY - rect.top) / rect.height) * 100),
        };
    }

    onPlanClick(ev) {
        if (this.suppressClick) {
            this.suppressClick = false;
            return;
        }
        const layout = this.selected;
        if (!layout) {
            this.notification.add("Выберите квартиру в списке справа.", { type: "warning" });
            return;
        }
        const { x, y } = this.pointToPercent(ev, this.planRef.el);
        if (this.state.mode === "contour") {
            const draft = this.state.draft;
            // клик рядом с первой точкой — замкнуть контур
            if (draft.length >= 3 && Math.abs(draft[0][0] - x) < 1.2 && Math.abs(draft[0][1] - y) < 1.2) {
                this.finishContour();
                return;
            }
            draft.push([x, y]);
            return;
        }
        const wasPlaced = this.isPlaced(layout);
        this.setPosition(layout, x, y);
        if (!wasPlaced) {
            this.selectNextUnplaced(layout);
        }
    }

    onMarkerDown(ev, layout) {
        ev.stopPropagation();
        ev.preventDefault();
        this.state.selectedId = layout.id;
        this.drag = { id: layout.id, moved: false };
        this.planRef.el.setPointerCapture?.(ev.pointerId);
    }

    onPlanMove(ev) {
        if (!this.drag) {
            return;
        }
        const layout = this.state.layouts.find((l) => l.id === this.drag.id);
        if (!layout) {
            return;
        }
        const { x, y } = this.pointToPercent(ev, this.planRef.el);
        this.drag.moved = true;
        this.setPosition(layout, x, y);
    }

    onPlanUp() {
        if (this.drag) {
            this.suppressClick = true;
            this.drag = null;
        }
    }

    // ------------------------------------------------------------------
    // Сохранение и выход
    // ------------------------------------------------------------------

    async save() {
        const ids = Object.keys(this.state.dirty).map(Number);
        if (!ids.length) {
            return true;
        }
        this.state.saving = true;
        try {
            for (const id of ids) {
                const layout = this.state.layouts.find((l) => l.id === id);
                if (layout) {
                    await this.orm.write("construction.unit.layout", [id], {
                        plan_x: layout.x,
                        plan_y: layout.y,
                        plan_polygon: layout.polygon.length ? JSON.stringify(layout.polygon) : false,
                    });
                }
            }
            this.state.dirty = {};
            this.notification.add("Расстановка сохранена.", { type: "success" });
            return true;
        } catch (error) {
            this.notification.add(error.data?.message || String(error), { type: "danger" });
            return false;
        } finally {
            this.state.saving = false;
        }
    }

    async saveAndClose() {
        if (await this.save()) {
            this.close(true);
        }
    }

    close(force = false) {
        if (!force && this.dirtyCount && !this.state.closeArmed) {
            this.state.closeArmed = true;
            return;
        }
        if (this.buildingId) {
            this.action.doAction({
                type: "ir.actions.act_window",
                res_model: "construction.building",
                res_id: this.buildingId,
                views: [[false, "form"]],
                target: "current",
            }, { clearBreadcrumbs: false });
        } else {
            this.action.restore?.();
        }
    }

    // ------------------------------------------------------------------
    // Загрузка картинки плана (JPG/PNG/PDF) с обрезкой
    // ------------------------------------------------------------------

    pickFile(target) {
        // target: "floor" или id планировки квартиры
        this.uploadTarget = target;
        const input = this.fileRef.el;
        input.value = "";
        input.click();
    }

    async onFileChosen(ev) {
        const file = ev.target.files && ev.target.files[0];
        if (!file) {
            return;
        }
        const target = this.uploadTarget;
        const isPdf = file.type === "application/pdf" || /\.pdf$/i.test(file.name);
        this.pdf = null;
        try {
            if (isPdf) {
                await loadPDFJSAssets();
                const pdfjs = globalThis.pdfjsLib;
                pdfjs.GlobalWorkerOptions.workerSrc = "/web/static/lib/pdfjs/build/pdf.worker.js";
                this.pdf = await pdfjs.getDocument({ data: await file.arrayBuffer() }).promise;
                this.state.upload = {
                    target, name: file.name, pages: this.pdf.numPages, page: 1,
                    src: "", crop: null, rendering: true,
                };
                await this.renderPdfPage(1);
            } else if (file.type.startsWith("image/")) {
                this.state.upload = {
                    target, name: file.name, pages: 0, page: 0,
                    src: await readAsDataURL(file), crop: null, rendering: false,
                };
            } else {
                this.notification.add("Нужен файл JPG, PNG или PDF.", { type: "warning" });
            }
        } catch (error) {
            this.state.upload = null;
            this.notification.add("Не удалось открыть файл: " + (error.message || error), { type: "danger" });
        }
    }

    async renderPdfPage(number) {
        const upload = this.state.upload;
        if (!this.pdf || !upload) {
            return;
        }
        const page = Math.min(Math.max(1, number), upload.pages);
        upload.rendering = true;
        upload.page = page;
        upload.crop = null;
        const pdfPage = await this.pdf.getPage(page);
        const base = pdfPage.getViewport({ scale: 1 });
        const scale = Math.min(FLOOR_MAX_SIDE / Math.max(base.width, base.height), 4);
        const viewport = pdfPage.getViewport({ scale });
        const canvas = document.createElement("canvas");
        canvas.width = Math.round(viewport.width);
        canvas.height = Math.round(viewport.height);
        const ctx = canvas.getContext("2d");
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        await pdfPage.render({ canvasContext: ctx, viewport }).promise;
        if (this.state.upload === upload) {
            upload.src = canvas.toDataURL("image/jpeg", 0.92);
            upload.rendering = false;
        }
    }

    onCropDown(ev) {
        ev.preventDefault();
        const { x, y } = this.pointToPercent(ev, this.cropRef.el);
        this.cropDrag = { x, y };
        this.state.upload.crop = { x, y, w: 0, h: 0 };
        this.cropRef.el.setPointerCapture?.(ev.pointerId);
    }

    onCropMove(ev) {
        if (!this.cropDrag) {
            return;
        }
        const { x, y } = this.pointToPercent(ev, this.cropRef.el);
        const start = this.cropDrag;
        this.state.upload.crop = {
            x: Math.min(start.x, x),
            y: Math.min(start.y, y),
            w: Math.abs(x - start.x),
            h: Math.abs(y - start.y),
        };
    }

    onCropUp() {
        this.cropDrag = null;
        const crop = this.state.upload?.crop;
        if (crop && (crop.w < 2 || crop.h < 2)) {
            this.state.upload.crop = null;
        }
    }

    cancelUpload() {
        this.state.upload = null;
        this.pdf = null;
    }

    async buildImage(upload, maxSide) {
        const img = await loadImage(upload.src);
        const crop = upload.crop || { x: 0, y: 0, w: 100, h: 100 };
        const sx = (crop.x / 100) * img.naturalWidth;
        const sy = (crop.y / 100) * img.naturalHeight;
        const sw = (crop.w / 100) * img.naturalWidth;
        const sh = (crop.h / 100) * img.naturalHeight;
        const scale = Math.min(1, maxSide / Math.max(sw, sh));
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(sw * scale));
        canvas.height = Math.max(1, Math.round(sh * scale));
        const ctx = canvas.getContext("2d");
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(img, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
        return canvas.toDataURL("image/jpeg", 0.9).split(",")[1];
    }

    async applyUpload() {
        const upload = this.state.upload;
        if (!upload || !upload.src) {
            return;
        }
        this.state.saving = true;
        try {
            if (upload.target === "floor") {
                const data = await this.buildImage(upload, FLOOR_MAX_SIDE);
                if (this.state.variantId) {
                    await this.orm.write("construction.floor.plan", [this.state.variantId], {
                        image: data,
                    });
                } else {
                    await this.orm.write("construction.building", [this.buildingId], {
                        floor_plan_image: data,
                    });
                    await this.loadBuilding();
                }
                await this.loadVariants();
                this.notification.add(
                    this.placedCount
                        ? "План этажа заменён. Проверьте, что метки квартир стоят на своих местах."
                        : "План этажа загружен. Выберите квартиру справа и кликните по её месту на плане.",
                    { type: "success" },
                );
            } else {
                const data = await this.buildImage(upload, UNIT_MAX_SIDE);
                await this.orm.write("construction.unit.layout", [upload.target], {
                    plan_image: data,
                });
                const layout = this.state.layouts.find((l) => l.id === upload.target);
                if (layout) {
                    layout.hasPlan = true;
                }
                this.state.imageVersion++;
                this.notification.add("Планировка квартиры сохранена.", { type: "success" });
            }
            this.state.upload = null;
            this.pdf = null;
        } catch (error) {
            this.notification.add(error.data?.message || String(error), { type: "danger" });
        } finally {
            this.state.saving = false;
        }
    }

    async copyFrom(source) {
        this.state.copyOpen = false;
        const count = await this.orm.call(
            "construction.building", "copy_plan_from", [[this.buildingId], source.id]);
        this.state.dirty = {};
        this.state.loading = true;
        await this.load();
        this.state.imageVersion++;
        this.notification.add(
            `План скопирован из «${source.name}»: квартир расставлено ${count}.`,
            { type: "success" });
    }

    async removeUnitPlan(layout) {
        await this.orm.write("construction.unit.layout", [layout.id], { plan_image: false });
        layout.hasPlan = false;
    }
}

registry.category("actions").add("construction_plan_editor", PlanEditor);
