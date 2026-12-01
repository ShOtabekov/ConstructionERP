/** @odoo-module **/

import { Component, onMounted, onWillStart, onWillUnmount, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const BUNDLE = "/construction_core/static/lib/construction3d/viewer.bundle.js";
// динамический импорт ES-модуля мимо сборщика ассетов Odoo
const importModule = new Function("url", "return import(url)");

const STATES = [
    ["free", "Свободна"],
    ["reserved", "Бронь"],
    ["sold", "Продана"],
    ["blocked", "Заблокирована"],
];

export class Construction3DView extends Component {
    static template = "construction_core.View3D";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.canvasRef = useRef("canvas");
        const params = this.props.action?.params || {};
        this.states = STATES;
        this.state = useState({
            loading: true,
            error: null,
            projects: [],
            project: params.project_id || "",
            buildings: [],
            building: "",
            maxFloor: 0,
            topFloor: 0,
            hidden: {},
            card: null,
            hover: null,
            hoverX: 0,
            hoverY: 0,
        });
        this.viewer = null;
        onWillStart(() => this.loadData());
        onMounted(() => this.mountViewer());
        onWillUnmount(() => this.viewer && this.viewer.dispose());
    }

    async loadData() {
        try {
            const data = await this.orm.call("construction.project", "get_3d_data",
                [this.state.project ? Number(this.state.project) : false]);
            this.data = data;
            this.state.projects = data.projects;
            this.state.buildings = data.buildings.map((b) => ({ id: b.id, name: b.name }));
            const top = Math.max(0, ...data.buildings.flatMap((b) => b.floors.map((f) => f.number)));
            this.state.topFloor = top;
            this.state.maxFloor = top;
            if (!data.buildings.length) {
                this.state.error = "В ЖК пока нет блоков с квартирами.";
            }
        } catch (e) {
            this.state.error = e.data?.message || String(e);
        } finally {
            this.state.loading = false;
        }
    }

    async mountViewer() {
        if (this.viewer) {
            this.viewer.dispose();
            this.viewer = null;
        }
        if (!this.data || !this.data.buildings.length || !this.canvasRef.el) {
            return;
        }
        try {
            const mod = await importModule(BUNDLE);
            this.viewer = mod.createViewer(this.canvasRef.el, this.data, {
                onSelect: (unit) => this.select(unit),
                onHover: (unit, ev) => {
                    this.state.hover = unit;
                    if (unit && ev) {
                        const r = this.canvasRef.el.getBoundingClientRect();
                        this.state.hoverX = ev.clientX - r.left + 14;
                        this.state.hoverY = ev.clientY - r.top + 14;
                    }
                },
            });
            this.applyFilter();
        } catch (e) {
            this.state.error = "Не удалось запустить 3D: " + (e.message || e)
                + ". Нужен браузер с поддержкой WebGL.";
        }
    }

    stateLabel(code) {
        const found = STATES.find((s) => s[0] === code);
        return found ? found[1] : code;
    }

    applyFilter() {
        if (!this.viewer) {
            return;
        }
        const states = STATES.map((s) => s[0]).filter((s) => !this.state.hidden[s]);
        this.viewer.setFilter({
            building: this.state.building ? Number(this.state.building) : null,
            states: states.length === STATES.length ? null : states,
            maxFloor: this.state.maxFloor < this.state.topFloor ? this.state.maxFloor : null,
        });
    }

    async onProjectChange(ev) {
        this.state.project = ev.target.value;
        this.state.building = "";
        this.state.card = null;
        this.state.loading = true;
        await this.loadData();
        await this.mountViewer();
    }

    setBuilding(id) {
        this.state.building = id;
        this.applyFilter();
    }

    toggleState(code) {
        this.state.hidden[code] = !this.state.hidden[code];
        this.applyFilter();
    }

    onFloorRange(ev) {
        this.state.maxFloor = Number(ev.target.value);
        this.applyFilter();
    }

    async select(unit) {
        if (!unit) {
            this.state.card = null;
            return;
        }
        const card = await this.orm.call("construction.apartment", "chessboard_card", [[unit.id]]);
        this.state.card = card;
    }

    async runAction(method) {
        const card = this.state.card;
        if (!card) {
            return;
        }
        const result = await this.orm.call("construction.apartment", method, [[card.id]]);
        if (result && typeof result === "object" && result.type) {
            await this.action.doAction(result, {
                onClose: async () => {
                    await this.refreshUnit(card.id);
                },
            });
            return;
        }
        await this.refreshUnit(card.id);
    }

    async refreshUnit(id) {
        const card = await this.orm.call("construction.apartment", "chessboard_card", [[id]]);
        this.state.card = card;
        this.viewer && this.viewer.updateState(id, card.state);
        this.applyFilter();
    }

    actionClass(a) {
        return {
            primary: "btn btn-primary",
            success: "btn btn-success",
            secondary: "btn btn-outline-secondary",
            danger: "btn btn-outline-danger",
            link: "btn btn-link",
        }[a.style] || "btn btn-outline-secondary";
    }

    money(v, cur) {
        const text = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(v || 0);
        return cur === "$" ? `$ ${text}` : `${text} ${cur || ""}`;
    }

    resetView() {
        this.viewer && this.viewer.resetView();
    }

    openApartment() {
        if (!this.state.card) {
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "construction.apartment",
            res_id: this.state.card.id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openChessboard() {
        this.action.doAction("construction_core.action_construction_apartment_chessboard");
    }
}

registry.category("actions").add("construction_3d_view", Construction3DView);
