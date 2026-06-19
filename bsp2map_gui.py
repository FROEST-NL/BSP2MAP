"""
BSP -> MAP Converter - GUI

A small Tkinter front-end around q3map2's built-in BSP decompiler. Lets you
pick:
  - the game: Jedi Academy ("ja") or Jedi Outcast ("jk2") - similar but not
    identical BSP formats, picking the wrong one produces broken-looking
    geometry/textures
  - q3map2.exe (from a GtkRadiant / NetRadiant-custom install, autodetected
    if possible)
  - your GameData/base folder (strongly recommended - without it q3map2
    can't find the map's actual texture images, which breaks both shader
    resolution and texture scale during decompile, see
    prepare_clean_gamebase() below - when set, this also registers the
    map's shaders in your real shaders/shaderlist.txt so Radiant's own
    viewport can find them too, see register_shaders_in_shaderlist())
  - an extra mod folder (optional - for maps built for a mod that ships
    its own assets beside base, e.g. Movie Battles II's "MBII")
  - a source: either an already-extracted .bsp, or a .pk3 (its maps/*.bsp
    entries are listed so you can pick one or more without extracting by
    hand first - the whole pk3 gets extracted to a sibling folder, once)
  - an export folder (optional - defaults to "<mod root>/map_export")
  - two q3map2 decompile flags: fast mode and force mode

Unlike the FBX converter, this one does not need Blender or any add-on:
q3map2's "-convert -format map" stage reads the BSP's brush/patch and
entity data directly and writes a Radiant-compatible .map. q3map2 always
writes its result as "<name>_converted.map" next to the source .bsp; this
tool moves that into the chosen export folder and drops the "_converted"
suffix.

Settings are remembered between runs in %APPDATA%/bsp2map/config.json.

This file is bundled into a standalone .exe with PyInstaller; see
BSP2MAP_Converter.spec.

Decompiling a BSP is inherently lossy: texture alignment, some light
entities and misc_model placements may not come back perfectly, and a
small number of maps can still fail outright if q3map2 hits something it
doesn't understand (try the "Force" option for those). It gets you usable
brushwork and entities to clean up in Radiant, not a pixel-perfect restore
of a lost source .map.
"""

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import zipfile
from tkinter import filedialog, messagebox, ttk

APP_NAME = "bsp2map"

# Same dark-blue / gold Jedi Academy color scheme as the FBX converter, for
# a consistent look between the two tools.
COLOR_BG = "#050a1a"
COLOR_PANEL = "#0c1630"
COLOR_BORDER = "#2e4a8f"
COLOR_GOLD = "#e8a33d"
COLOR_GOLD_BRIGHT = "#ffc35a"
COLOR_TEXT = "#dce6ff"
COLOR_TEXT_DIM = "#90a0c8"
COLOR_ENTRY_BG = "#101c3c"
COLOR_SELECT = "#1d3a7a"


def _script_dir():
    if getattr(sys, "frozen", False):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


def config_path():
    appdata = os.environ.get("APPDATA", os.path.expanduser("~"))
    folder = os.path.join(appdata, APP_NAME)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "config.json")


def load_config():
    try:
        with open(config_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def gamepack_present(q3map2_exe, game):
    """Check whether a gamepack for the given q3map2 -game profile ("ja"
    for Jedi Academy, "jk2" for Jedi Outcast) sits next to this q3map2.exe,
    the way GtkRadiant / NetRadiant-custom ship it. Depending on the
    build, a gamepack is either a single "<game>.game" XML file or a
    "<game>.game" folder (NetRadiant-custom), so check for either."""
    gamepack = os.path.join(os.path.dirname(q3map2_exe), "gamepacks", f"{game}.game")
    return os.path.exists(gamepack)


def find_q3map2_candidates():
    """q3map2 ships as part of a GtkRadiant / NetRadiant-custom folder,
    usually extracted from a .zip rather than installed through a proper
    installer, so there's no single well-known install path. Look one
    level deep in a handful of common spots for a folder with "radiant" in
    its name that contains q3map2.exe."""
    found = []
    roots = [
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.path.join(os.path.expanduser("~"), "Desktop"),
        os.path.join(os.path.expanduser("~"), "Downloads"),
        os.path.join(os.path.expanduser("~"), "Documents"),
    ]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            if "radiant" not in name.lower():
                continue
            exe = os.path.join(root, name, "q3map2.exe")
            if os.path.isfile(exe):
                found.append(exe)
    return found


def autodetect_q3map2(game="ja"):
    candidates = find_q3map2_candidates()
    with_game = [c for c in candidates if gamepack_present(c, game)]
    if with_game:
        return with_game[0]
    return candidates[0] if candidates else ""


def list_bsp_in_pk3(pk3_path):
    with zipfile.ZipFile(pk3_path) as z:
        return sorted(n for n in z.namelist()
                      if n.lower().startswith("maps/") and n.lower().endswith(".bsp"))


def extract_pk3(pk3_path, log):
    stem = os.path.splitext(os.path.basename(pk3_path))[0]
    stem = re.sub(r'[<>:"/\\|?*]', "_", stem)
    dest = os.path.join(os.path.dirname(pk3_path), stem + "_extracted")
    marker = os.path.join(dest, ".extracted_ok")
    if os.path.isfile(marker):
        log(f"'{stem}' was already extracted to {dest}, reusing that folder.")
        return dest
    log(f"Extracting '{os.path.basename(pk3_path)}' to {dest} ...")
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(pk3_path) as z:
        z.extractall(dest)
    with open(marker, "w") as f:
        f.write("ok")
    log("Extraction done.")
    return dest


def _hide_folder(path):
    """Mark a folder Hidden on Windows so the staging cache doesn't clutter
    Explorer for someone who isn't expecting it - it shows up again the
    moment "show hidden items" is on, nothing is actually concealed."""
    try:
        import ctypes
        FILE_ATTRIBUTE_HIDDEN = 0x02
        ctypes.windll.kernel32.SetFileAttributesW(str(path), FILE_ATTRIBUTE_HIDDEN)
    except Exception:
        pass


def prepare_clean_gamebase(gamebase, log, mod_folder=None):
    """idTech3's VFS treats a loose shaders/shaderlist.txt sitting directly
    in a base/ folder as the *complete* list of shader scripts to load -
    any .shader file not named in it gets silently skipped, even if it
    ships inside a map's own .pk3 right next to it (this only affects
    editor/compile-time tools like q3map2, not the live game, which
    doesn't need shaderlist.txt at all). Real JKA installs often end up
    with a stale loose shaderlist.txt like that from some other mod/
    install, which then blocks q3map2 from finding a custom map's own
    shaders during decompile - showing up as "Couldn't find image for
    shader ..." warnings for textures that do exist (and, since q3map2
    can't read that image's real pixel size either, wrong texture scale
    for it after decompiling - it has to guess). If no shaderlist.txt is
    found anywhere in the search path, q3map2 instead loads every shader
    script it can find. So: hardlink only the .pk3 files (skipping any
    that are malformed, and skipping loose files like that shaderlist.txt)
    into a staging "base" folder, and point q3map2 at that instead of the
    real gamebase. Hardlinks are instant and use no extra disk space - the
    original gamebase (and mod_folder) is untouched.

    mod_folder is an optional second GameData folder - a mod that ships
    its own assets beside "base" rather than inside it (e.g. Movie
    Battles II's "MBII" folder) - whose .pk3s get merged into the same
    staging copy, mirroring how the real engine loads a mod folder layered
    on top of base. Maps built for a mod often reference textures/shaders
    that only exist there, never in base on their own.

    The staging folder is created right next to gamebase itself (hardlinks
    only work within the same drive, so it can't go in a generic temp
    folder on a different drive) and marked Hidden, rather than sitting in
    plain sight at the drive's root - someone who didn't go looking for it
    shouldn't run into a mystery folder."""
    sources = [os.path.abspath(gamebase).replace("\\", "/").rstrip("/")]
    if mod_folder:
        sources.append(os.path.abspath(mod_folder).replace("\\", "/").rstrip("/"))

    good = []  # (full_path, name)
    for src in sources:
        if not os.path.isdir(src):
            continue
        for name in os.listdir(src):
            if not name.lower().endswith(".pk3"):
                continue
            full_path = os.path.join(src, name)
            try:
                with zipfile.ZipFile(full_path) as z:
                    infos = z.infolist()
                    if infos:
                        z.read(infos[0].filename)
                good.append((full_path, name))
            except Exception as e:
                log(f"SKIP malformed pk3 '{name}': {e}")
    if not good:
        return None

    staging_root = os.path.join(os.path.dirname(sources[0]), "_bsp2map_clean_gamebase")
    staging_base = os.path.join(staging_root, "base")
    is_new = not os.path.isdir(staging_base)
    os.makedirs(staging_base, exist_ok=True)
    if is_new:
        _hide_folder(staging_root)
    wanted = {name for _, name in good}
    for stale in set(os.listdir(staging_base)) - wanted:
        try:
            os.remove(os.path.join(staging_base, stale))
        except OSError:
            pass
    for full_path, name in good:
        dst = os.path.join(staging_base, name)
        if not os.path.exists(dst):
            os.link(full_path, dst)
    return staging_root


def shader_stems_from_pk3(pk3_path):
    """Stems (filename without .shader) of every shader script a .pk3
    ships in its shaders/ folder - i.e. exactly the names a map's own pk3
    would need registered in shaders/shaderlist.txt for Radiant (or
    q3map2 with a real shaderlist.txt present) to load them."""
    try:
        with zipfile.ZipFile(pk3_path) as z:
            names = z.namelist()
    except Exception:
        return []
    stems = []
    for n in names:
        if n.lower().startswith("shaders/") and n.lower().endswith(".shader"):
            stem = os.path.splitext(os.path.basename(n))[0]
            if stem:
                stems.append(stem)
    return stems


def guess_source_pk3(bsp_file):
    """extract_pk3() always extracts "<stem>.pk3" into a sibling
    "<stem>_extracted" folder. If bsp_file lives inside such a folder
    (i.e. it came from a .pk3 picked through this tool), find that
    original .pk3 back from the .bsp's own path so its shaders can be
    registered too - used when the source mode is a direct .bsp pick
    rather than a .pk3 pick (which already has the pk3 path on hand)."""
    fixed = bsp_file.replace("\\", "/")
    parts = fixed.rsplit("/maps/", 1)
    if len(parts) != 2:
        return None
    extracted_dir = parts[0]
    suffix = "_extracted"
    if not extracted_dir.endswith(suffix):
        return None
    stem = os.path.basename(extracted_dir)[:-len(suffix)]
    candidate = os.path.join(os.path.dirname(extracted_dir), stem + ".pk3")
    return candidate if os.path.isfile(candidate) else None


def register_shaders_in_shaderlist(gamebase, shader_stems, log):
    """Append any of shader_stems missing from the real, loose
    shaders/shaderlist.txt in gamebase, so Radiant's own texture browser
    and viewport - a separate running program with its own project/engine
    paths, not affected by prepare_clean_gamebase()'s staging copy - can
    find a converted map's custom shaders too. Only ever appends (never
    removes/reorders existing lines), skips names already present
    (case-insensitive), and makes a single one-time backup before the
    first change. Does nothing if gamebase has no shaderlist.txt to extend
    (won't create one from scratch) or if there's nothing missing."""
    if not shader_stems:
        return
    path = os.path.join(os.path.abspath(gamebase), "shaders", "shaderlist.txt")
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        lines = [line.rstrip("\n") for line in f]
    existing = {line.strip().lower() for line in lines if line.strip()}
    seen = set()
    missing = []
    for stem in shader_stems:
        key = stem.lower()
        if key not in existing and key not in seen:
            missing.append(stem)
            seen.add(key)
    if not missing:
        return
    backup = path + ".bak"
    if not os.path.isfile(backup):
        shutil.copy2(path, backup)
        log(f"Backed up {path} -> {backup} (one-time, before the first change).")

    # If the file doesn't already end in a newline, appending would glue
    # our first added name onto the end of its last existing line (seen in
    # the wild: "hyperspace_fury_interceptoramace_taris") - neither name
    # would be recognized as its own entry anymore. Add one ourselves first.
    needs_leading_newline = False
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        if f.tell() > 0:
            f.seek(-1, os.SEEK_END)
            needs_leading_newline = f.read(1) not in (b"\n", b"\r")

    with open(path, "a", encoding="utf-8") as f:
        if needs_leading_newline:
            f.write("\n")
        for stem in missing:
            f.write(stem + "\n")
    log(f"Registered {len(missing)} shader script(s) in {path}: "
        f"{', '.join(missing)} (so Radiant's own viewport/texture browser "
        f"can find this map's custom shaders too).")


def default_export_dir(bsp_path):
    """A JKA mod root is the folder that directly contains maps/, textures/,
    etc. - the .bsp always lives in <mod_root>/maps/. Default the export
    folder to "<mod_root>/map_export" (mirrors the FBX tool's
    "fbx_export"), so we never write next to - or overwrite - anything a
    mapper already has sitting in maps/."""
    fixed = bsp_path.replace("\\", "/")
    idx = fixed.lower().rfind("/maps/")
    if idx == -1:
        return os.path.join(os.path.dirname(bsp_path), "map_export")
    return os.path.join(fixed[:idx], "map_export")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("BSP to MAP Converter")
        self.geometry("920x620")
        self.minsize(820, 540)
        self.configure(background=COLOR_BG)
        self._set_app_icon()

        self.cfg = load_config()
        self.source_mode = tk.StringVar(value=self.cfg.get("source_mode", "bsp"))
        self.game = tk.StringVar(value=self.cfg.get("game", "ja"))
        self.q3map2_path = tk.StringVar(
            value=self.cfg.get("q3map2_path") or autodetect_q3map2(self.game.get()))
        self.gamebase_path = tk.StringVar(value=self.cfg.get("gamebase_path", ""))
        self.mod_folder_path = tk.StringVar(value=self.cfg.get("mod_folder_path", ""))
        self.bsp_path = tk.StringVar(value=self.cfg.get("bsp_path", ""))
        self.pk3_path = tk.StringVar(value=self.cfg.get("pk3_path", ""))
        self.export_path = tk.StringVar(value=self.cfg.get("export_path", ""))
        self.fast_mode = tk.BooleanVar(value=self.cfg.get("fast_mode", False))
        self.force_mode = tk.BooleanVar(value=self.cfg.get("force_mode", False))

        self.pk3_bsp_entries = []
        self.extracted_pk3_dir = None
        self.work_queue = queue.Queue()
        self.busy = False
        self._last_export_dir = None

        self._setup_style()
        self._build_ui()
        self._on_source_mode_change()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll_log_queue)

    def _set_app_icon(self):
        try:
            self.iconbitmap(os.path.join(_script_dir(), "app_icon.ico"))
        except Exception:
            pass

    # --------------------------------------------------------- styling
    def _setup_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")

        style.configure(".", background=COLOR_BG, foreground=COLOR_TEXT,
                         fieldbackground=COLOR_ENTRY_BG, borderwidth=1)
        style.configure("TFrame", background=COLOR_BG)
        style.configure("TLabel", background=COLOR_BG, foreground=COLOR_TEXT)
        style.configure("Header.TLabel", background=COLOR_BG,
                         foreground=COLOR_GOLD_BRIGHT, font=("Segoe UI", 20, "bold"))
        style.configure("SubHeader.TLabel", background=COLOR_BG,
                         foreground=COLOR_TEXT_DIM, font=("Segoe UI", 9))
        style.configure("TLabelframe", background=COLOR_BG, foreground=COLOR_GOLD,
                         bordercolor=COLOR_BORDER, relief="solid", borderwidth=1)
        style.configure("TLabelframe.Label", background=COLOR_BG,
                         foreground=COLOR_GOLD, font=("Segoe UI", 10, "bold"))
        style.configure("TEntry", fieldbackground=COLOR_ENTRY_BG,
                         foreground=COLOR_TEXT, insertcolor=COLOR_TEXT,
                         bordercolor=COLOR_BORDER)
        style.configure("TButton", background=COLOR_PANEL, foreground=COLOR_GOLD,
                         bordercolor=COLOR_BORDER, focusthickness=0,
                         font=("Segoe UI", 9, "bold"), padding=5)
        style.map("TButton",
                  background=[("active", COLOR_SELECT), ("disabled", COLOR_PANEL)],
                  foreground=[("disabled", COLOR_TEXT_DIM)])
        style.configure("TRadiobutton", background=COLOR_BG, foreground=COLOR_TEXT,
                         font=("Segoe UI", 9))
        style.map("TRadiobutton", background=[("active", COLOR_BG)])
        style.configure("TCheckbutton", background=COLOR_BG, foreground=COLOR_TEXT,
                         font=("Segoe UI", 9))
        style.map("TCheckbutton", background=[("active", COLOR_BG)])
        style.configure("Vertical.TScrollbar", background=COLOR_PANEL,
                         troughcolor=COLOR_BG, bordercolor=COLOR_BORDER,
                         arrowcolor=COLOR_GOLD)
        style.configure("TSeparator", background=COLOR_BORDER)

    # ---------------------------------------------------------- UI build
    def _build_ui(self):
        pad = {"padx": 10, "pady": 4}

        header = tk.Frame(self, background=COLOR_BG)
        header.pack(fill="x", pady=(14, 4))
        tk.Label(header, text="B S P   T O   M A P   C O N V E R T E R",
                 background=COLOR_BG, foreground=COLOR_GOLD_BRIGHT,
                 font=("Segoe UI", 20, "bold")).pack()
        tk.Label(header, text="Jedi Academy / Jedi Outcast map decompiler (via q3map2)",
                 background=COLOR_BG, foreground=COLOR_TEXT_DIM,
                 font=("Segoe UI", 9)).pack()
        rule = tk.Frame(self, background=COLOR_GOLD, height=2)
        rule.pack(fill="x", padx=10, pady=(6, 8))

        top = ttk.Frame(self)
        top.pack(fill="x", **pad)

        game_row = ttk.Frame(top)
        game_row.pack(fill="x", pady=2)
        ttk.Label(game_row, text="Game:", width=56, anchor="w").pack(side="left")
        ttk.Radiobutton(game_row, text="Jedi Academy", variable=self.game,
                         value="ja").pack(side="left")
        ttk.Radiobutton(game_row, text="Jedi Outcast", variable=self.game,
                         value="jk2").pack(side="left", padx=(12, 0))

        self._path_row(top, "q3map2.exe (GtkRadiant / NetRadiant-custom):",
                        self.q3map2_path, self._browse_q3map2)
        self._path_row(top, "GameData/base folder (optional, for custom shaders):",
                        self.gamebase_path, self._browse_gamebase, is_dir=True)
        self._path_row(top, "Extra mod folder (optional, e.g. MB2 = GameData/MBII):",
                        self.mod_folder_path, self._browse_mod_folder, is_dir=True)

        src = ttk.LabelFrame(self, text="Source")
        src.pack(fill="x", **pad)

        mode_row = ttk.Frame(src)
        mode_row.pack(fill="x", padx=8, pady=(6, 2))
        ttk.Radiobutton(mode_row, text="Pick .bsp file (already extracted)",
                         variable=self.source_mode, value="bsp",
                         command=self._on_source_mode_change).pack(side="left")
        ttk.Radiobutton(mode_row, text="Pick .pk3 file",
                         variable=self.source_mode, value="pk3",
                         command=self._on_source_mode_change).pack(side="left", padx=(16, 0))

        self.bsp_row = ttk.Frame(src)
        self.bsp_row.pack(fill="x", padx=8, pady=2)
        self._path_row(self.bsp_row, ".bsp file:", self.bsp_path,
                        self._browse_bsp, pack_only=True)

        self.pk3_row = ttk.Frame(src)
        self.pk3_row.pack(fill="x", padx=8, pady=2)
        self._path_row(self.pk3_row, ".pk3 file:", self.pk3_path,
                        self._browse_pk3, pack_only=True)

        self.pk3_list_frame = ttk.Frame(src)
        self.pk3_list_frame.pack(fill="both", expand=False, padx=8, pady=(2, 8))
        ttk.Label(self.pk3_list_frame,
                  text="Maps found in this .pk3 (pick one or more):").pack(anchor="w")
        list_holder = ttk.Frame(self.pk3_list_frame)
        list_holder.pack(fill="both", expand=True)
        self.pk3_listbox = tk.Listbox(
            list_holder, selectmode="extended", height=6,
            background=COLOR_ENTRY_BG, foreground=COLOR_TEXT,
            selectbackground=COLOR_SELECT, selectforeground=COLOR_GOLD_BRIGHT,
            highlightbackground=COLOR_BG, highlightcolor=COLOR_BORDER,
            relief="flat", borderwidth=1)
        scrollbar = ttk.Scrollbar(list_holder, orient="vertical",
                                   command=self.pk3_listbox.yview)
        self.pk3_listbox.configure(yscrollcommand=scrollbar.set)
        self.pk3_listbox.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        out = ttk.Frame(self)
        out.pack(fill="x", **pad)
        self._path_row(out, "Export to (empty = next to the mod, in map_export):",
                        self.export_path, self._browse_export, is_dir=True)

        opts_row = ttk.Frame(self)
        opts_row.pack(fill="x", padx=10, pady=(0, 4))
        ttk.Checkbutton(
            opts_row,
            text="Fast mode (skip texture alignment reconstruction - quicker, uglier UVs)",
            variable=self.fast_mode,
        ).pack(anchor="w")
        ttk.Checkbutton(
            opts_row,
            text="Force (try to read broken/unsupported BSPs too - q3map2 may crash)",
            variable=self.force_mode,
        ).pack(anchor="w")

        action = ttk.Frame(self)
        action.pack(fill="x", **pad)
        self.convert_btn = ttk.Button(action, text="CONVERT",
                                       command=self._on_convert_clicked)
        self.convert_btn.pack(side="left")
        self.open_export_btn = ttk.Button(action, text="Open Export Folder",
                                           command=self._open_export_folder,
                                           state="disabled")
        self.open_export_btn.pack(side="left", padx=(8, 0))
        self.status_label = ttk.Label(action, text="", foreground=COLOR_GOLD)
        self.status_label.pack(side="left", padx=(16, 0))

        log_frame = ttk.LabelFrame(self, text="Log")
        log_frame.pack(fill="both", expand=True, **pad)
        self.log_text = tk.Text(log_frame, wrap="word", font=("Consolas", 9),
                                 state="disabled", background="#070d20",
                                 foreground="#a9c2ff", insertbackground=COLOR_TEXT,
                                 relief="flat", borderwidth=0)
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical",
                                    command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

    def _path_row(self, parent, label, var, browse_cmd, is_dir=False, pack_only=False):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=label, width=56, anchor="w").pack(side="left")
        ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(row, text="Browse...", command=browse_cmd).pack(side="left")
        return row

    # --------------------------------------------------------- browsing
    def _browse_q3map2(self):
        path = filedialog.askopenfilename(
            title="Choose q3map2.exe", filetypes=[("q3map2.exe", "q3map2.exe")])
        if path:
            self.q3map2_path.set(path)

    def _browse_gamebase(self):
        path = filedialog.askdirectory(title="Choose your GameData/base folder")
        if path:
            self.gamebase_path.set(path)

    def _browse_mod_folder(self):
        path = filedialog.askdirectory(
            title="Choose an extra mod folder (e.g. MB2 = GameData/MBII)")
        if path:
            self.mod_folder_path.set(path)

    def _browse_bsp(self):
        path = filedialog.askopenfilename(
            title="Choose a .bsp file", filetypes=[(".bsp files", "*.bsp")])
        if path:
            self.bsp_path.set(path)

    def _browse_pk3(self):
        path = filedialog.askopenfilename(
            title="Choose a .pk3 file", filetypes=[(".pk3 files", "*.pk3")])
        if path:
            self.pk3_path.set(path)
            self._load_pk3_bsp_list(path)

    def _browse_export(self):
        path = filedialog.askdirectory(title="Choose the export folder")
        if path:
            self.export_path.set(path)

    def _on_source_mode_change(self):
        if self.source_mode.get() == "bsp":
            self.bsp_row.pack(fill="x", padx=8, pady=2)
            self.pk3_row.pack_forget()
            self.pk3_list_frame.pack_forget()
        else:
            self.bsp_row.pack_forget()
            self.pk3_row.pack(fill="x", padx=8, pady=2)
            self.pk3_list_frame.pack(fill="both", expand=False, padx=8, pady=(2, 8))

    def _load_pk3_bsp_list(self, pk3_path):
        self.pk3_listbox.delete(0, "end")
        self.pk3_bsp_entries = []
        try:
            entries = list_bsp_in_pk3(pk3_path)
        except Exception as e:
            messagebox.showerror("Error reading .pk3", str(e))
            return
        if not entries:
            self._log("No .bsp files found in this .pk3 (maps/ folder).")
            return
        self.pk3_bsp_entries = entries
        for entry in entries:
            self.pk3_listbox.insert("end", entry.split("/", 1)[1])
        self.pk3_listbox.selection_set(0)

    # --------------------------------------------------------------- log
    def _log(self, line):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line.rstrip("\n") + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _poll_log_queue(self):
        try:
            while True:
                line = self.work_queue.get_nowait()
                if line is None:
                    self._on_job_finished()
                else:
                    self._log(line)
        except queue.Empty:
            pass
        self.after(100, self._poll_log_queue)

    # ------------------------------------------------------------ convert
    def _on_convert_clicked(self):
        if self.busy:
            return

        game = self.game.get()
        game_label = "Jedi Academy" if game == "ja" else "Jedi Outcast"

        q3map2 = self.q3map2_path.get().strip()
        if not q3map2 or not os.path.isfile(q3map2):
            messagebox.showerror("q3map2 not found",
                                  "Pick a valid q3map2.exe file first.")
            return
        if not gamepack_present(q3map2, game):
            if not messagebox.askyesno(
                    f"{game_label} gamepack not found",
                    f"No '{game}' gamepack was found next to this q3map2.exe "
                    f"(gamepacks/{game}.game) - this q3map2 build may not "
                    f"support {game_label}'s BSP format.\n\n"
                    "Continue anyway?"):
                return

        bsp_targets = []
        if self.source_mode.get() == "bsp":
            bsp_path = self.bsp_path.get().strip()
            if not bsp_path or not os.path.isfile(bsp_path):
                messagebox.showerror("No .bsp picked",
                                      "Pick a .bsp file first.")
                return
            bsp_targets.append(("direct", bsp_path))
        else:
            pk3_path = self.pk3_path.get().strip()
            if not pk3_path or not os.path.isfile(pk3_path):
                messagebox.showerror("No .pk3 picked",
                                      "Pick a .pk3 file first.")
                return
            selection = self.pk3_listbox.curselection()
            if not selection:
                messagebox.showerror("No map picked",
                                      "Pick one or more maps from the list.")
                return
            bsp_targets.append(("pk3", pk3_path,
                                 [self.pk3_bsp_entries[i] for i in selection]))

        export_dir = self.export_path.get().strip() or None
        gamebase = self.gamebase_path.get().strip() or None
        mod_folder = self.mod_folder_path.get().strip() or None
        fast_mode = self.fast_mode.get()
        force_mode = self.force_mode.get()

        self._save_current_config()
        self.busy = True
        self.convert_btn.configure(state="disabled")
        self.open_export_btn.configure(state="disabled")
        self.status_label.configure(text="Working...")
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

        self._last_export_dir = export_dir
        thread = threading.Thread(
            target=self._run_jobs,
            args=(q3map2, game, bsp_targets, export_dir, gamebase, mod_folder,
                  fast_mode, force_mode),
            daemon=True)
        thread.start()

    def _save_current_config(self):
        self.cfg.update({
            "source_mode": self.source_mode.get(),
            "game": self.game.get(),
            "q3map2_path": self.q3map2_path.get().strip(),
            "gamebase_path": self.gamebase_path.get().strip(),
            "mod_folder_path": self.mod_folder_path.get().strip(),
            "bsp_path": self.bsp_path.get().strip(),
            "pk3_path": self.pk3_path.get().strip(),
            "export_path": self.export_path.get().strip(),
            "fast_mode": self.fast_mode.get(),
            "force_mode": self.force_mode.get(),
        })
        save_config(self.cfg)

    @staticmethod
    def _run_q3map2_once(q3map2, game, bsp_file, fs_basepath, fast_mode, force_mode, log):
        cmd = [q3map2, "-game", game]
        if fs_basepath:
            cmd += ["-fs_basepath", fs_basepath]
        if fast_mode:
            cmd.append("-fast")
        if force_mode:
            cmd.append("-force")
        cmd += ["-convert", "-format", "map", bsp_file]

        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
        lines = []
        for line in proc.stdout:
            log(line)
            lines.append(line)
        proc.wait()
        converted_path = os.path.splitext(bsp_file)[0] + "_converted.map"
        return proc.returncode, converted_path, lines

    _BAD_SHADER_FILE_RE = re.compile(r"File location be:\s*(.+?)\s*::")

    @classmethod
    def _run_q3map2_with_retries(cls, q3map2, game, bsp_file, fs_basepath, fast_mode,
                                  force_mode, log, max_retries=25):
        """q3map2's "load all shaders" fallback (used when fs_basepath
        points at our shaderlist.txt-free staging copy, see
        prepare_clean_gamebase()) means a single malformed .shader script
        in *any* installed pk3 - not necessarily anything to do with the
        map being converted - can abort the whole decompile. When that
        happens, q3map2 reports exactly which pk3 it choked on ("File
        location be: <path> :: shaders/x.shader"); exclude just that pk3
        from the staging folder (the original install is untouched - this
        only removes a hardlink) and retry, same idea as the FBX tool's
        "skip malformed pk3" handling."""
        excluded = []
        for _ in range(max_retries):
            returncode, converted_path, lines = cls._run_q3map2_once(
                q3map2, game, bsp_file, fs_basepath, fast_mode, force_mode, log)
            if returncode == 0 or not fs_basepath:
                return returncode, converted_path
            culprit = None
            for line in lines:
                m = cls._BAD_SHADER_FILE_RE.search(line)
                if m:
                    culprit = m.group(1).strip()
                    break
            if not culprit or not os.path.isfile(culprit):
                return returncode, converted_path
            try:
                os.remove(culprit)
                excluded.append(os.path.basename(culprit))
                log(f"[gui] q3map2 choked on a broken shader script in "
                    f"'{os.path.basename(culprit)}' (an installed mod, not "
                    f"the map being converted) - excluding it and retrying...")
            except OSError as e:
                log(f"[gui] Couldn't exclude '{culprit}': {e}")
                return returncode, converted_path
        log(f"[gui] Still failing after excluding {len(excluded)} pk3(s) "
            f"with broken shaders ({', '.join(excluded)}) - giving up.")
        return returncode, converted_path

    def _run_jobs(self, q3map2, game, bsp_targets, export_dir, gamebase, mod_folder,
                  fast_mode, force_mode):
        log = self.work_queue.put
        bsp_files = []  # list of (bsp_path, source_pk3_path_or_None)
        try:
            for target in bsp_targets:
                if target[0] == "direct":
                    bsp_path = target[1]
                    bsp_files.append((bsp_path, guess_source_pk3(bsp_path)))
                else:
                    _, pk3_path, entries = target
                    extracted = extract_pk3(pk3_path, log)
                    for entry in entries:
                        bsp_files.append((os.path.join(extracted, entry), pk3_path))

            fs_basepath = None
            if gamebase or mod_folder:
                primary = gamebase or mod_folder
                secondary = mod_folder if gamebase else None
                extra = f" + '{secondary}'" if secondary else ""
                log(f"Staging a clean copy of '{primary}'{extra} (pk3s only, "
                    f"so a stray loose shaderlist.txt there can't hide a "
                    f"map's own custom shaders) ...")
                fs_basepath = prepare_clean_gamebase(primary, log, secondary)

            ok_count = 0
            last_dest_dir = None
            for bsp_file, source_pk3 in bsp_files:
                log(f"\n=== {os.path.basename(bsp_file)} ===")
                returncode, converted_path = self._run_q3map2_with_retries(
                    q3map2, game, bsp_file, fs_basepath, fast_mode, force_mode, log)
                if returncode == 0 and os.path.isfile(converted_path):
                    dest_dir = export_dir or default_export_dir(bsp_file)
                    os.makedirs(dest_dir, exist_ok=True)
                    stem = os.path.splitext(os.path.basename(bsp_file))[0]
                    dest_path = os.path.join(dest_dir, stem + ".map")
                    shutil.move(converted_path, dest_path)
                    last_dest_dir = dest_dir
                    log(f"[gui] -> {dest_path}")
                    ok_count += 1
                    if source_pk3 and (gamebase or mod_folder):
                        stems = shader_stems_from_pk3(source_pk3)
                        if gamebase:
                            register_shaders_in_shaderlist(gamebase, stems, log)
                        if mod_folder:
                            register_shaders_in_shaderlist(mod_folder, stems, log)
                else:
                    log(f"[gui] '{os.path.basename(bsp_file)}' failed "
                        f"(exit code {returncode}).")

            if last_dest_dir:
                self._last_export_dir = last_dest_dir
            log(f"\nDone: {ok_count}/{len(bsp_files)} map(s) converted.")
        except Exception as e:
            log(f"[gui] Unexpected error: {e}")
        finally:
            self.work_queue.put(None)

    def _on_job_finished(self):
        self.busy = False
        self.convert_btn.configure(state="normal")
        self.status_label.configure(text="Done")
        self.open_export_btn.configure(state="normal")

    def _open_export_folder(self):
        target = self._last_export_dir
        if not target and self.source_mode.get() == "bsp" and self.bsp_path.get():
            target = default_export_dir(self.bsp_path.get())
        if target and os.path.isdir(target):
            os.startfile(target)
        else:
            messagebox.showinfo("Export folder", "Can't find the export folder yet.")

    def _on_close(self):
        self._save_current_config()
        self.destroy()


if __name__ == "__main__":
    app = App()
    app.mainloop()
