"""
ui.py — GTK3 interface for pipewire-manager (4 tabs: Overview, Devices, Routes, Presets).
Includes full RU/EN i18n via context menu and accessible TreeView tables.
"""
import re
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Pango

import core
import i18n


class PipeWireManagerWindow(Gtk.Window):
    def __init__(self):
        super().__init__(title="pipewire-manager")
        self.set_default_size(1080, 640)
        self.set_border_width(8)

        self._loading_fx = False
        self._syncing_ov = False
        self.lang = core.load_state().get("lang") or i18n.detect_system_lang()

        self.root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(self.root_box)
        self.menubar = self._build_menubar()
        self.root_box.pack_start(self.menubar, False, False, 0)
        self.notebook = Gtk.Notebook()
        self.root_box.pack_start(self.notebook, True, True, 0)

        self._build_all_tabs()
        self.connect("show", lambda *_: self._on_dev_type_changed(None))
        self.refresh_all()
        self.connect("destroy", Gtk.main_quit)

    def _t(self, key):
        return i18n.tr(self.lang, key)

    def _build_all_tabs(self):
        self._build_tab_overview()
        self._build_tab_devices()
        self._build_tab_routes()
        self._build_tab_presets()

    def _build_menubar(self):
        bar = Gtk.MenuBar()
        item_lang = Gtk.MenuItem.new_with_mnemonic(f"_{self._t('menu_lang')}")
        sub = Gtk.Menu()
        for code, title in (("ru", "Русский"), ("en", "English")):
            mi = Gtk.CheckMenuItem(label=title)
            mi.set_active(self.lang == code)
            mi.connect("activate", lambda _w, c=code: self._set_lang(c))
            sub.append(mi)
        item_lang.set_submenu(sub)
        bar.append(item_lang)
        return bar

    def _on_context_menu_button(self, _widget, event):
        if event.button == 3:
            self._show_lang_menu(event)
            return True
        return False

    def _on_context_menu_popup(self, _widget):
        self._show_lang_menu(None)
        return True

    def _show_lang_menu(self, event):
        menu = Gtk.Menu()
        header = Gtk.MenuItem(label=self._t("menu_lang"))
        header.set_sensitive(False)
        menu.append(header)
        menu.append(Gtk.SeparatorMenuItem())
        for code, title in (("ru", "Русский"), ("en", "English")):
            item = Gtk.CheckMenuItem(label=title)
            item.set_active(self.lang == code)
            item.connect("activate", lambda _w, c=code: self._set_lang(c))
            menu.append(item)
        menu.show_all()
        if event is not None:
            menu.popup_at_pointer(event)
        else:
            menu.popup_at_widget(self.notebook, 1, 1, None)

    def _set_lang(self, code):
        if code == self.lang:
            return
        self.lang = code
        state = core.load_state()
        state["lang"] = code
        core.save_state(state)
        cur_page = self.notebook.get_current_page()
        self.root_box.remove(self.menubar)
        self.root_box.remove(self.notebook)
        self.menubar = self._build_menubar()
        self.root_box.pack_start(self.menubar, False, False, 0)
        self.notebook = Gtk.Notebook()
        self.root_box.pack_start(self.notebook, True, True, 0)
        self._build_all_tabs()
        self.show_all()
        self._on_dev_type_changed(None)
        self.notebook.set_current_page(cur_page)
        self.refresh_all()

    def _show_error(self, title, message):
        dlg = Gtk.MessageDialog(
            transient_for=self, flags=0, message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK, text=title,
        )
        dlg.format_secondary_text(message)
        dlg.run()
        dlg.destroy()

    # -------------------- Tab 1: Overview --------------------
    def _build_tab_overview(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(8)
        self._ov_sections = {}

        for kind, title_key in [
            ("sink", "sec_sinks"),
            ("source", "sec_sources"),
            ("sink-input", "sec_apps"),
        ]:
            frame = Gtk.Frame(label=self._t(title_key))
            row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row_box.set_border_width(6)

            # label, volume_str, mute_str, chain, target_id, vol_int, mute_bool
            store = Gtk.ListStore(str, str, str, str, str, int, bool)
            view = Gtk.TreeView(model=store)
            view.set_tooltip_column(3)
            for idx, col_key in enumerate(["col_name", "col_vol", "col_mute", "col_links"]):
                renderer = Gtk.CellRendererText()
                if idx == 0:
                    renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
                elif idx == 3:
                    renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
                col = Gtk.TreeViewColumn(self._t(col_key), renderer, text=idx)
                col.set_resizable(True)
                if idx == 0:
                    col.set_fixed_width(260)
                    col.set_max_width(320)
                elif idx == 3:
                    col.set_expand(True)
                view.append_column(col)

            sw = Gtk.ScrolledWindow()
            sw.set_vexpand(True)
            sw.set_min_content_height(110)
            sw.add(view)
            row_box.pack_start(sw, True, True, 0)

            ctrl = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            ctrl.set_size_request(190, -1)

            lbl_vol = Gtk.Label(label=self._t("lbl_vol"), xalign=0)
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 1)
            lbl_vol.set_mnemonic_widget(scale)
            scale.get_accessible().set_name(self._t("lbl_vol"))
            scale.set_value(100)
            scale.set_value_pos(Gtk.PositionType.RIGHT)
            scale.set_sensitive(False)

            btn_mute = Gtk.ToggleButton(label=self._t("btn_mute"))
            btn_mute.set_sensitive(False)

            ctrl.pack_start(lbl_vol, False, False, 0)
            ctrl.pack_start(scale, False, False, 0)
            ctrl.pack_start(btn_mute, False, False, 0)
            row_box.pack_start(ctrl, False, False, 0)

            frame.add(row_box)
            box.pack_start(frame, True, True, 0)

            self._ov_sections[kind] = {
                "store": store,
                "view": view,
                "scale": scale,
                "mute": btn_mute,
            }

            view.get_selection().connect("changed", self._on_ov_selection_changed, kind)
            scale.connect("value-changed", self._on_ov_volume_changed, kind)
            btn_mute.connect("toggled", self._on_ov_mute_toggled, kind)

        btns = Gtk.Box(spacing=8)
        btn_refresh = Gtk.Button(label=self._t("btn_refresh"))
        btn_refresh.connect("clicked", lambda *_: self.refresh_all())
        btns.pack_end(btn_refresh, False, False, 0)
        box.pack_start(btns, False, False, 0)

        self.notebook.append_page(box, Gtk.Label(label=self._t("tab_overview")))

    def _on_ov_selection_changed(self, selection, kind):
        sec = self._ov_sections[kind]
        model, treeiter = selection.get_selected()
        self._syncing_ov = True
        try:
            if not treeiter:
                sec["scale"].set_sensitive(False)
                sec["mute"].set_sensitive(False)
                sec["mute"].set_active(False)
                return
            sec["scale"].set_sensitive(True)
            sec["mute"].set_sensitive(True)
            sec["scale"].set_value(model[treeiter][5])
            sec["mute"].set_active(model[treeiter][6])
        finally:
            self._syncing_ov = False

    def _on_ov_volume_changed(self, scale, kind):
        if self._syncing_ov:
            return
        sec = self._ov_sections[kind]
        model, treeiter = sec["view"].get_selection().get_selected()
        if not treeiter:
            return
        vol = int(scale.get_value())
        for tid in model[treeiter][4].split(","):
            if tid:
                core.set_volume(kind, tid, vol)
        model[treeiter][5] = vol
        model[treeiter][1] = f"{vol}%"

    def _on_ov_mute_toggled(self, btn, kind):
        if self._syncing_ov:
            return
        sec = self._ov_sections[kind]
        model, treeiter = sec["view"].get_selection().get_selected()
        if not treeiter:
            return
        muted = btn.get_active()
        for tid in model[treeiter][4].split(","):
            if tid:
                core.set_mute(kind, tid, muted)
        model[treeiter][6] = muted
        model[treeiter][2] = self._t("yes") if muted else self._t("no")

    def refresh_overview_tab(self):
        links = core.get_links_map()

        def fill(kind, items):
            sec = self._ov_sections[kind]
            store, view = sec["store"], sec["view"]
            model, treeiter = view.get_selection().get_selected()
            prev_target = model[treeiter][4] if treeiter else None

            store.clear()
            reselect_iter = None
            for it in items:
                lk = links.get(it["node_key"], {"in": set(), "out": set()})
                in_s = f"← {', '.join(sorted(lk['in'])[:3])}" if lk["in"] else ""
                out_s = f"→ {', '.join(sorted(lk['out'])[:3])}" if lk["out"] else ""
                chain = "  |  ".join(x for x in (in_s, out_s) if x) or self._t("no_links")
                vol = int(it["volume"])
                muted = bool(it["mute"])
                it_row = store.append([
                    it["label"],
                    f"{vol}%",
                    self._t("yes") if muted else self._t("no"),
                    chain,
                    str(it["target"]),
                    vol,
                    muted,
                ])
                if prev_target and str(it["target"]) == prev_target:
                    reselect_iter = it_row

            if reselect_iter:
                view.get_selection().select_iter(reselect_iter)
            elif len(store) > 0:
                view.get_selection().select_path(0)
            else:
                self._on_ov_selection_changed(view.get_selection(), kind)

        sinks = [
            {"label": d["desc"] or d["name"], "target": d["name"], "node_key": d["name"], "volume": d["volume"], "mute": d["mute"]}
            for d in core.get_pactl_devices("sinks")
        ]
        sources = [
            {"label": d["desc"] or d["name"], "target": d["name"], "node_key": d["name"], "volume": d["volume"], "mute": d["mute"]}
            for d in core.get_pactl_devices("sources")
        ]
        apps_map = {}
        for a in core.get_sink_inputs():
            name = a["app_name"] or a["node_name"] or f"#{a['id']}"
            entry = apps_map.setdefault(name, {
                "label": name,
                "ids": [],
                "node_key": a["node_name"],
                "volume": a["volume"],
                "mute": a["mute"],
            })
            entry["ids"].append(str(a["id"]))
            entry["mute"] = entry["mute"] and a["mute"]
        apps = [
            {
                "label": f"{e['label']} ({len(e['ids'])})" if len(e["ids"]) > 1 else e["label"],
                "target": ",".join(e["ids"]),
                "node_key": e["node_key"],
                "volume": e["volume"],
                "mute": e["mute"],
            }
            for e in sorted(apps_map.values(), key=lambda x: x["label"].lower())
        ]

        fill("sink", sinks)
        fill("source", sources)
        fill("sink-input", apps)

    # -------------------- Tab 2: Devices --------------------
    def _make_row(self, label_text, widget, extra_widget=None):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label=label_text, xalign=0)
        lbl.set_size_request(190, -1)
        lbl.set_mnemonic_widget(widget)
        if not isinstance(widget, Gtk.ComboBox):
            widget.get_accessible().set_name(label_text.rstrip(":"))
        row.pack_start(lbl, False, False, 0)
        row.pack_start(widget, True, True, 0)
        if extra_widget is not None:
            row.pack_start(extra_widget, False, False, 0)
        return row, lbl

    def _build_tab_devices(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(8)

        # name, kind, params, status, autostart, conf_path
        self.dev_store = Gtk.ListStore(str, str, str, str, str, str)
        self.dev_view = Gtk.TreeView(model=self.dev_store)
        for idx, col_key in enumerate(["col_name", "col_type", "col_params", "col_status"]):
            col = Gtk.TreeViewColumn(self._t(col_key), Gtk.CellRendererText(), text=idx)
            col.set_expand(idx == 0)
            col.set_resizable(True)
            self.dev_view.append_column(col)

        sw = Gtk.ScrolledWindow()
        sw.set_vexpand(True)
        sw.add(self.dev_view)
        box.pack_start(sw, True, True, 0)

        frame = Gtk.Frame(label=self._t("frame_device"))
        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        grid.set_border_width(8)

        self.entry_dev_name = Gtk.Entry()
        self.entry_dev_name.set_placeholder_text("stream_bus / my_eq")
        self.entry_dev_name.set_hexpand(True)

        self.combo_dev_type = Gtk.ComboBoxText()
        for tid, _tlabel in core.get_available_fx_types():
            self.combo_dev_type.append(tid, self._t(f"fx_{tid}"))
        self.combo_dev_type.set_active_id("bus")
        self.combo_dev_type.connect("changed", self._on_dev_type_changed)

        self.lbl_dev_ch = Gtk.Label(label="Channels:" if self.lang == "en" else "Каналы:", xalign=0)
        self.combo_dev_ch = Gtk.ComboBoxText()
        self.combo_dev_ch.append("2", "2.0 (Stereo)" if self.lang == "en" else "2.0 (Стерео)")
        self.combo_dev_ch.append("6", "5.1 (6 ch)" if self.lang == "en" else "5.1 (6 каналов)")
        self.combo_dev_ch.append("8", "7.1 (8 ch)" if self.lang == "en" else "7.1 (8 каналов)")
        self.combo_dev_ch.set_active_id("2")

        self.lbl_dev_path = Gtk.Label(label="IR file:" if self.lang == "en" else "Файл импульса:", xalign=0)
        self.entry_dev_path = Gtk.Entry()
        self.entry_dev_path.set_hexpand(True)
        self.btn_dev_browse = Gtk.Button(label="Browse…" if self.lang == "en" else "Выбрать файл…")
        self.btn_dev_browse.connect("clicked", self._on_browse_dev_file)

        self.lbl_fx_gain = Gtk.Label(label="Gain (dB):", xalign=0)
        self.spin_fx_gain = Gtk.SpinButton.new_with_range(-24.0, 12.0, 0.5)
        self.spin_fx_gain.set_value(0.0)
        self.spin_fx_gain.connect("value-changed", self._on_live_sofa_changed)

        self.fx_sofa_expander = Gtk.Expander(
            label="SOFA parameters (angles & per-channel Gain dB)" if self.lang == "en" else "Параметры .sofa (углы 0..360° и по-канальный Gain dB)"
        )
        self.sofa_grid = Gtk.Grid(column_spacing=8, row_spacing=4)
        self.sofa_grid.set_border_width(6)
        self.sofa_angle_spins = {}
        self.sofa_gain_spins = {}
        defaults = [("FL", 45), ("FR", 315), ("FC", 0), ("LFE", 0), ("RL", 135), ("RR", 225), ("SL", 90), ("SR", 270)]
        for idx, (ch_key, val) in enumerate(defaults):
            r, c = idx // 2, (idx % 2) * 4
            sp = Gtk.SpinButton.new_with_range(0, 359, 1)
            sp.set_value(val)
            sp.set_width_chars(4)
            sp.connect("value-changed", self._on_live_sofa_changed)
            self.sofa_angle_spins[ch_key] = sp
            lbl_ang = Gtk.Label(label=f"{ch_key}:", xalign=0)
            lbl_ang.set_mnemonic_widget(sp)
            sp.get_accessible().set_name(f"{ch_key}")
            self.sofa_grid.attach(lbl_ang, c, r, 1, 1)
            self.sofa_grid.attach(sp, c + 1, r, 1, 1)

            gsp = Gtk.SpinButton.new_with_range(-30.0, 12.0, 0.5)
            gsp.set_digits(1)
            gsp.set_value(-10.5 if ch_key == "LFE" else 0.0)
            gsp.set_width_chars(5)
            gsp.connect("value-changed", self._on_live_sofa_changed)
            self.sofa_gain_spins[ch_key] = gsp
            lbl_db = Gtk.Label(label=f"{ch_key} dB:", xalign=1)
            lbl_db.set_mnemonic_widget(gsp)
            gsp.get_accessible().set_name(f"{ch_key} dB")
            self.sofa_grid.attach(lbl_db, c + 2, r, 1, 1)
            self.sofa_grid.attach(gsp, c + 3, r, 1, 1)
        self.fx_sofa_expander.add(self.sofa_grid)
        self.fx_sofa_expander.connect("notify::expanded", lambda e, _p: self.sofa_grid.set_visible(e.get_expanded()))

        self.eq_box = Gtk.Grid(column_spacing=8, row_spacing=4)
        self.eq_spins = []
        for idx, b in enumerate(core.DEFAULT_EQ_BANDS):
            hz_lbl = "Hz" if self.lang == "en" else "Гц"
            eq_lbl_text = f"{int(b['freq'])} {hz_lbl}:"
            lbl_eq = Gtk.Label(label=eq_lbl_text, xalign=0)
            sp_gain = Gtk.SpinButton.new_with_range(-18.0, 18.0, 0.5)
            sp_gain.set_digits(1)
            sp_gain.set_value(b["gain"])
            sp_gain.connect("value-changed", self._on_live_eq_changed)
            lbl_eq.set_mnemonic_widget(sp_gain)
            sp_gain.get_accessible().set_name(eq_lbl_text)
            self.eq_box.attach(lbl_eq, 0, idx, 1, 1)
            self.eq_box.attach(sp_gain, 1, idx, 1, 1)
            self.eq_spins.append((b, sp_gain))

        self.lbl_delay = Gtk.Label(label="Delay (ms):" if self.lang == "en" else "Задержка (мс):", xalign=0)
        self.spin_delay = Gtk.SpinButton.new_with_range(0.0, 500.0, 1.0)
        self.spin_delay.set_value(10.0)
        self.spin_delay.connect("value-changed", self._on_live_simple_changed)

        self.lbl_rn_vad = Gtk.Label(label="VAD Threshold (%):", xalign=0)
        self.spin_rn_vad = Gtk.SpinButton.new_with_range(0.0, 99.0, 1.0)
        self.spin_rn_vad.set_value(50.0)
        self.spin_rn_vad.connect("value-changed", self._on_live_simple_changed)

        self.lbl_df_atten = Gtk.Label(label="Attenuation Limit (dB):", xalign=0)
        self.spin_df_atten = Gtk.SpinButton.new_with_range(0.0, 100.0, 1.0)
        self.spin_df_atten.set_value(100.0)
        self.spin_df_atten.connect("value-changed", self._on_live_simple_changed)
        self.lbl_df_atten.set_mnemonic_widget(self.spin_df_atten)
        self.spin_df_atten.get_accessible().set_name("Attenuation Limit (dB)")

        self.lbl_comp = Gtk.Label(label="Threshold (dB) / Ratio:", xalign=0)
        self.comp_box = Gtk.Box(spacing=6)
        self.spin_comp_th = Gtk.SpinButton.new_with_range(-40.0, 0.0, 0.5)
        self.spin_comp_th.set_value(-18.0)
        self.spin_comp_th.connect("value-changed", self._on_live_simple_changed)
        self.spin_comp_ratio = Gtk.SpinButton.new_with_range(1.0, 20.0, 0.5)
        self.spin_comp_ratio.set_value(4.0)
        self.spin_comp_ratio.connect("value-changed", self._on_live_simple_changed)
        self.comp_box.pack_start(self.spin_comp_th, False, False, 0)
        self.comp_box.pack_start(self.spin_comp_ratio, False, False, 0)

        self.lbl_lim = Gtk.Label(label="Limit (dB):", xalign=0)
        self.spin_lim = Gtk.SpinButton.new_with_range(-20.0, 0.0, 0.5)
        self.spin_lim.set_value(-1.0)
        self.spin_lim.connect("value-changed", self._on_live_simple_changed)

        form_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        form_box.set_border_width(8)

        self.row_dev_name, _ = self._make_row(f"{self._t('col_name')} (node.name):", self.entry_dev_name)
        self.row_dev_type, _ = self._make_row(f"{self._t('col_type')}:", self.combo_dev_type)
        self.row_dev_ch, self.lbl_dev_ch = self._make_row("Channels:" if self.lang == "en" else "Каналы:", self.combo_dev_ch)
        self.row_dev_path, self.lbl_dev_path = self._make_row("IR file:" if self.lang == "en" else "Файл импульса:", self.entry_dev_path, self.btn_dev_browse)
        self.row_fx_gain, self.lbl_fx_gain = self._make_row("Gain (dB):", self.spin_fx_gain)
        self.row_delay, self.lbl_delay = self._make_row("Delay (ms):" if self.lang == "en" else "Задержка (мс):", self.spin_delay)
        self.row_rn_vad, self.lbl_rn_vad = self._make_row("VAD Threshold (%):", self.spin_rn_vad)
        if hasattr(self, "spin_df_atten"):
            self.row_df_atten, self.lbl_df_atten = self._make_row("Attenuation Limit (dB):", self.spin_df_atten)
        self.row_comp, self.lbl_comp = self._make_row("Threshold (dB) / Ratio:", self.comp_box)
        self.row_lim, self.lbl_lim = self._make_row("Limit (dB):", self.spin_lim)

        for r in [
            self.row_dev_name, self.row_dev_type, self.row_dev_ch,
            self.row_dev_path, self.row_fx_gain, self.fx_sofa_expander,
            self.eq_box, self.row_delay, self.row_rn_vad,
        ]:
            form_box.pack_start(r, False, False, 0)
        if hasattr(self, "row_df_atten"):
            form_box.pack_start(self.row_df_atten, False, False, 0)
        form_box.pack_start(self.row_comp, False, False, 0)
        form_box.pack_start(self.row_lim, False, False, 0)

        frame.add(form_box)
        box.pack_start(frame, False, False, 0)

        btns = Gtk.Box(spacing=8)
        self.btn_dev_toggle = Gtk.Button(label=self._t("btn_start"))
        self.btn_dev_toggle.connect("clicked", self._on_toggle_device)
        for key, cb in [("btn_save", self._on_create_device), ("btn_edit", self._on_edit_device)]:
            b = Gtk.Button(label=self._t(key))
            b.connect("clicked", cb)
            btns.pack_start(b, False, False, 0)
        btns.pack_start(self.btn_dev_toggle, False, False, 0)
        btn_dev_del = Gtk.Button(label=self._t("btn_delete"))
        btn_dev_del.connect("clicked", self._on_delete_device)
        btns.pack_start(btn_dev_del, False, False, 0)
        btn_refresh = Gtk.Button(label=self._t("btn_refresh"))
        btn_refresh.connect("clicked", lambda *_: self.refresh_all())
        btns.pack_end(btn_refresh, False, False, 0)
        box.pack_start(btns, False, False, 0)

        self.dev_view.get_selection().connect("changed", self._on_dev_selection_changed)
        self.notebook.append_page(box, Gtk.Label(label=self._t("tab_devices")))

    def _on_dev_type_changed(self, _combo):
        kind = self.combo_dev_type.get_active_id() or "bus"
        for w, vis in [
            (self.row_dev_ch, kind == "bus"),
            (self.combo_dev_ch, kind == "bus"),
            (self.row_dev_path, kind in ("wav", "sofa")),
            (self.entry_dev_path, kind in ("wav", "sofa")),
            (self.btn_dev_browse, kind in ("wav", "sofa")),
            (self.row_fx_gain, kind in ("wav", "sofa")),
            (self.spin_fx_gain, kind in ("wav", "sofa")),
            (self.fx_sofa_expander, kind == "sofa"),
            (self.eq_box, kind == "eq"),
            (self.row_delay, kind == "delay"),
            (self.spin_delay, kind == "delay"),
            (self.row_rn_vad, kind == "rnnoise"),
            (self.spin_rn_vad, kind == "rnnoise"),
            (self.row_df_atten, kind == "deepfilter"),
            (self.spin_df_atten, kind == "deepfilter"),
            (self.row_comp, kind == "compressor"),
            (self.comp_box, kind == "compressor"),
            (self.row_lim, kind == "limiter"),
            (self.spin_lim, kind == "limiter"),
        ]:
            w.set_no_show_all(True)
            w.set_visible(vis)
        if kind == "sofa":
            self.sofa_grid.set_visible(self.fx_sofa_expander.get_expanded())
        if kind == "eq":
            self.eq_box.show_all()
        if kind == "compressor":
            self.comp_box.show_all()

    def _on_live_sofa_changed(self, _spin):
        if self._loading_fx or self.combo_dev_type.get_active_id() != "sofa":
            return
        name = re.sub(r"[^a-zA-Z0-9_-]", "", self.entry_dev_name.get_text().strip())
        if not name or not core.is_fx_running(name):
            return
        gain = self.spin_fx_gain.get_value()
        params = {}
        for idx, ch in enumerate(["FL", "FR", "FC", "RL", "RR", "SL", "SR", "LFE"], start=1):
            params[f"sp{ch}_{name}:Azimuth"] = self.sofa_angle_spins[ch].get_value()
            lin = round(10.0 ** ((gain + self.sofa_gain_spins[ch].get_value()) / 20.0), 4)
            params[f"mixL_{name}:Gain {idx}"] = lin
            params[f"mixR_{name}:Gain {idx}"] = lin
        core.set_node_params_live(f"effect_input.{name}", params, self._nodes)

    def _on_live_eq_changed(self, _spin):
        if self._loading_fx or self.combo_dev_type.get_active_id() != "eq":
            return
        name = re.sub(r"[^a-zA-Z0-9_-]", "", self.entry_dev_name.get_text().strip())
        if not name or not core.is_fx_running(name):
            return
        params = {}
        for b, sp in self.eq_spins:
            params[f"{b['name']}L_{name}:Gain"] = sp.get_value()
            params[f"{b['name']}R_{name}:Gain"] = sp.get_value()
        core.set_node_params_live(f"effect_input.{name}", params, self._nodes)

    def _on_live_simple_changed(self, _spin):
        if self._loading_fx:
            return
        name = re.sub(r"[^a-zA-Z0-9_-]", "", self.entry_dev_name.get_text().strip())
        if not name or not core.is_fx_running(name):
            return
        kind = self.combo_dev_type.get_active_id()
        if kind == "delay":
            s = self.spin_delay.get_value() / 1000.0
            core.set_node_params_live(f"effect_input.{name}", {f"delL_{name}:Delay (s)": s, f"delR_{name}:Delay (s)": s}, self._nodes)
        elif kind == "rnnoise":
            core.set_node_params_live(f"effect_input.{name}", {f"rnnoise_{name}:VAD Threshold (%)": self.spin_rn_vad.get_value()}, self._nodes)
        elif kind == "deepfilter":
            core.set_node_params_live(f"effect_input.{name}", {f"df_{name}:Attenuation Limit (dB)": self.spin_df_atten.get_value()}, self._nodes)
        elif kind == "compressor":
            core.set_node_params_live(f"effect_input.{name}", {
                f"comp_{name}:Threshold level (dB)": self.spin_comp_th.get_value(),
                f"comp_{name}:Ratio (1:n)": self.spin_comp_ratio.get_value(),
            }, self._nodes)
        elif kind == "limiter":
            core.set_node_params_live(f"effect_input.{name}", {f"lim_{name}:Limit (dB)": self.spin_lim.get_value()}, self._nodes)

    def _on_browse_dev_file(self, _btn):
        kind = self.combo_dev_type.get_active_id() or "wav"
        dlg = Gtk.FileChooserDialog(title="Select file" if self.lang == "en" else "Выберите файл", parent=self, action=Gtk.FileChooserAction.OPEN)
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        flt = Gtk.FileFilter()
        flt.set_name("SOFA (*.sofa)" if kind == "sofa" else "WAV (*.wav)")
        flt.add_pattern("*.sofa" if kind == "sofa" else "*.wav")
        dlg.add_filter(flt)
        if dlg.run() == Gtk.ResponseType.OK:
            self.entry_dev_path.set_text(dlg.get_filename())
            if not self.entry_dev_name.get_text().strip():
                self.entry_dev_name.set_text(re.sub(r"[^a-zA-Z0-9_-]", "", Path(dlg.get_filename()).stem))
        dlg.destroy()

    def _on_create_device(self, _btn):
        name = re.sub(r"[^a-zA-Z0-9_-]", "", self.entry_dev_name.get_text().strip())
        if not name:
            return
        kind = self.combo_dev_type.get_active_id() or "bus"
        state = core.load_state()

        if kind == "bus":
            ch = int(self.combo_dev_ch.get_active_id() or "2")
            ok, err = core.create_mixer_runtime(name, ch)
            if not ok:
                self._show_error("Error", err)
                return
            state["mixers"][name] = {"channels": ch}
            core.save_state(state)
            threading.Thread(target=core.reapply_all_routes, daemon=True).start()
        else:
            meta = {"type": kind, "autostart": False}
            if kind in ("wav", "sofa"):
                ir_path = self.entry_dev_path.get_text().strip()
                if not ir_path:
                    return
                meta["ir_path"] = ir_path
                meta["gain"] = self.spin_fx_gain.get_value()
                if kind == "sofa":
                    meta["angles"] = {k: int(sp.get_value()) for k, sp in self.sofa_angle_spins.items()}
                    meta["ch_gains"] = {k: round(sp.get_value(), 1) for k, sp in self.sofa_gain_spins.items()}
            elif kind == "eq":
                meta["eq_bands"] = [{**b, "gain": round(sp.get_value(), 1)} for b, sp in self.eq_spins]
            elif kind == "delay":
                meta["delay_ms"] = self.spin_delay.get_value()
            elif kind == "rnnoise":
                meta["vad"] = self.spin_rn_vad.get_value()
            elif kind == "deepfilter":
                meta["atten_db"] = self.spin_df_atten.get_value()
            elif kind == "compressor":
                meta["threshold"] = self.spin_comp_th.get_value()
                meta["ratio"] = self.spin_comp_ratio.get_value()
            elif kind == "limiter":
                meta["limit_db"] = self.spin_lim.get_value()

            try:
                conf_path = str(core.generate_fx_conf(name, kind, **meta))
            except Exception as e:
                self._show_error("Config error", str(e))
                return
            meta["path"] = conf_path
            core.set_fx_autostart(name, conf_path, False)
            state["effects"][name] = meta
            core.save_state(state)
            core.restart_fx_process(name, conf_path)
            threading.Thread(target=core.reapply_all_routes, daemon=True).start()

        self.entry_dev_name.set_text("")
        self.entry_dev_path.set_text("")
        self.combo_dev_type.set_active_id("bus")
        self.combo_dev_ch.set_active_id("2")
        self.spin_fx_gain.set_value(0.0)
        self.spin_delay.set_value(10.0)
        self.spin_rn_vad.set_value(50.0)
        if hasattr(self, "spin_df_atten"):
            self.spin_df_atten.set_value(100.0)
        self.spin_comp_th.set_value(-18.0)
        self.spin_comp_ratio.set_value(4.0)
        self.spin_lim.set_value(-1.0)
        self.fx_sofa_expander.set_expanded(False)
        self.refresh_all()

    def _on_edit_device(self, _btn):
        model, treeiter = self.dev_view.get_selection().get_selected()
        if not treeiter:
            return
        name, kind = model[treeiter][0], model[treeiter][1]
        state = core.load_state()
        self._loading_fx = True
        try:
            self.entry_dev_name.set_text(name)
            if kind == self._t("bus"):
                self.combo_dev_type.set_active_id("bus")
                self.combo_dev_ch.set_active_id(str(state.get("mixers", {}).get(name, {}).get("channels", 2)))
            else:
                info = state.get("effects", {}).get(name, {})
                fx_type = info.get("type", "wav")
                self.combo_dev_type.set_active_id(fx_type)
                if fx_type in ("wav", "sofa"):
                    self.entry_dev_path.set_text(info.get("ir_path", ""))
                    self.spin_fx_gain.set_value(float(info.get("gain", 0.0)))
                    if fx_type == "sofa":
                        for k, sp in self.sofa_angle_spins.items():
                            if k in info.get("angles", {}):
                                sp.set_value(info["angles"][k])
                        for k, sp in self.sofa_gain_spins.items():
                            sp.set_value(float(info.get("ch_gains", {}).get(k, -10.5 if k == "LFE" else 0.0)))
                        self.fx_sofa_expander.set_expanded(True)
                elif fx_type == "eq":
                    bands = {b["name"]: b["gain"] for b in info.get("eq_bands", [])}
                    for b, sp in self.eq_spins:
                        sp.set_value(float(bands.get(b["name"], 0.0)))
                elif fx_type == "delay":
                    self.spin_delay.set_value(float(info.get("delay_ms", 10.0)))
                elif fx_type == "rnnoise":
                    self.spin_rn_vad.set_value(float(info.get("vad", 50.0)))
                elif fx_type == "deepfilter":
                    self.spin_df_atten.set_value(float(info.get("atten_db", 100.0)))
                elif fx_type == "compressor":
                    self.spin_comp_th.set_value(float(info.get("threshold", -18.0)))
                    self.spin_comp_ratio.set_value(float(info.get("ratio", 4.0)))
                elif fx_type == "limiter":
                    self.spin_lim.set_value(float(info.get("limit_db", -1.0)))
        finally:
            self._loading_fx = False

    def _on_dev_selection_changed(self, selection):
        model, treeiter = selection.get_selected()
        if not treeiter:
            self.btn_dev_toggle.set_label(self._t("btn_start"))
            self.btn_dev_toggle.set_sensitive(False)
            return
        kind, status = model[treeiter][1], model[treeiter][3]
        if kind == self._t("bus"):
            self.btn_dev_toggle.set_label(self._t("btn_start"))
            self.btn_dev_toggle.set_sensitive(False)
            return
        self.btn_dev_toggle.set_sensitive(True)
        self.btn_dev_toggle.set_label(self._t("btn_stop") if status == self._t("running") else self._t("btn_start"))

    def _on_toggle_device(self, _btn):
        model, treeiter = self.dev_view.get_selection().get_selected()
        if not treeiter:
            return
        name, kind, conf_path = model[treeiter][0], model[treeiter][1], model[treeiter][5]
        if kind == self._t("bus"):
            return
        if core.is_fx_running(name):
            core.stop_fx_process(name)
        else:
            ok, err = core.start_fx_process(name, conf_path)
            if not ok:
                self._show_error("Start error", err)
            else:
                threading.Thread(target=core.reapply_all_routes, daemon=True).start()
        self.refresh_all()

    def _on_delete_device(self, _btn):
        model, treeiter = self.dev_view.get_selection().get_selected()
        if not treeiter:
            return
        name, kind = model[treeiter][0], model[treeiter][1]
        state = core.load_state()
        if kind == self._t("bus"):
            core.unload_mixer_runtime(name)
            core.remove_pw_mixer_conf(name)
            state["mixers"].pop(name, None)
        else:
            core.stop_fx_process(name)
            core.set_fx_autostart(name, "", False)
            Path(core.FX_CONF_DIR / f"{name}.conf").unlink(missing_ok=True)
            state["effects"].pop(name, None)
        core.save_state(state)
        self.refresh_all()

    # -------------------- Tab 3: Routes --------------------
    def _build_tab_routes(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(8)
        self._rt_syncing = False

        # Таблица: 1 строка = 1 правило на микшер (node, inputs_str, outputs_str, status)
        self.routes_store = Gtk.ListStore(str, str, str, str)
        self.routes_view = Gtk.TreeView(model=self.routes_store)
        self.routes_view.set_tooltip_column(1)
        for idx, col_key in enumerate(["col_name", "col_inputs", "col_outputs", "col_status"]):
            renderer = Gtk.CellRendererText()
            if idx in (0, 1, 2):
                renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            col = Gtk.TreeViewColumn(self._t(col_key), renderer, text=idx)
            col.set_resizable(True)
            if idx == 0:
                col.set_fixed_width(220)
                col.set_max_width(300)
            elif idx in (1, 2):
                col.set_expand(True)
            self.routes_view.append_column(col)

        sw_tbl = Gtk.ScrolledWindow()
        sw_tbl.set_vexpand(True)
        sw_tbl.set_min_content_height(120)
        sw_tbl.add(self.routes_view)
        box.pack_start(sw_tbl, True, True, 0)

        # Выбор микшера / эффекта / физического выхода
        self.combo_rt_target = Gtk.ComboBoxText()
        row_tgt, _ = self._make_row(self._t("lbl_target_node"), self.combo_rt_target)
        box.pack_start(row_tgt, False, False, 0)

        # Два вертикальных списка чекбоксов (Входы сверху, Выходы снизу)
        self.rt_in_store = Gtk.ListStore(bool, str, str)   # active, label, node_name
        self.rt_out_store = Gtk.ListStore(bool, str, str)  # active, label, node_name

        for sec_key, store, cb_toggle in [
            ("sec_rt_inputs", self.rt_in_store, self._on_rt_in_toggled),
            ("sec_rt_outputs", self.rt_out_store, self._on_rt_out_toggled),
        ]:
            frame = Gtk.Frame(label=self._t(sec_key))
            view = Gtk.TreeView(model=store)
            view.set_headers_visible(False)

            r_chk = Gtk.CellRendererToggle()
            r_chk.connect("toggled", cb_toggle)
            view.append_column(Gtk.TreeViewColumn("", r_chk, active=0))

            r_txt = Gtk.CellRendererText()
            r_txt.set_property("ellipsize", Pango.EllipsizeMode.END)
            c_txt = Gtk.TreeViewColumn("", r_txt, text=1)
            c_txt.set_expand(True)
            view.append_column(c_txt)

            sw = Gtk.ScrolledWindow()
            sw.set_min_content_height(110)
            sw.add(view)
            frame.add(sw)
            box.pack_start(frame, True, True, 0)

        btns = Gtk.Box(spacing=8)
        for key, cb in [
            ("btn_save", self._on_save_mixer_rule),
            ("btn_edit", self._on_edit_mixer_rule),
            ("btn_delete", self._on_delete_mixer_rule),
        ]:
            b = Gtk.Button(label=self._t(key))
            b.connect("clicked", cb)
            btns.pack_start(b, False, False, 0)
        btn_refresh = Gtk.Button(label=self._t("btn_refresh"))
        btn_refresh.connect("clicked", lambda *_: self.refresh_all())
        btns.pack_end(btn_refresh, False, False, 0)
        box.pack_start(btns, False, False, 0)

        self.routes_view.get_selection().connect("changed", self._on_rt_table_selected)
        self.combo_rt_target.connect("changed", self._on_rt_target_changed)
        self.notebook.append_page(box, Gtk.Label(label=self._t("tab_routes")))

    def _on_rt_table_selected(self, selection):
        if self._rt_syncing:
            return
        model, treeiter = selection.get_selected()
        if not treeiter:
            return
        node_name = model[treeiter][0]
        self._rt_syncing = True
        try:
            self.combo_rt_target.set_active_id(node_name)
        finally:
            self._rt_syncing = False
        self._refresh_rt_checkboxes()

    def _on_rt_target_changed(self, _combo):
        if self._rt_syncing:
            return
        self._refresh_rt_checkboxes()

    def _on_rt_in_toggled(self, _cell, path):
        target = self.combo_rt_target.get_active_id()
        if not target:
            return
        it = self.rt_in_store.get_iter(path)
        new_val = not self.rt_in_store[it][0]
        self.rt_in_store[it][0] = new_val
        core.link_node_to_sink_by_id(self.rt_in_store[it][2], target, new_val)

    def _on_rt_out_toggled(self, _cell, path):
        target = self.combo_rt_target.get_active_id()
        if not target:
            return
        out_node = target.replace("effect_input.", "effect_output.", 1) if target.startswith("effect_input.") else target
        it = self.rt_out_store.get_iter(path)
        new_val = not self.rt_out_store[it][0]
        self.rt_out_store[it][0] = new_val
        core.link_node_to_sink_by_id(out_node, self.rt_out_store[it][2], new_val)

    def _on_save_mixer_rule(self, _btn):
        node = self.combo_rt_target.get_active_id()
        if not node:
            return
        new_in = [row[2] for row in self.rt_in_store if row[0]]
        new_out = [row[2] for row in self.rt_out_store if row[0]]
        if not new_in and not new_out:
            msg = (
                "Select at least one input or output."
                if self.lang == "en"
                else "Отметьте хотя бы один вход или выход."
            )
            self._show_error(self._t("tab_routes"), msg)
            return

        state = core.load_state()
        kept_routes = [r for r in state.get("routes", []) if r.get("node") != node]
        kept_routes.append({
            "node": node,
            "inputs": new_in,
            "outputs": new_out,
            "method": "pw-link",
        })
        state["routes"] = kept_routes
        core.save_state(state)
        self._state = state
        self._refresh_rt_table()

    def _on_edit_mixer_rule(self, _btn):
        model, treeiter = self.routes_view.get_selection().get_selected()
        if not treeiter:
            return
        node = model[treeiter][0]
        self._rt_syncing = True
        try:
            self.combo_rt_target.set_active_id(node)
        finally:
            self._rt_syncing = False
        self._refresh_rt_checkboxes()

    def _on_delete_mixer_rule(self, _btn):
        model, treeiter = self.routes_view.get_selection().get_selected()
        if not treeiter:
            return
        node = model[treeiter][0]
        out_node = node.replace("effect_input.", "effect_output.", 1) if node.startswith("effect_input.") else node

        # 1. Разрываем все живые pw-link связи этого узла (даже если их нет в state.json)
        links = core.get_links_map()
        for s in list(links.get(node, {}).get("in", set())):
            core.link_node_to_sink_by_id(s, node, False)
        for d in list(links.get(out_node, {}).get("out", set())):
            core.link_node_to_sink_by_id(out_node, d, False)

        # 2. Удаляем сохранённое правило из state.json
        state = core.load_state()
        kept = []
        for r in state.get("routes", []):
            if r.get("node") == node:
                for s in r.get("inputs", []):
                    core.link_node_to_sink_by_id(s, node, False)
                for d in r.get("outputs", []):
                    core.link_node_to_sink_by_id(out_node, d, False)
            else:
                kept.append(r)
        state["routes"] = kept
        core.save_state(state)
        self._state = state
        self._refresh_rt_table()
        self._refresh_rt_checkboxes()

    def _refresh_rt_table(self):
        links = core.get_links_map()
        prev_sel = None
        m, ti = self.routes_view.get_selection().get_selected()
        if ti:
            prev_sel = m[ti][0]

        # Собираем сохранённые правила из state.json
        saved_map = {}
        for r in self._state.get("routes", []):
            if "node" not in r:
                continue
            saved_map[r["node"]] = {
                "in": set(r.get("inputs", [])),
                "out": set(r.get("outputs", [])),
            }

        # Объединяем с живыми связями всех маршрутизируемых узлов системы
        all_targets = set(saved_map.keys())
        routable = core.get_routable_nodes(self._nodes, self._state)
        for node in routable.keys():
            out_node = node.replace("effect_input.", "effect_output.", 1) if node.startswith("effect_input.") else node
            live_in = links.get(node, {}).get("in", set())
            live_out = links.get(out_node, {}).get("out", set())
            if live_in or live_out:
                all_targets.add(node)

        self._rt_syncing = True
        try:
            self.routes_store.clear()
            reselect = None
            for node in sorted(all_targets):
                out_node = node.replace("effect_input.", "effect_output.", 1) if node.startswith("effect_input.") else node
                cur_in = set(saved_map.get(node, {}).get("in", set())) | set(links.get(node, {}).get("in", set()))
                cur_out = set(saved_map.get(node, {}).get("out", set())) | set(links.get(out_node, {}).get("out", set()))
                ins = ", ".join(sorted(cur_in)) or "—"
                outs = ", ".join(sorted(cur_out)) or "—"
                is_active = (node in links) or (out_node in links)
                status = self._t("active") if is_active else self._t("offline")
                it = self.routes_store.append([node, ins, outs, status])
                if prev_sel and node == prev_sel:
                    reselect = it
            if reselect:
                self.routes_view.get_selection().select_iter(reselect)
        finally:
            self._rt_syncing = False

    def _refresh_rt_checkboxes(self):
        target = self.combo_rt_target.get_active_id()
        self.rt_in_store.clear()
        self.rt_out_store.clear()
        if not target:
            return
        out_node = target.replace("effect_input.", "effect_output.", 1) if target.startswith("effect_input.") else target
        links = core.get_links_map()
        cur_in = set(links.get(target, {}).get("in", set()))
        cur_out = set(links.get(out_node, {}).get("out", set()))

        for r in self._state.get("routes", []):
            if r.get("node") == target:
                cur_in.update(r.get("inputs", []))
                cur_out.update(r.get("outputs", []))

        for it in core.get_sources(self._nodes, exclude_node=target, active_mixers=self._active_mixers):
            self.rt_in_store.append([it["name"] in cur_in, f"[{it['tag']}] {it['label']}", it["name"]])
        for d in core.get_destinations(self._nodes, exclude_node=target):
            self.rt_out_store.append([d["name"] in cur_out, f"[{d['tag']}] {d['label']}", d["name"]])

    def refresh_routes_tab(self):
        self._rt_syncing = True
        try:
            prev_tgt = self.combo_rt_target.get_active_id()
            self.combo_rt_target.remove_all()
            targets = core.get_routable_nodes(self._nodes, self._state)
            for s in core.get_all_sinks(self._nodes):
                if s["name"] not in targets:
                    targets[s["name"]] = s
            for name in sorted(targets.keys()):
                desc = targets[name].get("desc") or name
                self.combo_rt_target.append(name, f"{desc} ({name})" if desc != name else name)
            if prev_tgt and prev_tgt in targets:
                self.combo_rt_target.set_active_id(prev_tgt)
            elif targets:
                self.combo_rt_target.set_active(0)
        finally:
            self._rt_syncing = False
        self._refresh_rt_table()
        self._refresh_rt_checkboxes()

    # -------------------- Tab 4: Presets --------------------
    def _build_tab_presets(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(8)

        self.presets_store = Gtk.ListStore(str, str)
        self.presets_view = Gtk.TreeView(model=self.presets_store)
        for idx, col_key in enumerate(["col_name", "col_default"]):
            col = Gtk.TreeViewColumn(self._t(col_key), Gtk.CellRendererText(), text=idx)
            col.set_expand(idx == 0)
            self.presets_view.append_column(col)
        self.presets_view.get_selection().connect("changed", self._on_preset_selection_changed)

        sw = Gtk.ScrolledWindow()
        sw.set_vexpand(True)
        sw.add(self.presets_view)
        box.pack_start(sw, True, True, 0)

        row = Gtk.Box(spacing=8)
        self.entry_preset_name = Gtk.Entry()
        self.entry_preset_name.set_placeholder_text(self._t("ph_preset"))
        self.entry_preset_name.set_hexpand(True)
        self.chk_preset_vols = Gtk.CheckButton(label=self._t("chk_preset_vols"))
        self.chk_preset_vols.set_active(True)
        row.pack_start(self.entry_preset_name, True, True, 0)
        row.pack_start(self.chk_preset_vols, False, False, 0)
        box.pack_start(row, False, False, 0)

        btns = Gtk.Box(spacing=8)
        self.btn_preset_default = Gtk.Button(label=self._t("btn_to_autostart"))
        self.btn_preset_default.connect("clicked", self._on_toggle_default_preset)
        for key, cb in [
            ("btn_save_current", self._on_save_preset),
            ("btn_apply", self._on_apply_preset),
        ]:
            b = Gtk.Button(label=self._t(key))
            b.connect("clicked", cb)
            btns.pack_start(b, False, False, 0)
        btns.pack_start(self.btn_preset_default, False, False, 0)
        btn_p_del = Gtk.Button(label=self._t("btn_delete"))
        btn_p_del.connect("clicked", self._on_delete_preset)
        btns.pack_start(btn_p_del, False, False, 0)
        box.pack_start(btns, False, False, 0)

        self.notebook.append_page(box, Gtk.Label(label=self._t("tab_presets")))

    def _on_preset_selection_changed(self, selection):
        model, treeiter = selection.get_selected()
        if not treeiter:
            self.btn_preset_default.set_label(self._t("btn_to_autostart"))
            self.btn_preset_default.set_sensitive(False)
            return
        self.btn_preset_default.set_sensitive(True)
        is_def = model[treeiter][1] == self._t("yes")
        self.btn_preset_default.set_label(self._t("btn_from_autostart") if is_def else self._t("btn_to_autostart"))

    def _on_save_preset(self, _btn):
        name = self.entry_preset_name.get_text().strip()
        if not name:
            model, treeiter = self.presets_view.get_selection().get_selected()
            if treeiter:
                name = model[treeiter][0]
        if not name:
            return
        ok, res = core.save_preset(name, self.chk_preset_vols.get_active())
        if not ok:
            self._show_error("Preset error", res)
            return
        self.entry_preset_name.set_text("")
        self.refresh_presets_tab()

    def _on_apply_preset(self, _btn):
        model, treeiter = self.presets_view.get_selection().get_selected()
        if not treeiter:
            return
        ok, err = core.apply_preset(model[treeiter][0])
        if not ok:
            self._show_error("Preset error", err)
        self.refresh_all()

    def _on_toggle_default_preset(self, _btn):
        model, treeiter = self.presets_view.get_selection().get_selected()
        if not treeiter:
            return
        name, is_def = model[treeiter][0], model[treeiter][1] == self._t("yes")
        ok, err = core.set_default_preset(None if is_def else name)
        if not ok:
            self._show_error("Autostart error", err)
        self.refresh_presets_tab()

    def _on_delete_preset(self, _btn):
        model, treeiter = self.presets_view.get_selection().get_selected()
        if not treeiter:
            return
        core.delete_preset(model[treeiter][0])
        self.refresh_presets_tab()

    def refresh_presets_tab(self):
        model, treeiter = self.presets_view.get_selection().get_selected()
        prev_name = model[treeiter][0] if treeiter else None
        self.presets_store.clear()
        default_p = core.get_default_preset()
        reselect = None
        for name in core.list_presets():
            it = self.presets_store.append([name, self._t("yes") if name == default_p else self._t("no")])
            if prev_name and name == prev_name:
                reselect = it
        if reselect:
            self.presets_view.get_selection().select_iter(reselect)
        elif len(self.presets_store) > 0:
            self.presets_view.get_selection().select_path(0)
        else:
            self._on_preset_selection_changed(self.presets_view.get_selection())

    # -------------------- General refresh --------------------
    def refresh_all(self):
        self._state = core.sync_state()
        self._nodes = core.pw_dump()
        self._active_mixers = core.get_active_mixers(self._nodes, self._state)

        self.dev_store.clear()
        all_names = set(self._active_mixers.keys()) | set(self._state.get("mixers", {}).keys())
        for f in core.PW_CONF_DIR.glob("98-pwm-*.conf"):
            all_names.add(f.stem.replace("98-pwm-", "", 1))
        for m in sorted(all_names):
            ch = self._active_mixers.get(m, {}).get("channels") or self._state.get("mixers", {}).get(m, {}).get("channels", 2)
            status = self._t("active") if m in self._active_mixers else self._t("only_conf")
            persist = self._t("yes") if (core.PW_CONF_DIR / f"98-pwm-{m}.conf").exists() else self._t("no")
            self.dev_store.append([m, self._t("bus"), f"{ch}ch", status, persist, ""])

        for name, info in sorted(self._state.get("effects", {}).items()):
            fx_type = info.get("type", "wav")
            conf_path = info.get("path", "")
            missing = fx_type in core.LADSPA_PLUGINS and not core.find_ladspa_plugin(fx_type)
            status = self._t("missing_plugin") if missing else (self._t("running") if core.is_fx_running(name) else self._t("stopped"))
            auto = self._t("yes") if core.fx_autostart_path(name).exists() else self._t("no")
            self.dev_store.append([name, fx_type.upper(), conf_path, status, auto, conf_path])

        if len(self.dev_store) > 0:
            sel = self.dev_view.get_selection()
            if not sel.get_selected()[1]:
                sel.select_path(0)
        self._on_dev_selection_changed(self.dev_view.get_selection())

        self.refresh_overview_tab()
        self.refresh_routes_tab()
        self.refresh_presets_tab()
