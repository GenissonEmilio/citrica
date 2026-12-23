import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import St from 'gi://St';
import {cssColor, getTheme} from './themes.js';

export const SIZE = 380;
export const INNER = 66;
export const OUTER = 170;
export const LABEL_RADIUS = 122;
export const MODES = [['convert', 'Converter'], ['tools', 'Ferramentas'], ['actions', 'Ações']];
const BAR = {x: 28, y: SIZE - 5, width: SIZE - 56, height: 32};
const C = SIZE / 2;
const TAU = Math.PI * 2;
const ICONS = {
    compress: 'view-restore-symbolic', target_size: 'zoom-fit-best-symbolic', crop: 'edit-cut-symbolic',
    adjust: 'preferences-color-symbolic', annotate: 'document-edit-symbolic',
    background: 'preferences-desktop-wallpaper-symbolic', redact: 'view-conceal-symbolic',
    redact_faces: 'avatar-default-symbolic', redact_text: 'insert-text-symbolic',
    metadata: 'dialog-information-symbolic', edit_metadata: 'document-properties-symbolic',
    strip: 'edit-clear-all-symbolic', images_pdf: 'application-pdf-symbolic', collage: 'view-grid-symbolic',
    qr: 'camera-photo-symbolic', trim: 'edit-cut-symbolic', speed: 'preferences-system-time-symbolic',
    split_media: 'view-dual-symbolic', join_media: 'insert-link-symbolic', snapshot: 'camera-photo-symbolic',
    normalize: 'audio-volume-high-symbolic', bleep: 'audio-volume-muted-symbolic',
    channels: 'audio-speakers-symbolic', merge_pdf: 'insert-link-symbolic', split_pdf: 'view-dual-symbolic',
    reorder_pdf: 'view-sort-ascending-symbolic', copy: 'edit-copy-symbolic', move: 'folder-symbolic',
    copy_path: 'insert-link-symbolic', terminal: 'utilities-terminal-symbolic', float: 'window-new-symbolic',
    share: 'network-transmit-symbolic',
};

export function pickSector(x, y, count) {
    const radius = Math.hypot(x - C, y - C);
    if (!count || radius <= INNER || radius > OUTER + 8) return -1;
    const angle = (Math.atan2(y - C, x - C) + Math.PI / 2 + TAU) % TAU;
    return Math.round(angle / TAU * count) % count;
}

// Tabs below the ring. During a drag the source owns the pointer grab, so the
// extension asks for the tab under the pointer instead of waiting for events.
export function pickMode(x, y) {
    if (x < BAR.x || x >= BAR.x + BAR.width || y < BAR.y || y >= BAR.y + BAR.height) return null;
    return MODES[Math.floor((x - BAR.x) / BAR.width * MODES.length)][0];
}

function point(radius, angle) { return [C + radius * Math.cos(angle), C + radius * Math.sin(angle)]; }
function quadratic(cr, from, control, to) {
    cr.curveTo(from[0] + (control[0] - from[0]) * 2 / 3, from[1] + (control[1] - from[1]) * 2 / 3,
        to[0] + (control[0] - to[0]) * 2 / 3, to[1] + (control[1] - to[1]) * 2 / 3, ...to);
}

// Four rounded corners and two true circular arcs. The centre is transparent;
// this is an annular sector, not a rectangular button placed on a disk.
function sectorPath(cr, index, count) {
    const angle = -Math.PI / 2 + index * TAU / count;
    const half = Math.PI / count;
    const gap = 3, corner = 10;
    const oa = angle - half + gap / OUTER, ob = angle + half - gap / OUTER;
    const ia = angle - half + gap / INNER, ib = angle + half - gap / INNER;
    const od = corner / OUTER, id = corner / INNER;
    let p = point(INNER + corner, ia);
    cr.moveTo(...p);
    p = point(OUTER - corner, oa);
    cr.lineTo(...p);
    quadratic(cr, p, point(OUTER, oa), point(OUTER, oa + od));
    cr.arc(C, C, OUTER, oa + od, ob - od);
    p = point(OUTER, ob - od);
    quadratic(cr, p, point(OUTER, ob), point(OUTER - corner, ob));
    p = point(INNER + corner, ib);
    cr.lineTo(...p);
    quadratic(cr, p, point(INNER, ib), point(INNER, ib - id));
    cr.arcNegative(C, C, INNER, ib - id, ia + id);
    p = point(INNER, ia + id);
    quadratic(cr, p, point(INNER, ia), point(INNER + corner, ia));
    cr.closePath();
}

function canvas(draw) {
    const area = new St.DrawingArea({width: SIZE, height: SIZE, reactive: false});
    area.connect('repaint', widget => {
        const cr = widget.get_context();
        try { draw(cr); } finally { cr.$dispose(); }
    });
    return area;
}

export class WheelView {
    constructor({animations, activate, pick, chooseMode, theme = 'classic'}) {
        this.animations = animations;
        this.theme = getTheme(theme);
        this._paintAreas = [];
        this.actor = new St.Widget({width: SIZE, height: SIZE, reactive: true,
            layout_manager: new Clutter.FixedLayout(), accessible_name: 'Cítrica · roda de arquivos'});
        this.actor.set_pivot_point(.5, .5);
        this.actor.connect('button-release-event', (_actor, event) => {
            if (event.get_button() === 1) activate(...event.get_coords());
            return Clutter.EVENT_STOP;
        });
        this._halo = canvas(cr => {
            cr.arc(C, C, OUTER + 8, 0, TAU);
            cr.arcNegative(C, C, INNER - 6, TAU, 0);
            cr.closePath();
            cr.setSourceRGBA(...this.theme.halo);
            cr.fill();
        });
        this.actor.add_child(this._halo);
        this._oldContents = new Set();
        this._segments = [];
        this._center = new St.Button({width: 116, height: 116, x: C - 58, y: C - 58,
            reactive: true, can_focus: true, accessible_name: 'Escolher arquivos',
            style: 'background-color:transparent;border-radius:58px;'});
        const middle = new St.Widget({width: 116, height: 116, layout_manager: new Clutter.FixedLayout()});
        this._preview = new St.Icon({icon_name: 'document-open-symbolic', icon_size: 42, x: 37, y: 19,
            style: 'color:#49372a;'});
        this._pillBin = new St.Bin({width: 148, x: -16, y: 74});
        this._pill = new St.Label({text: 'Arraste um arquivo', x_align: Clutter.ActorAlign.CENTER});
        this._pillBin.set_child(this._pill);
        this._pill.get_clutter_text().set_ellipsize(Pango.EllipsizeMode.END);
        middle.add_child(this._preview);
        middle.add_child(this._pillBin);
        this._center.set_child(middle);
        this._center.connect('clicked', pick);
        this.actor.add_child(this._center);
        this._hint = new St.Bin({width: SIZE,
            x: 0, y: SIZE - 5, reactive: false});
        this._hint.set_child(new St.Label({text: 'Solte um arquivo aqui · Esc para fechar',
            x_align: Clutter.ActorAlign.CENTER}));
        this.actor.add_child(this._hint);
        this._modes = new St.BoxLayout({x: BAR.x, y: BAR.y, width: BAR.width, height: BAR.height,
            reactive: true, visible: false});
        this._modeButtons = new Map();
        for (const [id, title] of MODES) {
            const button = new St.Button({label: title, width: BAR.width / MODES.length, height: BAR.height,
                can_focus: true, accessible_name: title});
            button.connect('clicked', () => chooseMode(id));
            this._modeButtons.set(id, button);
            this._modes.add_child(button);
        }
        this.actor.add_child(this._modes);
        this.setTheme(theme);
        this.setInfo(null);
    }

    setTheme(id) {
        this.theme = getTheme(id);
        this._halo.queue_repaint();
        this._preview.set_style(`color:${cssColor(this.theme.icon)};`);
        this._pillBin.set_style(`background-color:${cssColor(this.theme.pill)};`
            + `color:${cssColor(this.theme.pill_text)};border-radius:17px;`
            + 'padding:7px 9px;font-size:11px;font-weight:600;');
        this._hint.set_style(`background-color:${cssColor(this.theme.pill)};`
            + `color:${cssColor(this.theme.pill_text)};border-radius:14px;padding:6px;font-size:10px;`);
        this._modes.set_style(`background-color:${cssColor(this.theme.pill)};border-radius:16px;spacing:0;`);
        this._styleModes();
        for (const area of this._paintAreas) area.queue_repaint();
        for (let i = 0; i < this._segments.length; i++) this._styleLabel(this._segments[i], i === this._selected);
    }

    setModes(current, available) {
        this._mode = current;
        this._available = available;
        this._modes.visible = available.length > 0;
        this._styleModes();
    }

    _styleModes() {
        for (const [id, button] of this._modeButtons) {
            const active = id === this._mode, enabled = this._available?.includes(id) ?? false;
            const color = cssColor(active ? this.theme.active_text : this.theme.pill_text);
            button.reactive = enabled;
            button.opacity = active || enabled ? 255 : 110;
            button.set_style(`color:${color};border-radius:16px;font-size:11px;font-weight:600;padding:0;`
                + (active ? `background-color:${cssColor(this.theme.selected_start)};` : 'background-color:transparent;'));
        }
    }

    _styleLabel(segment, active) {
        if (!segment.label) return;
        const color = cssColor(active ? this.theme.active_text : this.theme.text);
        segment.label.set_style(`color:${color};font-weight:700;text-align:center;`
            + `font-size:${segment.isFormat ? 13 : 10}px;`);
        segment.icon?.set_style(`color:${color};`);
        const chip = this.theme.label_chip;
        segment.labelGroup.set_style('spacing:3px;' + (chip ?
            `background-color:${cssColor(chip)};border-radius:10px;padding:5px 3px;` : ''));
        segment.labelGroup.width = chip ? 86 : 80;
        segment.labelGroup.set_position(C + LABEL_RADIUS * Math.cos(segment.angle) - (chip ? 43 : 40),
            C + LABEL_RADIUS * Math.sin(segment.angle) - (segment.isFormat ? (chip ? 16 : 10) : (chip ? 28 : 23)));
    }

    open() {
        if (!this.animations()) return;
        this.actor.opacity = 0;
        this.actor.scale_x = this.actor.scale_y = .88;
        this.actor.ease({opacity: 255, scale_x: 1, scale_y: 1, duration: 240,
            mode: Clutter.AnimationMode.EASE_OUT_CUBIC});
    }

    setInfo(info, loading = false) {
        this._info = info;
        this._baseText = info?.count > 1 ? `${info.count} arquivos · ${GLib.format_size(info.bytes ?? 0)}` :
            info?.count ? GLib.format_size(info.bytes ?? 0) :
            loading ? 'Carregando…' : 'Arraste um arquivo';
        this._pill.text = this._baseText;
        this._center.accessible_name = info?.label || 'Escolher arquivos';
        this._preview.icon_size = info?.count ? 64 : 42;
        this._preview.set_position(info?.count ? 26 : 37, info?.count ? 4 : 19);
        this._preview.gicon = info?.preview ? new Gio.FileIcon({file: Gio.File.new_for_path(info.preview)}) :
            new Gio.ThemedIcon({name: info?.icon || 'document-open-symbolic'});
        this._hint.visible = !info?.count && !loading;
    }

    render(items, {hasFiles = false, loading = false} = {}) {
        this._selected = -1;
        this._items = items;
        const previous = this._content;
        const content = new St.Widget({width: SIZE, height: SIZE, reactive: false,
            layout_manager: new Clutter.FixedLayout()});
        this._content = content;
        this.actor.insert_child_below(content, this._center);
        this._segments = [];
        this._paintAreas = [];
        const count = items.length || 8;
        for (let i = 0; i < count; i++) {
            const item = items[i];
            const group = new St.Widget({width: SIZE, height: SIZE, reactive: false,
                layout_manager: new Clutter.FixedLayout()});
            group.set_pivot_point(.5, .5);
            const draw = active => {
                const area = canvas(cr => {
                sectorPath(cr, i, count);
                const fill = new Cairo.LinearGradient(0, 0, SIZE, SIZE);
                const theme = this.theme;
                for (const [position, rgba] of [[0, active ? theme.selected_start : theme.start],
                    [1, active ? theme.selected_end : theme.end]])
                    fill.addColorStopRGBA(position, ...rgba.slice(0, 3), rgba[3] * (active || item ? 1 : .30));
                cr.setSource(fill);
                cr.fillPreserve();
                if (!active && theme.gloss) {
                    const sheen = new Cairo.LinearGradient(0, 0, 0, SIZE);
                    sheen.addColorStopRGBA(0, 1, 1, 1, theme.gloss);
                    sheen.addColorStopRGBA(.50, 1, 1, 1, 0);
                    sheen.addColorStopRGBA(1, 1, 1, 1, 0);
                    cr.setSource(sheen);
                    cr.fillPreserve();
                }
                cr.setLineWidth(theme.border_width);
                cr.setSourceRGBA(...theme.border);
                cr.stroke();
                });
                this._paintAreas.push(area);
                return area;
            };
            group.add_child(draw(false));
            const overlay = draw(true);
            overlay.opacity = 0;
            group.add_child(overlay);
            const angle = -Math.PI / 2 + i * TAU / count;
            let labelGroup, label, icon;
            if (item) {
                labelGroup = new St.BoxLayout({width: 80,
                    x: C + LABEL_RADIUS * Math.cos(angle) - 40,
                    y: C + LABEL_RADIUS * Math.sin(angle) - (item.kind === 'format' ? 10 : 23),
                    style: 'spacing:3px;'});
                // GNOME 51 removed `vertical`; GNOME 46 predates `orientation`.
                if ('orientation' in labelGroup) labelGroup.orientation = Clutter.Orientation.VERTICAL;
                else labelGroup.vertical = true;
                if (item.kind !== 'format') {
                    icon = new St.Icon({icon_size: 20,
                    x_align: Clutter.ActorAlign.CENTER,
                    icon_name: item.kind === 'page' ? 'view-more-symbolic' : ICONS[item.id] || 'document-properties-symbolic',
                    style: 'color:#2b211b;'});
                    labelGroup.add_child(icon);
                }
                label = new St.Label({text: item.label.toUpperCase(),
                    x_align: Clutter.ActorAlign.CENTER,
                    style: `color:#251e1a;font-weight:700;text-align:center;font-size:${item.kind === 'format' ? 13 : 10}px;`});
                label.get_clutter_text().set_line_wrap(true);
                label.get_clutter_text().set_line_alignment(Pango.Alignment.CENTER);
                label.get_clutter_text().set_line_wrap_mode(Pango.WrapMode.WORD_CHAR);
                label.get_clutter_text().set_ellipsize(Pango.EllipsizeMode.NONE);
                labelGroup.add_child(label);
                group.add_child(labelGroup);
                content.add_child(group);
                // BoxLayout centres the label's natural width. A fixed 80px
                // label would leave its internal ClutterText aligned left.
                label.width = Math.min(80, label.get_preferred_width(-1)[1]);
            }
            if (!group.get_parent()) content.add_child(group);
            const segment = {group, overlay, angle, labelGroup, label, icon, isFormat: item?.kind === 'format'};
            this._segments.push(segment);
            this._styleLabel(segment, false);
            if (this.animations() && item) {
                group.opacity = 0;
                group.scale_x = group.scale_y = .92;
                group.translation_x = -12 * Math.cos(angle);
                group.translation_y = -12 * Math.sin(angle);
                group.ease({opacity: 255, scale_x: 1, scale_y: 1, translation_x: 0, translation_y: 0,
                    duration: 230, delay: i * 8, mode: Clutter.AnimationMode.EASE_OUT_BACK});
            }
        }
        if (previous) {
            this._oldContents.add(previous);
            if (this.animations()) previous.ease({opacity: 0, duration: 90, onComplete: () => {
                this._oldContents.delete(previous);
                previous.destroy();
            }});
            else { this._oldContents.delete(previous); previous.destroy(); }
        }
        this._hint.visible = !hasFiles;
        if (loading) this._pill.text = 'Carregando…';
        else this._pill.text = this._baseText;
    }

    select(index) {
        if (index === this._selected) return;
        const previous = this._selected;
        this._selected = index;
        this._pill.text = this._items[index]?.label || this._baseText;
        for (const i of new Set([previous, index])) {
            const sector = this._segments[i];
            if (!sector) continue;
            const active = i === index;
            this._styleLabel(sector, active);
            const props = {translation_x: active ? 4 * Math.cos(sector.angle) : 0,
                translation_y: active ? 4 * Math.sin(sector.angle) : 0,
                scale_x: active ? 1.015 : 1, scale_y: active ? 1.015 : 1};
            if (this.animations()) {
                sector.overlay.ease({opacity: active ? 255 : 0, duration: 110,
                    mode: Clutter.AnimationMode.EASE_OUT_CUBIC});
                sector.group.ease({...props, duration: 140, mode: Clutter.AnimationMode.EASE_OUT_CUBIC});
            } else {
                sector.overlay.opacity = active ? 255 : 0;
                Object.assign(sector.group, props);
            }
        }
    }

    close(done) {
        this.actor.reactive = this._center.reactive = false;
        if (!this.animations()) { done(); return; }
        this.actor.remove_all_transitions();
        this.actor.ease({opacity: 0, scale_x: .94, scale_y: .94, duration: 130,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD, onComplete: done});
    }

    motionState() {
        return {settled: this.actor.opacity === 255 && Math.abs(this.actor.scale_x - 1) < .001 &&
            this._segments.every(s => s.group.opacity === 255 && !s.group.get_transition('opacity')),
        sectors: this._items?.length ?? 0, preview: !!this._info?.preview, theme: this.theme.id};
    }

    destroy() {
        this.actor.remove_all_transitions();
        for (const content of this._oldContents) {
            content.remove_all_transitions();
            content.destroy();
        }
        this._oldContents.clear();
        this.actor.destroy();
    }
}
