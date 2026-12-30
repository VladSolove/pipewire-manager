"""
core.py — PipeWire & WirePlumber backend for pipewire-manager.
No UI dependencies.
"""
import json
import re
import subprocess
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
HOME = Path.home()
CFG_DIR = HOME / ".config" / "pipewire-manager"
STATE_FILE = CFG_DIR / "state.json"
PRESETS_DIR = CFG_DIR / "presets"
IGNORE_FILE = CFG_DIR / "ignore.txt"
FX_CONF_DIR = CFG_DIR / "fx"
PW_CONF_DIR = HOME / ".config" / "pipewire" / "pipewire.conf.d"
WP_CONF_DIR = HOME / ".config" / "wireplumber" / "wireplumber.conf.d"
SYSTEMD_USER_DIR = HOME / ".config" / "systemd" / "user"

POS_2CH = ["FL", "FR"]
POS_6CH = ["FL", "FR", "FC", "LFE", "RL", "RR"]
POS_8CH = ["FL", "FR", "FC", "LFE", "RL", "RR", "SL", "SR"]

CHANNEL_MAPS_PA = {
    2: "front-left,front-right",
    6: "front-left,front-right,front-center,lfe,rear-left,rear-right",
    8: "front-left,front-right,front-center,lfe,rear-left,rear-right,side-left,side-right",
}

CHANNEL_POS_PW = {
    2: "[ FL FR ]",
    6: "[ FL FR FC LFE RL RR ]",
    8: "[ FL FR FC LFE RL RR SL SR ]",
}

# Стандартные 5 полос параметрического EQ
DEFAULT_EQ_BANDS = [
    {"name": "eq1", "label": "bq_lowshelf",  "freq": 100.0,  "q": 0.7, "gain": 0.0},
    {"name": "eq2", "label": "bq_peaking",   "freq": 350.0,  "q": 1.0, "gain": 0.0},
    {"name": "eq3", "label": "bq_peaking",   "freq": 1000.0, "q": 1.0, "gain": 0.0},
    {"name": "eq4", "label": "bq_peaking",   "freq": 3500.0, "q": 1.0, "gain": 0.0},
    {"name": "eq5", "label": "bq_highshelf", "freq": 8000.0, "q": 0.7, "gain": 0.0},
]

# Карта внешних LADSPA плагинов
LADSPA_PLUGINS = {
    "rnnoise":    ("librnnoise_ladspa.so", "noise_suppressor_stereo"),
    "deepfilter": ("libdeep_filter_ladspa.so", "deep_filter_stereo"),
    "compressor": ("sc4_1882.so", "sc4"),
    "limiter":    ("fast_lookahead_limiter_1913.so", "fastLookaheadLimiter"),
}


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def find_ladspa_plugin(kind):
    entry = LADSPA_PLUGINS.get(kind)
    if not entry:
        return None
    so_name, _label = entry
    candidates = [
        APP_DIR / so_name,
        APP_DIR / "plugins" / so_name,
        Path("/usr/lib/ladspa") / so_name,
        Path("/usr/local/lib/ladspa") / so_name,
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    return None


def get_available_fx_types():
    """Возвращает список доступных типов эффектов: встроенные всегда + найденные LADSPA."""
    types = [
        ("bus", "Виртуальная шина (null-sink)"),
        ("wav", "Конвольвер (.wav IR)"),
        ("sofa", "HRTF / Пространственный звук (.sofa)"),
        ("eq", "Эквалайзер (5-полосный builtin)"),
        ("delay", "Дилей / Задержка (builtin)"),
    ]
    if find_ladspa_plugin("rnnoise"):
        types.append(("rnnoise", "Шумоподавитель (RNNoise)"))
    if find_ladspa_plugin("deepfilter"):
        types.append(("deepfilter", "Шумоподавитель (DeepFilterNet)"))
    if find_ladspa_plugin("compressor"):
        types.append(("compressor", "Компрессор (SC4 LADSPA)"))
    if find_ladspa_plugin("limiter"):
        types.append(("limiter", "Лимитер (Fast Lookahead LADSPA)"))
    return types


def init_env():
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    PRESETS_DIR.mkdir(parents=True, exist_ok=True)
    FX_CONF_DIR.mkdir(parents=True, exist_ok=True)
    PW_CONF_DIR.mkdir(parents=True, exist_ok=True)
    WP_CONF_DIR.mkdir(parents=True, exist_ok=True)
    if not STATE_FILE.exists():
        STATE_FILE.write_text(
            json.dumps({"mixers": {}, "effects": {}, "routes": []}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    if not IGNORE_FILE.exists():
        IGNORE_FILE.write_text(
            "# Add node or application names to hide from sources (one per line)\n",
            encoding="utf-8",
        )
    sync_state()


def load_state():
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    data.setdefault("mixers", {})
    data.setdefault("effects", {})
    data.setdefault("routes", [])
    return data


def save_state(state):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


def sync_state():
    """Сверяет state.json с реальными файлами на диске и активными узлами PipeWire."""
    state = load_state()
    changed = False
    nodes = pw_dump()
    active_sinks = set()
    for obj in nodes:
        if obj.get("type") == "PipeWire:Interface:Node":
            props = (obj.get("info") or {}).get("props") or {}
            if props.get("media.class") == "Audio/Sink":
                nname = props.get("node.name") or ""
                if nname:
                    active_sinks.add(nname)

    # Очистка удалённых вручную эффектов
    for name in list(state.get("effects", {}).keys()):
        info = state["effects"][name]
        conf_path = Path(info.get("path", FX_CONF_DIR / f"{name}.conf"))
        if not conf_path.is_file():
            state["effects"].pop(name, None)
            unit = SYSTEMD_USER_DIR / _fx_unit_name(name)
            wants = SYSTEMD_USER_DIR / "default.target.wants" / _fx_unit_name(name)
            if wants.is_symlink() or wants.exists():
                wants.unlink(missing_ok=True)
            if unit.exists():
                unit.unlink(missing_ok=True)
            changed = True

    # Очистка шин, которых нет ни в 98-*.conf, ни среди активных null-sink
    for name in list(state.get("mixers", {}).keys()):
        conf_file = PW_CONF_DIR / f"98-pwm-{name}.conf"
        if not conf_file.is_file() and name not in active_sinks:
            state["mixers"].pop(name, None)
            changed = True

    if changed:
        save_state(state)
    return state


def load_ignores():
    pats = []
    if IGNORE_FILE.exists():
        for line in IGNORE_FILE.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                pats.append(s.lower())
    return pats


def is_ignored(name, label="", ignores=None):
    if ignores is None:
        ignores = load_ignores()
    ln = (name or "").lower()
    ll = (label or "").lower()
    return any(p in ln or p in ll for p in ignores)


def pw_dump():
    r = run(["pw-dump"])
    if r.returncode != 0 or not r.stdout.strip():
        return []
    try:
        return json.loads(r.stdout)
    except Exception:
        return []


def get_node_id(node_name, nodes=None):
    if nodes is None:
        nodes = pw_dump()
    for obj in nodes:
        if obj.get("type") == "PipeWire:Interface:Node":
            props = (obj.get("info") or {}).get("props") or {}
            if props.get("node.name") == node_name:
                return obj.get("id")
    return None


def set_node_params_live(node_name, params_dict, nodes=None):
    """Меняет control-параметры filter-chain на лету через pw-cli set-param."""
    nid = get_node_id(node_name, nodes)
    if nid is None:
        nid = get_node_id(node_name, pw_dump())
    if nid is None or not params_dict:
        return False, f"Узел {node_name} не найден"
    items = []
    for k, v in params_dict.items():
        items.append(f'"{k}" {float(v)}')
    payload = f'{{ params = [ {" ".join(items)} ] }}'
    r = run(["pw-cli", "set-param", str(nid), "Props", payload])
    ok = r.returncode == 0
    msg = (r.stderr or r.stdout or "").strip()
    if not ok:
        print(f"[live param error] {node_name} (#{nid}): {msg}")
    return ok, msg


def get_ports_with_ids(direction="-o"):
    """Возвращает список (port_id, port_name) из pw-link -o/-i -I."""
    r = run(["pw-link", direction, "-I"])
    if r.returncode != 0:
        return []
    res = []
    for line in r.stdout.splitlines():
        s = line.strip()
        if not s:
            continue
        m = re.match(r"^(\d+)\s+(.+)$", s)
        if m:
            res.append((m.group(1), m.group(2).strip()))
    return res


def get_links_map():
    """Строит карту связей {node_name: {'in': set(), 'out': set()}} из pw-link -l."""
    r = run(["pw-link", "-l"])
    links = {}
    if r.returncode != 0:
        return links
    cur_node = None
    for line in r.stdout.splitlines():
        if not line.strip():
            continue
        if not line.startswith(" "):
            cur_node = line.strip().split(":", 1)[0]
            links.setdefault(cur_node, {"in": set(), "out": set()})
        elif cur_node:
            s = line.strip()
            if s.startswith("|->"):
                peer = s[3:].strip().split(":", 1)[0]
                if peer and peer != cur_node:
                    links[cur_node]["out"].add(peer)
                    links.setdefault(peer, {"in": set(), "out": set()})["in"].add(cur_node)
            elif s.startswith("|<-"):
                peer = s[3:].strip().split(":", 1)[0]
                if peer and peer != cur_node:
                    links[cur_node]["in"].add(peer)
                    links.setdefault(peer, {"in": set(), "out": set()})["out"].add(cur_node)
    return links


def get_active_mixers(nodes=None, state=None):
    if nodes is None:
        nodes = pw_dump()
    if state is None:
        state = load_state()
    known = set(state.get("mixers", {}).keys())
    result = {}
    for obj in nodes:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("media.class") != "Audio/Sink":
            continue
        nname = props.get("node.name") or ""
        if not nname:
            continue
        factory = props.get("factory.name") or ""
        if factory == "support.null-audio-sink" or nname in known:
            ch = int(
                props.get("audio.channels")
                or state.get("mixers", {}).get(nname, {}).get("channels", 2)
            )
            desc = props.get("node.description") or nname
            result[nname] = {"name": nname, "channels": ch, "desc": desc}
    return result


def get_routable_nodes(nodes=None, state=None):
    """Возвращает все аудио-узлы системы: шины, эффекты, физические выходы и входы."""
    if nodes is None:
        nodes = pw_dump()
    if state is None:
        state = load_state()
    result = dict(get_active_mixers(nodes, state))
    effects = state.get("effects", {})
    for obj in nodes:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        nname = props.get("node.name") or ""
        if not nname or nname in result:
            continue
        mclass = props.get("media.class") or ""
        if nname.startswith("effect_input."):
            fx_name = nname.split(".", 1)[1]
            ch = int(props.get("audio.channels") or (8 if effects.get(fx_name, {}).get("type") == "sofa" else 2))
            desc = props.get("node.description") or nname
            result[nname] = {"name": nname, "channels": ch, "desc": desc}
        elif mclass in ("Audio/Sink", "Audio/Source"):
            ch = int(props.get("audio.channels") or 2)
            desc = props.get("node.description") or props.get("application.name") or nname
            result[nname] = {"name": nname, "channels": ch, "desc": desc}
    return result


def get_all_sinks(nodes=None):
    if nodes is None:
        nodes = pw_dump()
    result = []
    for obj in nodes:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("media.class") != "Audio/Sink":
            continue
        nname = props.get("node.name") or ""
        if not nname:
            continue
        ch = int(props.get("audio.channels") or 2)
        desc = props.get("node.description") or nname
        result.append({"name": nname, "channels": ch, "desc": desc})
    return sorted(result, key=lambda x: x["name"])


def get_sources(nodes=None, exclude_node=None, active_mixers=None):
    if nodes is None:
        nodes = pw_dump()
    if active_mixers is None:
        active_mixers = get_active_mixers(nodes)
    ignores = load_ignores()
    items = []
    seen = set()
    for obj in nodes:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        mclass = props.get("media.class") or ""
        nname = props.get("node.name") or ""
        if not nname or nname == exclude_node:
            continue
        if mclass not in ("Stream/Output/Audio", "Audio/Source") and not (
            mclass == "Audio/Sink" and nname in active_mixers
        ) and not nname.startswith("effect_output."):
            continue
        label = props.get("application.name") or props.get("node.description") or nname
        if is_ignored(nname, label, ignores):
            continue
        if nname in seen:
            continue
        seen.add(nname)
        if mclass == "Audio/Source":
            tag = "MIC"
        elif mclass == "Audio/Sink":
            tag = "BUS"
        elif nname.startswith("effect_output."):
            tag = "FX"
        else:
            tag = "APP"
        items.append({"name": nname, "label": label, "tag": tag})
    return sorted(items, key=lambda x: (x["tag"], x["label"].lower()))


def get_destinations(nodes=None, exclude_node=None):
    if nodes is None:
        nodes = pw_dump()
    items = []
    seen = set()
    for obj in nodes:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        mclass = props.get("media.class") or ""
        nname = props.get("node.name") or ""
        if not nname or nname == exclude_node or nname in seen:
            continue
        if mclass not in ("Audio/Sink", "Stream/Input/Audio"):
            continue
        seen.add(nname)
        label = props.get("application.name") or props.get("node.description") or nname
        tag = "APP" if mclass == "Stream/Input/Audio" else "SINK"
        items.append({"name": nname, "label": label, "tag": tag})
    return sorted(items, key=lambda x: (x["tag"], x["label"].lower()))


def get_sink_inputs():
    r = run(["pactl", "list", "sink-inputs"])
    if r.returncode != 0:
        return []
    sink_map = {}
    rs = run(["pactl", "list", "short", "sinks"])
    if rs.returncode == 0:
        for line in rs.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                sink_map[parts[0]] = parts[1]

    items = []
    cur = None
    for line in r.stdout.splitlines():
        m = re.match(r"^Sink Input #(\d+)", line)
        if m:
            if cur:
                items.append(cur)
            cur = {"id": m.group(1), "app_name": "", "node_name": "", "sink_id": "", "sink_name": "", "volume": 100, "mute": False}
            continue
        if cur is None:
            continue
        s = line.strip()
        if s.startswith("Sink:"):
            sid = s.split(":", 1)[1].strip()
            cur["sink_id"] = sid
            cur["sink_name"] = sink_map.get(sid, sid)
        elif s.startswith("Mute:"):
            cur["mute"] = "yes" in s.lower()
        elif s.startswith("Volume:"):
            mv = re.search(r"(\d+)%", s)
            if mv:
                cur["volume"] = int(mv.group(1))
        elif "application.name =" in s:
            m2 = re.search(r'=\s*"(.*)"', s)
            if m2:
                cur["app_name"] = m2.group(1)
        elif "node.name =" in s:
            m2 = re.search(r'=\s*"(.*)"', s)
            if m2:
                cur["node_name"] = m2.group(1)
    if cur:
        items.append(cur)
    return items


def get_pactl_devices(kind="sinks"):
    """kind: 'sinks' или 'sources'. Возвращает имя, громкость (%), mute."""
    r = run(["pactl", "list", kind])
    if r.returncode != 0:
        return []
    header = "Sink #" if kind == "sinks" else "Source #"
    items = []
    cur = None
    for line in r.stdout.splitlines():
        if line.startswith(header):
            if cur:
                items.append(cur)
            cur = {"name": "", "desc": "", "volume": 100, "mute": False}
            continue
        if cur is None:
            continue
        s = line.strip()
        if s.startswith("Name:"):
            cur["name"] = s.split(":", 1)[1].strip()
        elif s.startswith("Description:"):
            cur["desc"] = s.split(":", 1)[1].strip()
        elif s.startswith("Mute:"):
            cur["mute"] = "yes" in s.lower()
        elif s.startswith("Volume:"):
            mv = re.search(r"(\d+)%", s)
            if mv:
                cur["volume"] = int(mv.group(1))
    if cur:
        items.append(cur)
    return [x for x in items if x["name"] and not x["name"].endswith(".monitor")]


def set_volume(kind, target, percent):
    pct = f"{max(0, min(150, int(percent)))}%"
    if kind == "sink":
        run(["pactl", "set-sink-volume", str(target), pct])
    elif kind == "source":
        run(["pactl", "set-source-volume", str(target), pct])
    elif kind == "sink-input":
        run(["pactl", "set-sink-input-volume", str(target), pct])


def set_mute(kind, target, muted):
    val = "1" if muted else "0"
    if kind == "sink":
        run(["pactl", "set-sink-mute", str(target), val])
    elif kind == "source":
        run(["pactl", "set-source-mute", str(target), val])
    elif kind == "sink-input":
        run(["pactl", "set-sink-input-mute", str(target), val])


def create_mixer_runtime(name, ch):
    ch = int(ch)
    cmap = CHANNEL_MAPS_PA.get(ch, CHANNEL_MAPS_PA[2])
    r = run([
        "pactl", "load-module", "module-null-sink",
        f"sink_name={name}",
        f"channels={ch}",
        f"channel_map={cmap}",
        f"sink_properties=device.description={name}",
    ])
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "Unknown pactl error").strip()
    run(["pactl", "set-sink-mute", name, "0"])
    run(["pactl", "set-sink-volume", name, "100%"])
    time.sleep(0.15)
    return True, ""


def unload_mixer_runtime(name):
    r = run(["pactl", "list", "short", "modules"])
    if r.returncode != 0:
        return
    needle = f"sink_name={name}"
    for line in r.stdout.splitlines():
        if needle in line:
            run(["pactl", "unload-module", line.split()[0]])
    time.sleep(0.1)


def write_pw_mixer_conf(name: str, channels: int = 2) -> Path:
    """Создаёт изолированный drop-in 98-pwm-<name>.conf с валидацией через /tmp и spa-json-dump."""
    import re
    import shutil
    import tempfile

    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError(f"Invalid mixer name: {name!r}")

    pw_conf_dir = Path.home() / ".config/pipewire/pipewire.conf.d"
    pos = "[ FL FR ]" if channels == 2 else "[ FL FR FC LFE RL RR SL SR ]"
    content = f"""context.objects = [
    {{
        factory = adapter
        args = {{
            factory.name            = support.null-audio-sink
            node.name               = "{name}"
            node.description        = "{name}"
            media.class             = Audio/Sink
            audio.position          = {pos}
            monitor.channel-volumes = true
        }}
    }}
]
"""
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".conf", prefix=f"pwm-{name}-", dir="/tmp", delete=False, encoding="utf-8"
    ) as f:
        tmp_path = Path(f.name)
        f.write(content)

    try:
        if shutil.which("spa-json-dump"):
            chk = subprocess.run(
                ["spa-json-dump", str(tmp_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            if chk.returncode != 0:
                raise RuntimeError(f"SPA-JSON syntax error:\n{chk.stderr.strip()}")

        pw_conf_dir.mkdir(parents=True, exist_ok=True)
        target = pw_conf_dir / f"98-pwm-{name}.conf"
        shutil.move(str(tmp_path), str(target))
        return target
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

def remove_pw_mixer_conf(name):
    (PW_CONF_DIR / f"98-pwm-{name}.conf").unlink(missing_ok=True)


def safe_wp_name(app_name):
    s = re.sub(r"[^a-z0-9_-]", "", app_name.lower().replace(" ", "-"))
    return s or "app"


def write_wp_app_rule(app_name, target):
    WP_CONF_DIR.mkdir(parents=True, exist_ok=True)
    fname = WP_CONF_DIR / f"51-pwm-{safe_wp_name(app_name)}.conf"
    content = f"""monitor.rules = [
  {{
    matches = [
      {{ application.name = "{app_name}" }}
    ]
    actions = {{
      update-props = {{
        target.object = "{target}"
        node.dont-fallback = true
      }}
    }}
  }}
]
"""
    fname.write_text(content, encoding="utf-8")
    run(["systemctl", "--user", "restart", "wireplumber"])


def remove_wp_app_rule(app_name):
    fname = WP_CONF_DIR / f"51-pwm-{safe_wp_name(app_name)}.conf"
    if fname.exists():
        fname.unlink()
        run(["systemctl", "--user", "restart", "wireplumber"])


def list_wp_rules():
    if not WP_CONF_DIR.is_dir():
        return []
    res = []
    for f in sorted(WP_CONF_DIR.glob("51-pwm-*.conf")):
        text = f.read_text(encoding="utf-8", errors="ignore")
        m_app = re.search(r'application\.name\s*=\s*"([^"]+)"', text)
        m_tgt = re.search(r'target\.object\s*=\s*"([^"]+)"', text)
        app = m_app.group(1) if m_app else f.stem.replace("51-pwm-", "", 1)
        target = m_tgt.group(1) if m_tgt else "—"
        res.append({"app": app, "target": target, "file": f.name, "path": str(f)})
    return res


def delete_wp_rule(path):
    p = Path(path)
    if p.exists():
        p.unlink()
        run(["systemctl", "--user", "restart", "wireplumber"])
        return True
    return False


def move_sink_input(stream_id, target_sink):
    r = run(["pactl", "move-sink-input", str(stream_id), target_sink])
    return r.returncode == 0, (r.stderr or r.stdout or "").strip()


def link_node_to_sink_by_id(src, dst, enable):
    """Связывает все порты src -> dst по числовым ID (корректно работает даже для нескольких узлов с одним именем)."""
    out_ports = get_ports_with_ids("-o")
    in_ports = get_ports_with_ids("-i")

    s_ports = [(pid, pname) for pid, pname in out_ports if pname.startswith(f"{src}:")]
    d_ports = [(pid, pname) for pid, pname in in_ports if pname.startswith(f"{dst}:")]
    if not s_ports or not d_ports:
        return

    s_map = {}
    for pid, pname in s_ports:
        suffix = pname.split(":", 1)[1]
        s_map.setdefault(suffix, []).append(pid)

    d_map = {}
    for pid, pname in d_ports:
        suffix = pname.split(":", 1)[1]
        d_map.setdefault(suffix, []).append(pid)

    op_prefix = "output"
    if any(k.startswith("monitor_") for k in s_map):
        op_prefix = "monitor"
    elif any(k.startswith("capture_") for k in s_map):
        op_prefix = "capture"

    ip_prefix = "playback"
    if not any(k.startswith("playback_") for k in d_map) and any(k.startswith("input_") for k in d_map):
        ip_prefix = "input"

    mono_ids = s_map.get(f"{op_prefix}_MONO", [])
    if mono_ids:
        for ch in POS_2CH:
            t_ids = d_map.get(f"{ip_prefix}_{ch}", [])
            for spid in mono_ids:
                for tpid in t_ids:
                    run(["pw-link", spid, tpid] if enable else ["pw-link", "-d", spid, tpid])
        return

    for ch in POS_8CH:
        s_ids = s_map.get(f"{op_prefix}_{ch}", [])
        t_ids = d_map.get(f"{ip_prefix}_{ch}", [])
        if s_ids and t_ids:
            for spid in s_ids:
                for tpid in t_ids:
                    run(["pw-link", spid, tpid] if enable else ["pw-link", "-d", spid, tpid])


def _fx_unit_name(name):
    return f"pwm-fx-{name}.service"


def _fx_unit_path(name):
    return SYSTEMD_USER_DIR / _fx_unit_name(name)


def _ensure_fx_unit(name, conf_path):
    SYSTEMD_USER_DIR.mkdir(parents=True, exist_ok=True)
    src = Path(conf_path).expanduser().resolve()
    content = f"""[Unit]
Description=pipewire-manager filter-chain ({name})
After=pipewire.service
Requires=pipewire.service

[Service]
Type=simple
ExecStart=/usr/bin/pipewire -c "{src}"
Restart=on-failure
RestartSec=2

[Install]
WantedBy=default.target
"""
    _fx_unit_path(name).write_text(content, encoding="utf-8")
    run(["systemctl", "--user", "daemon-reload"])


def is_fx_running(name):
    return run(["systemctl", "--user", "is-active", "--quiet", _fx_unit_name(name)]).returncode == 0


def start_fx_process(name, conf_path):
    src = Path(conf_path).expanduser().resolve()
    if not src.is_file():
        return False, f"Файл не найден: {src}"
    _ensure_fx_unit(name, src)
    r = run(["systemctl", "--user", "start", _fx_unit_name(name)])
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "systemctl start error").strip()
    time.sleep(0.15)
    return True, ""


def stop_fx_process(name):
    run(["systemctl", "--user", "stop", _fx_unit_name(name)])


def expand_route_pairs(routes):
    """Разворачивает старый (src/dst) и новый (node/inputs/outputs) форматы в пары (src, dst)."""
    pairs = []
    for r in routes:
        if r.get("method") != "pw-link":
            continue
        if "node" in r:
            node = r["node"]
            out_node = node.replace("effect_input.", "effect_output.", 1) if node.startswith("effect_input.") else node
            for s in r.get("inputs", []):
                pairs.append((s, node))
            for d in r.get("outputs", []):
                pairs.append((out_node, d))
        elif "src" in r and "dst" in r:
            pairs.append((r["src"], r["dst"]))
    return pairs


def reapply_all_routes(timeout=5.0):
    """Ждёт появления портов и применяет все сохранённые pw-link маршруты."""
    pairs = expand_route_pairs(load_state().get("routes", []))
    if not pairs:
        return
    deadline = time.time() + timeout
    while time.time() < deadline:
        outs = run(["pw-link", "-o"]).stdout
        ins = run(["pw-link", "-i"]).stdout
        if all((f"{s}:" in outs) and (f"{d}:" in ins) for s, d in pairs):
            break
        time.sleep(0.25)
    for s, d in pairs:
        link_node_to_sink_by_id(s, d, True)


def relink_fx_routes(name, timeout=5.0):
    """Ждёт появления портов эффекта и восстанавливает его pw-link маршруты."""
    in_node = f"effect_input.{name}"
    out_node = f"effect_output.{name}"
    pairs = [
        (s, d) for s, d in expand_route_pairs(load_state().get("routes", []))
        if s in (in_node, out_node) or d in (in_node, out_node)
    ]
    if not pairs:
        return
    deadline = time.time() + timeout
    while time.time() < deadline:
        outs = run(["pw-link", "-o"]).stdout
        ins = run(["pw-link", "-i"]).stdout
        if all((f"{s}:" in outs) and (f"{d}:" in ins) for s, d in pairs):
            break
        time.sleep(0.25)
    for s, d in pairs:
        link_node_to_sink_by_id(s, d, True)


def restart_fx_process(name, conf_path):
    if is_fx_running(name):
        _ensure_fx_unit(name, conf_path)
        r = run(["systemctl", "--user", "restart", _fx_unit_name(name)])
        if r.returncode != 0:
            return False, (r.stderr or r.stdout or "systemctl restart error").strip()
        time.sleep(0.15)
    return True, ""


def fx_autostart_path(name):
    return SYSTEMD_USER_DIR / "default.target.wants" / _fx_unit_name(name)


def set_fx_autostart(name, conf_path, enable):
    old_pw = PW_CONF_DIR / f"99-pwm-fx-{name}.conf"
    if old_pw.is_symlink() or old_pw.exists():
        old_pw.unlink(missing_ok=True)
    if enable:
        src = Path(conf_path).expanduser().resolve()
        if not src.is_file():
            return False, f"Файл не найден: {src}"
        _ensure_fx_unit(name, src)
        r = run(["systemctl", "--user", "enable", _fx_unit_name(name)])
        if r.returncode != 0:
            return False, (r.stderr or r.stdout or "systemctl enable error").strip()
        return True, ""
    else:
        if _fx_unit_path(name).exists():
            run(["systemctl", "--user", "disable", _fx_unit_name(name)])
        return True, ""


def generate_fx_conf(name, fx_type, **kw):
    """Универсальный генератор filter-chain: wav, sofa, eq, delay, rnnoise, compressor, limiter."""
    FX_CONF_DIR.mkdir(parents=True, exist_ok=True)
    out_conf = FX_CONF_DIR / f"{name}.conf"
    base_modules = """  { name = libpipewire-module-protocol-native }
  { name = libpipewire-module-client-node }
  { name = libpipewire-module-adapter }
"""
    gain = float(kw.get("gain", 0.0))

    if fx_type == "sofa":
        ir = str(Path(kw["ir_path"]).expanduser().resolve())
        default_angles = {"FL": 45.0, "FR": 315.0, "FC": 0.0, "LFE": 0.0, "RL": 135.0, "RR": 225.0, "SL": 90.0, "SR": 270.0}
        ang = {k: float((kw.get("angles") or {}).get(k, v)) % 360.0 for k, v in default_angles.items()}
        default_cg = {"FL": 0.0, "FR": 0.0, "FC": 0.0, "RL": 0.0, "RR": 0.0, "SL": 0.0, "SR": 0.0, "LFE": -10.5}
        cg = {k: round(10.0 ** ((gain + float((kw.get("ch_gains") or {}).get(k, v))) / 20.0), 4) for k, v in default_cg.items()}
        filter_module = f"""  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "7.1 SOFA Spatializer ({name})"
      media.name       = "7.1 SOFA Spatializer ({name})"
      filter.graph = {{
        nodes = [
          {{ type = sofa label = spatializer name = spFL_{name} config = {{ filename = "{ir}" }} control = {{ "Azimuth" = {ang['FL']} "Elevation" = 0.0 "Radius" = 3.0 }} }}
          {{ type = sofa label = spatializer name = spFR_{name} config = {{ filename = "{ir}" }} control = {{ "Azimuth" = {ang['FR']} "Elevation" = 0.0 "Radius" = 3.0 }} }}
          {{ type = sofa label = spatializer name = spFC_{name} config = {{ filename = "{ir}" }} control = {{ "Azimuth" = {ang['FC']} "Elevation" = 0.0 "Radius" = 3.0 }} }}
          {{ type = sofa label = spatializer name = spRL_{name} config = {{ filename = "{ir}" }} control = {{ "Azimuth" = {ang['RL']} "Elevation" = 0.0 "Radius" = 3.0 }} }}
          {{ type = sofa label = spatializer name = spRR_{name} config = {{ filename = "{ir}" }} control = {{ "Azimuth" = {ang['RR']} "Elevation" = 0.0 "Radius" = 3.0 }} }}
          {{ type = sofa label = spatializer name = spSL_{name} config = {{ filename = "{ir}" }} control = {{ "Azimuth" = {ang['SL']} "Elevation" = 0.0 "Radius" = 3.0 }} }}
          {{ type = sofa label = spatializer name = spSR_{name} config = {{ filename = "{ir}" }} control = {{ "Azimuth" = {ang['SR']} "Elevation" = 0.0 "Radius" = 3.0 }} }}
          {{ type = sofa label = spatializer name = spLFE_{name} config = {{ filename = "{ir}" }} control = {{ "Azimuth" = {ang['LFE']} "Elevation" = -60.0 "Radius" = 3.0 }} }}
          {{ type = builtin label = mixer name = mixL_{name} control = {{ "Gain 1" = {cg['FL']} "Gain 2" = {cg['FR']} "Gain 3" = {cg['FC']} "Gain 4" = {cg['RL']} "Gain 5" = {cg['RR']} "Gain 6" = {cg['SL']} "Gain 7" = {cg['SR']} "Gain 8" = {cg['LFE']} }} }}
          {{ type = builtin label = mixer name = mixR_{name} control = {{ "Gain 1" = {cg['FL']} "Gain 2" = {cg['FR']} "Gain 3" = {cg['FC']} "Gain 4" = {cg['RL']} "Gain 5" = {cg['RR']} "Gain 6" = {cg['SL']} "Gain 7" = {cg['SR']} "Gain 8" = {cg['LFE']} }} }}
        ]
        links = [
          {{ output = "spFL_{name}:Out L" input = "mixL_{name}:In 1" }} {{ output = "spFL_{name}:Out R" input = "mixR_{name}:In 1" }}
          {{ output = "spFR_{name}:Out L" input = "mixL_{name}:In 2" }} {{ output = "spFR_{name}:Out R" input = "mixR_{name}:In 2" }}
          {{ output = "spFC_{name}:Out L" input = "mixL_{name}:In 3" }} {{ output = "spFC_{name}:Out R" input = "mixR_{name}:In 3" }}
          {{ output = "spRL_{name}:Out L" input = "mixL_{name}:In 4" }} {{ output = "spRL_{name}:Out R" input = "mixR_{name}:In 4" }}
          {{ output = "spRR_{name}:Out L" input = "mixL_{name}:In 5" }} {{ output = "spRR_{name}:Out R" input = "mixR_{name}:In 5" }}
          {{ output = "spSL_{name}:Out L" input = "mixL_{name}:In 6" }} {{ output = "spSL_{name}:Out R" input = "mixR_{name}:In 6" }}
          {{ output = "spSR_{name}:Out L" input = "mixL_{name}:In 7" }} {{ output = "spSR_{name}:Out R" input = "mixR_{name}:In 7" }}
          {{ output = "spLFE_{name}:Out L" input = "mixL_{name}:In 8" }} {{ output = "spLFE_{name}:Out R" input = "mixR_{name}:In 8" }}
        ]
        inputs  = [ "spFL_{name}:In" "spFR_{name}:In" "spFC_{name}:In" "spLFE_{name}:In" "spRL_{name}:In" "spRR_{name}:In" "spSL_{name}:In" "spSR_{name}:In" ]
        outputs = [ "mixL_{name}:Out" "mixR_{name}:Out" ]
      }}
      capture.props  = {{ node.name = "effect_input.{name}" media.class = Audio/Sink node.autoconnect = false audio.channels = 8 audio.position = [ FL FR FC LFE RL RR SL SR ] }}
      playback.props = {{ node.name = "effect_output.{name}" node.passive = true node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
    }}
  }}
"""
    elif fx_type == "eq":
        bands = kw.get("eq_bands") or DEFAULT_EQ_BANDS
        nodes_l, nodes_r, links = [], [], []
        for i, b in enumerate(bands):
            nm = b["name"]
            nodes_l.append(f'          {{ type = builtin label = {b["label"]} name = {nm}L_{name} control = {{ "Freq" = {float(b["freq"])} "Q" = {float(b["q"])} "Gain" = {float(b["gain"])} }} }}')
            nodes_r.append(f'          {{ type = builtin label = {b["label"]} name = {nm}R_{name} control = {{ "Freq" = {float(b["freq"])} "Q" = {float(b["q"])} "Gain" = {float(b["gain"])} }} }}')
            if i > 0:
                prev = bands[i - 1]["name"]
                links.append(f'          {{ output = "{prev}L_{name}:Out" input = "{nm}L_{name}:In" }}')
                links.append(f'          {{ output = "{prev}R_{name}:Out" input = "{nm}R_{name}:In" }}')
        first, last = bands[0]["name"], bands[-1]["name"]
        filter_module = f"""  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "EQ ({name})"
      media.name       = "EQ ({name})"
      filter.graph = {{
        nodes = [
{chr(10).join(nodes_l + nodes_r)}
        ]
        links = [
{chr(10).join(links)}
        ]
        inputs  = [ "{first}L_{name}:In" "{first}R_{name}:In" ]
        outputs = [ "{last}L_{name}:Out" "{last}R_{name}:Out" ]
      }}
      capture.props  = {{ node.name = "effect_input.{name}" media.class = Audio/Sink node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
      playback.props = {{ node.name = "effect_output.{name}" node.passive = true node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
    }}
  }}
"""
    elif fx_type == "delay":
        delay_ms = float(kw.get("delay_ms", 10.0)) / 1000.0
        filter_module = f"""  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "Delay ({name})"
      media.name       = "Delay ({name})"
      filter.graph = {{
        nodes = [
          {{ type = builtin label = delay name = delL_{name} control = {{ "Delay (s)" = {delay_ms} }} }}
          {{ type = builtin label = delay name = delR_{name} control = {{ "Delay (s)" = {delay_ms} }} }}
        ]
        inputs  = [ "delL_{name}:In" "delR_{name}:In" ]
        outputs = [ "delL_{name}:Out" "delR_{name}:Out" ]
      }}
      capture.props  = {{ node.name = "effect_input.{name}" media.class = Audio/Sink node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
      playback.props = {{ node.name = "effect_output.{name}" node.passive = true node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
    }}
  }}
"""
    elif fx_type == "deepfilter":
        plugin = find_ladspa_plugin("deepfilter")
        if not plugin:
            raise RuntimeError("Плагин libdeep_filter_ladspa.so не найден")
        atten = float(kw.get("atten_db", 100.0))
        filter_module = f"""  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "DeepFilterNet ({name})"
      media.name       = "DeepFilterNet ({name})"
      filter.graph = {{
        nodes = [
          {{ type = ladspa name = df_{name} plugin = "{plugin}" label = deep_filter_stereo
            control = {{ "Attenuation Limit (dB)" = {atten} }} }}
        ]
        inputs  = [ "df_{name}:Audio In L" "df_{name}:Audio In R" ]
        outputs = [ "df_{name}:Audio Out L" "df_{name}:Audio Out R" ]
      }}
      capture.props  = {{ node.name = "effect_input.{name}" media.class = Audio/Sink node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
      playback.props = {{ node.name = "effect_output.{name}" node.passive = true node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
    }}
  }}
"""
    elif fx_type == "rnnoise":
        plugin = find_ladspa_plugin("rnnoise")
        if not plugin:
            raise RuntimeError("Плагин librnnoise_ladspa.so не найден")
        vad = float(kw.get("vad", 50.0))
        grace = float(kw.get("grace_ms", 200.0))
        filter_module = f"""  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "RNNoise ({name})"
      media.name       = "RNNoise ({name})"
      filter.graph = {{
        nodes = [
          {{ type = ladspa name = rnnoise_{name} plugin = "{plugin}" label = noise_suppressor_stereo
            control = {{ "VAD Threshold (%)" = {vad} "VAD Grace Period (ms)" = {grace} }} }}
        ]
        inputs  = [ "rnnoise_{name}:Input (L)" "rnnoise_{name}:Input (R)" ]
        outputs = [ "rnnoise_{name}:Output (L)" "rnnoise_{name}:Output (R)" ]
      }}
      capture.props  = {{ node.name = "effect_input.{name}" media.class = Audio/Sink node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
      playback.props = {{ node.name = "effect_output.{name}" node.passive = true node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
    }}
  }}
"""
    elif fx_type == "compressor":
        plugin = find_ladspa_plugin("compressor")
        if not plugin:
            raise RuntimeError("Плагин sc4_1882.so не найден")
        thresh = float(kw.get("threshold", -18.0))
        ratio = float(kw.get("ratio", 4.0))
        makeup = float(kw.get("makeup", 3.0))
        filter_module = f"""  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "Compressor ({name})"
      media.name       = "Compressor ({name})"
      filter.graph = {{
        nodes = [
          {{ type = ladspa name = comp_{name} plugin = "{plugin}" label = sc4
            control = {{ "Threshold level (dB)" = {thresh} "Ratio (1:n)" = {ratio} "Makeup gain (dB)" = {makeup} }} }}
        ]
        inputs  = [ "comp_{name}:Left input" "comp_{name}:Right input" ]
        outputs = [ "comp_{name}:Left output" "comp_{name}:Right output" ]
      }}
      capture.props  = {{ node.name = "effect_input.{name}" media.class = Audio/Sink node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
      playback.props = {{ node.name = "effect_output.{name}" node.passive = true node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
    }}
  }}
"""
    elif fx_type == "limiter":
        plugin = find_ladspa_plugin("limiter")
        if not plugin:
            raise RuntimeError("Плагин fast_lookahead_limiter_1913.so не найден")
        limit_db = float(kw.get("limit_db", -1.0))
        in_gain = float(kw.get("in_gain", 0.0))
        filter_module = f"""  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "Limiter ({name})"
      media.name       = "Limiter ({name})"
      filter.graph = {{
        nodes = [
          {{ type = ladspa name = lim_{name} plugin = "{plugin}" label = fastLookaheadLimiter
            control = {{ "Input gain (dB)" = {in_gain} "Limit (dB)" = {limit_db} }} }}
        ]
        inputs  = [ "lim_{name}:Input 1" "lim_{name}:Input 2" ]
        outputs = [ "lim_{name}:Output 1" "lim_{name}:Output 2" ]
      }}
      capture.props  = {{ node.name = "effect_input.{name}" media.class = Audio/Sink node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
      playback.props = {{ node.name = "effect_output.{name}" node.passive = true node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
    }}
  }}
"""
    else:  # wav
        ir = str(Path(kw["ir_path"]).expanduser().resolve())
        filter_module = f"""  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "Convolver ({name})"
      media.name       = "Convolver ({name})"
      filter.graph = {{
        nodes = [
          {{ type = builtin label = convolver name = convL_{name} config = {{ filename = "{ir}" channel = 0 gain = {gain} }} }}
          {{ type = builtin label = convolver name = convR_{name} config = {{ filename = "{ir}" channel = 1 gain = {gain} }} }}
        ]
        inputs  = [ "convL_{name}:In" "convR_{name}:In" ]
        outputs = [ "convL_{name}:Out" "convR_{name}:Out" ]
      }}
      capture.props  = {{ node.name = "effect_input.{name}" media.class = Audio/Sink node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
      playback.props = {{ node.name = "effect_output.{name}" node.passive = true node.autoconnect = false audio.channels = 2 audio.position = [ FL FR ] }}
    }}
  }}
"""

    standalone_conf = f"""context.properties = {{
  log.level = 2
}}
context.modules = [
{base_modules}{filter_module}]
"""
    out_conf.write_text(standalone_conf, encoding="utf-8")
    return out_conf


# -------------------- Пресеты --------------------
def list_presets():
    PRESETS_DIR.mkdir(parents=True, exist_ok=True)
    return sorted([p.stem for p in PRESETS_DIR.glob("*.json")])


def save_preset(preset_name, include_volumes=True):
    PRESETS_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9_-]", "", preset_name)
    if not safe:
        return False, "Некорректное имя пресета"
    data = {
        "state": load_state(),
        "wp_rules": list_wp_rules(),
        "volumes": {},
    }
    if include_volumes:
        data["volumes"] = {
            "sinks": get_pactl_devices("sinks"),
            "sources": get_pactl_devices("sources"),
        }
    (PRESETS_DIR / f"{safe}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return True, safe


def delete_preset(preset_name):
    p = PRESETS_DIR / f"{preset_name}.json"
    if p.exists():
        p.unlink()
        return True
    return False


def apply_preset(preset_name):
    p = PRESETS_DIR / f"{preset_name}.json"
    if not p.is_file():
        return False, "Файл пресета не найден"
    data = json.loads(p.read_text(encoding="utf-8"))
    new_state = data.get("state", {"mixers": {}, "effects": {}, "routes": []})
    cur_state = load_state()

    # 1. Останавливаем эффекты, которых нет в пресете
    for name in list(cur_state.get("effects", {}).keys()):
        if name not in new_state.get("effects", {}):
            stop_fx_process(name)

    # 2. Пересоздаём/запускаем эффекты из пресета
    for name, info in new_state.get("effects", {}).items():
        fx_type = info.get("type", "wav")
        try:
            conf_path = str(generate_fx_conf(name, fx_type, **info))
            info["path"] = conf_path
            set_fx_autostart(name, conf_path, bool(info.get("autostart", True)))
            start_fx_process(name, conf_path)
        except Exception:
            pass

    # 3. Выгружаем лишние шины, поднимаем нужные
    active_mixers = get_active_mixers()
    for name in list(active_mixers.keys()):
        if name not in new_state.get("mixers", {}):
            unload_mixer_runtime(name)
    for name, minfo in new_state.get("mixers", {}).items():
        if name not in active_mixers:
            create_mixer_runtime(name, minfo.get("channels", 2))

    # 4. Сохраняем состояние
    save_state(new_state)

    # 5. Восстанавливаем правила WirePlumber
    for r in list_wp_rules():
        Path(r["path"]).unlink(missing_ok=True)
    for r in data.get("wp_rules", []):
        write_wp_app_rule(r["app"], r["target"])

    # 6. Применяем pw-link маршруты (ждём, пока порты эффектов и WirePlumber поднимутся)
    time.sleep(1.5)
    for s, d in expand_route_pairs(new_state.get("routes", [])):
        link_node_to_sink_by_id(s, d, True)

    # 7. Восстанавливаем громкости
    vols = data.get("volumes") or {}
    for s in vols.get("sinks", []):
        set_volume("sink", s["name"], s["volume"])
        set_mute("sink", s["name"], s["mute"])
    for s in vols.get("sources", []):
        set_volume("source", s["name"], s["volume"])
        set_mute("source", s["name"], s["mute"])

    return True, ""


def get_default_preset_file():
    return CFG_DIR / "default_preset.txt"


def get_default_preset():
    f = get_default_preset_file()
    if f.is_file():
        return f.read_text(encoding="utf-8").strip() or None
    return None


def set_default_preset(preset_name):
    """Назначает один пресет автозапускаемым через pipewire-manager-autostart.service."""
    unit_path = SYSTEMD_USER_DIR / "pipewire-manager-autostart.service"
    SYSTEMD_USER_DIR.mkdir(parents=True, exist_ok=True)
    if not preset_name:
        get_default_preset_file().unlink(missing_ok=True)
        if unit_path.exists():
            run(["systemctl", "--user", "disable", "pipewire-manager-autostart.service"])
            unit_path.unlink(missing_ok=True)
            run(["systemctl", "--user", "daemon-reload"])
        return True, ""

    script = APP_DIR / "pipewire-manager.py"
    content = f"""[Unit]
Description=pipewire-manager default preset autostart ({preset_name})
After=pipewire.service pipewire-pulse.service wireplumber.service
Wants=pipewire.service wireplumber.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 "{script}" --apply-preset "{preset_name}"
RemainAfterExit=yes

[Install]
WantedBy=default.target
"""
    unit_path.write_text(content, encoding="utf-8")
    get_default_preset_file().write_text(preset_name, encoding="utf-8")
    run(["systemctl", "--user", "daemon-reload"])
    r = run(["systemctl", "--user", "enable", "pipewire-manager-autostart.service"])
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "systemctl enable error").strip()
    return True, ""
