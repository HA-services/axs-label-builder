/** @odoo-module **/

import { Component, markup, onWillStart, onWillUnmount, proxy, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const MM = 96 / 25.4; // screen pixels per millimetre at 100 %
const TEXT_KINDS = ["field", "text", "price", "address", "date"];
const CONTENT_PROPS = [
    "kind", "field_path", "text", "prefix", "suffix", "price_type", "show_currency", "barcode_type",
    "barcode_text", "hide_if_empty", "width", "height",
];

export class AxbLabelDesigner extends Component {
    static template = "axs_label_builder.Designer";
    props = useProps();

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.notification = useService("notification");
        this.state = proxy({
            loading: true, data: null, elements: [], selected: null, zoom: 3, previews: {}, dirty: false,
            saving: false, grid: true,
        });
        this.counter = 0;
        this.drag = null;
        this.previewTimer = null;
        this.onPointerMove = (ev) => this.dragMove(ev);
        this.onPointerUp = (ev) => this.dragEnd(ev);
        onWillStart(() => this.load());
        onWillUnmount(() => {
            this.removeDragListeners();
            clearTimeout(this.previewTimer);
        });
    }

    get templateId() {
        const action = this.props.action || {};
        return (action.params && action.params.template_id) || (action.context && action.context.active_id);
    }

    async load() {
        this.state.loading = true;
        const data = await this.orm.call("axb.label.template", "designer_data", [[this.templateId]]);
        this.applyData(data);
        await this.refreshPreview();
        this.state.loading = false;
    }

    applyData(data) {
        this.state.data = data;
        this.state.elements = data.elements;
        this.state.dirty = false;
        if (!this.state.elements.find((el) => el.key === this.state.selected)) {
            this.state.selected = this.state.elements.length ? this.state.elements[0].key : null;
        }
    }

    // ------------------------------------------------------------------ geometry
    get scale() {
        return MM * this.state.zoom;
    }

    labelStyle() {
        const data = this.state.data;
        const grid = 5 * this.scale;
        let style = `width: ${data.width * this.scale}px; height: ${data.height * this.scale}px; font-family: ${data.font};`;
        if (data.background) {
            style += ` background-color: ${data.background};`;
        }
        if (this.state.grid) {
            style += ` background-image: linear-gradient(to right, rgba(99, 102, 241, 0.12) 1px, transparent 1px),` +
                ` linear-gradient(to bottom, rgba(99, 102, 241, 0.12) 1px, transparent 1px);` +
                ` background-size: ${grid}px ${grid}px;`;
        }
        return style;
    }

    elementStyle(el) {
        const s = this.scale;
        let style = `left: ${el.pos_x * s}px; top: ${el.pos_y * s}px; width: ${el.width * s}px; height: ${el.height * s}px;`;
        if (TEXT_KINDS.includes(el.kind)) {
            style += ` font-size: ${(el.font_size * 96) / 72 * this.state.zoom}px; text-align: ${el.align};` +
                ` color: ${el.color || "#000000"};`;
            if (el.bold) {
                style += " font-weight: bold;";
            }
            if (el.italic) {
                style += " font-style: italic;";
            }
            if (el.uppercase) {
                style += " text-transform: uppercase;";
            }
            if (el.kind === "price" && el.price_type === "regular") {
                style += " text-decoration: line-through;";
            }
        }
        if (el.kind === "line") {
            style += ` background-color: ${el.background || el.color || "#000000"};`;
        } else if (el.background) {
            style += ` background-color: ${el.background};`;
        }
        if (el.border_width && el.kind !== "line") {
            style += ` border: ${Math.max(el.border_width * s, 1)}px solid ${el.color || "#000000"};`;
        }
        if (el.rotation && el.rotation !== "0") {
            style += ` transform: rotate(${el.rotation}deg);`;
        }
        return style;
    }

    cellStyle(el) {
        return `vertical-align: ${el.valign};`;
    }

    previewOf(el) {
        return this.state.previews[el.key] || { html: "", src: "" };
    }

    kindLabel(kind) {
        const item = this.state.data.selections.kind.find((option) => option[0] === kind);
        return item ? item[1] : kind;
    }

    elementTitle(el) {
        if (el.name || el.field_path || el.text) {
            return el.name || el.field_path || el.text;
        }
        if (el.kind === "price") {
            const item = this.state.data.selections.price_type.find((option) => option[0] === el.price_type);
            return item ? item[1] : "";
        }
        return "";
    }

    get currentEl() {
        return this.state.elements.find((el) => el.key === this.state.selected) || null;
    }

    isText(el) {
        return TEXT_KINDS.includes(el.kind);
    }

    fieldOptions(el) {
        const fields = this.state.data.fields;
        const list = el.kind === "image" ? fields.image : fields.text;
        if (el.field_path && !list.find((item) => item[0] === el.field_path)) {
            return [[el.field_path, el.field_path], ...list];
        }
        return list;
    }

    // ------------------------------------------------------------------ editing
    selectElement(el) {
        this.state.selected = el ? el.key : null;
    }

    onCanvasClick(ev) {
        if (ev.target === ev.currentTarget) {
            this.selectElement(null);
        }
    }

    addElement(kind) {
        const data = this.state.data;
        const [width, height, path] = data.defaults[kind] || [30, 5, false];
        this.counter += 1;
        const el = {
            id: false, key: `n${this.counter}`, kind, name: "", field_path: path || "", text: "",
            prefix: "", suffix: "", pos_x: 2, pos_y: 2, width: Math.min(width, data.width - 2),
            height: Math.min(height, data.height - 2), font_size: kind === "price" ? 14 : 9,
            bold: kind === "price", italic: false, uppercase: false, align: "left", valign: "middle",
            color: "#000000", background: kind === "line" ? "#000000" : "", border_width: kind === "box" ? 0.3 : 0,
            rotation: "0", barcode_type: "auto", barcode_text: false, price_type: "price", show_currency: true,
            hide_if_empty: true, condition_path: "",
        };
        if (kind === "text") {
            el.text = _t("Text");
        }
        this.state.elements.push(el);
        this.state.selected = el.key;
        this.state.dirty = true;
        this.schedulePreview();
    }

    removeSelected() {
        const el = this.currentEl;
        if (!el) {
            return;
        }
        const index = this.state.elements.indexOf(el);
        this.state.elements.splice(index, 1);
        const next = this.state.elements[Math.min(index, this.state.elements.length - 1)];
        this.state.selected = next ? next.key : null;
        this.state.dirty = true;
    }

    duplicateSelected() {
        const el = this.currentEl;
        if (!el) {
            return;
        }
        this.counter += 1;
        const copy = Object.assign({}, el, { id: false, key: `n${this.counter}`, pos_x: el.pos_x + 2, pos_y: el.pos_y + 2 });
        this.state.elements.push(copy);
        this.state.selected = copy.key;
        this.state.dirty = true;
        this.schedulePreview();
    }

    moveLayer(step) {
        const el = this.currentEl;
        if (!el) {
            return;
        }
        const list = this.state.elements;
        const index = list.indexOf(el);
        const target = index + step;
        if (target < 0 || target >= list.length) {
            return;
        }
        list.splice(index, 1);
        list.splice(target, 0, el);
        this.state.dirty = true;
    }

    setProp(name, value) {
        const el = this.currentEl;
        if (!el) {
            return;
        }
        el[name] = value;
        this.state.dirty = true;
        if (CONTENT_PROPS.includes(name)) {
            this.schedulePreview();
        }
    }

    onInput(name, ev) {
        this.setProp(name, ev.target.value);
    }

    onNumber(name, ev) {
        const value = parseFloat(String(ev.target.value).replace(",", "."));
        if (Number.isNaN(value)) {
            ev.target.value = this.currentEl[name];
            return;
        }
        const minimum = ["width", "height", "font_size"].includes(name) ? 0.1 : name === "border_width" ? 0 : -1000;
        this.setProp(name, Math.max(Math.round(value * 100) / 100, minimum));
    }

    onCheck(name, ev) {
        this.setProp(name, ev.target.checked);
    }

    setZoom(step) {
        this.state.zoom = Math.min(Math.max(this.state.zoom + step, 1), 8);
    }

    toggleGrid() {
        this.state.grid = !this.state.grid;
    }

    zoomLabel() {
        return `${Math.round(this.state.zoom * 100)} %`;
    }

    // ------------------------------------------------------------------ mouse and keyboard
    dragStart(ev, el, mode) {
        if (ev.button !== undefined && ev.button !== 0) {
            return;
        }
        ev.preventDefault();
        ev.stopPropagation();
        this.selectElement(el);
        this.drag = {
            key: el.key, mode, x: ev.clientX, y: ev.clientY,
            pos_x: el.pos_x, pos_y: el.pos_y, width: el.width, height: el.height, moved: false,
        };
        window.addEventListener("pointermove", this.onPointerMove);
        window.addEventListener("pointerup", this.onPointerUp);
        window.addEventListener("pointercancel", this.onPointerUp);
    }

    dragMove(ev) {
        const drag = this.drag;
        if (!drag) {
            return;
        }
        const el = this.state.elements.find((item) => item.key === drag.key);
        if (!el) {
            return;
        }
        const step = ev.altKey ? 0.1 : 0.5;
        const snap = (value) => Math.round(value / step) * step;
        const dx = (ev.clientX - drag.x) / this.scale;
        const dy = (ev.clientY - drag.y) / this.scale;
        const data = this.state.data;
        if (drag.mode === "move") {
            el.pos_x = Math.round(Math.min(Math.max(snap(drag.pos_x + dx), -el.width + 1), data.width - 1) * 100) / 100;
            el.pos_y = Math.round(Math.min(Math.max(snap(drag.pos_y + dy), -el.height + 0.2), data.height - 0.2) * 100) / 100;
        } else {
            el.width = Math.round(Math.max(snap(drag.width + dx), 0.5) * 100) / 100;
            el.height = Math.round(Math.max(snap(drag.height + dy), el.kind === "line" ? 0.1 : 0.5) * 100) / 100;
        }
        drag.moved = true;
        this.state.dirty = true;
    }

    dragEnd() {
        const drag = this.drag;
        this.removeDragListeners();
        this.drag = null;
        if (drag && drag.moved && drag.mode === "resize") {
            this.schedulePreview();
        }
    }

    removeDragListeners() {
        window.removeEventListener("pointermove", this.onPointerMove);
        window.removeEventListener("pointerup", this.onPointerUp);
        window.removeEventListener("pointercancel", this.onPointerUp);
    }

    onKeyDown(ev) {
        const el = this.currentEl;
        if (!el || ["INPUT", "TEXTAREA", "SELECT"].includes(ev.target.tagName)) {
            return;
        }
        const step = ev.shiftKey ? 5 : ev.altKey ? 0.1 : 0.5;
        const moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
        if (moves[ev.key]) {
            ev.preventDefault();
            el.pos_x = Math.round((el.pos_x + moves[ev.key][0]) * 100) / 100;
            el.pos_y = Math.round((el.pos_y + moves[ev.key][1]) * 100) / 100;
            this.state.dirty = true;
        } else if (ev.key === "Delete") {
            ev.preventDefault();
            this.removeSelected();
        }
    }

    // ------------------------------------------------------------------ server
    schedulePreview() {
        clearTimeout(this.previewTimer);
        this.previewTimer = setTimeout(() => this.refreshPreview(), 300);
    }

    async refreshPreview() {
        const elements = this.state.elements.map((el) => Object.assign({}, el));
        if (!elements.length) {
            this.state.previews = {};
            return;
        }
        const previews = await this.orm.call("axb.label.template", "designer_preview", [[this.templateId], elements]);
        for (const key of Object.keys(previews)) {
            previews[key].html = markup(previews[key].html || "");
        }
        this.state.previews = previews;
    }

    async save() {
        if (this.state.saving) {
            return;
        }
        this.state.saving = true;
        try {
            const selectedIndex = this.state.elements.findIndex((el) => el.key === this.state.selected);
            const data = await this.orm.call("axb.label.template", "designer_save", [
                [this.templateId], this.state.elements.map((el) => Object.assign({}, el)),
            ]);
            this.applyData(data);
            if (selectedIndex >= 0 && data.elements[selectedIndex]) {
                this.state.selected = data.elements[selectedIndex].key;
            }
            await this.refreshPreview();
            this.notification.add(_t("Template saved."), { type: "success" });
        } finally {
            this.state.saving = false;
        }
    }

    async discard() {
        await this.load();
    }

    backToTemplate() {
        this.actionService.doAction({
            type: "ir.actions.act_window", res_model: "axb.label.template", res_id: this.templateId,
            views: [[false, "form"]], target: "current",
        });
    }
}

registry.category("actions").add("axb_label_designer", AxbLabelDesigner);
