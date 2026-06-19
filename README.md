<p align="center">
  <img src="bsp2map_logo.png" width="320" alt="BSP to MAP Converter logo">
</p>

# BSP to MAP Converter

Decompile a Jedi Academy or Jedi Outcast (`.bsp`) map back into a `.map` source file you can open and edit in a Radiant-family editor (GtkRadiant, NetRadiant-custom, ...). Handy if a map's original `.map` source got lost and someone wants to touch up or rebuild on top of it.

It comes in two forms:
- **`BSP2MAP_Converter.exe`** — a standalone GUI, no installation needed.
- **`Convert_BSP_to_MAP.bat`** — drag one or more `.bsp` files onto it for a quick, no-GUI conversion.

Both drive `q3map2`'s built-in decompiler (`-convert -format map`) to do the actual work, so a `q3map2.exe` with the right game support needs to be installed (see below) — this tool doesn't reimplement BSP parsing itself. No Blender involved here, unlike the [BSP to FBX converter](../bsp2fbx) elsewhere in `tools/`.

Jedi Academy and Jedi Outcast use similar but not identical BSP formats - decompiling with the wrong one produces broken-looking geometry and textures, so pick the right **Game** in the GUI (or `GAME=` in the `.bat`) for the map you're converting.

## What you need installed

A copy of **GtkRadiant** or **NetRadiant-custom** that ships a `q3map2.exe` with Jedi Academy (`-game ja`) and/or Jedi Outcast (`-game jk2`) support — that's the `gamepacks/ja.game` and `gamepacks/jk2.game` files or folders sitting next to `q3map2.exe`. Two known-good sources:
- **[NetRadiant-custom](https://github.com/Garux/netradiant-custom/releases)** — actively maintained, ships both out of the box.
- **[GtkRadiant 1.6.4 ("ZeroRadiant" build) on JKHub](https://jkhub.org/files/file/1705-gtk-radiant-164/)** — older, but built specifically for the JKA mapping community with JA support already wired in.

Either is a plain folder you extract — no installer needed, and Radiant itself doesn't need to be opened for this tool to work (it only calls `q3map2.exe`).

## How to use it

### GUI (`BSP2MAP_Converter.exe`)
1. Pick **Game**: Jedi Academy or Jedi Outcast, matching the map you're converting.
2. Point it at `q3map2.exe` inside your GtkRadiant/NetRadiant-custom folder (auto-detected if it can find one with support for the picked game).
3. **Strongly recommended**: point it at your `GameData/base` folder. Without it, q3map2 can't find any of the map's actual texture images - not just a wall of `Couldn't find image for shader ...` warnings, but **wrong texture scale on the result** too (it has to guess an image's pixel size to compute scale when it can't find the real file). Set this for every conversion, not just maps you know ship custom shaders.
4. If the map was built for a mod that ships its own assets in a separate folder beside `base` (e.g. Movie Battles II's `GameData/MBII`), also fill in **Extra mod folder** with that path - mirrors how the real game layers a mod's assets on top of `base`. Maps built for that mod often reference textures that only exist there.
5. Pick a source: either an already-extracted `.bsp` file, or a `.pk3` directly (it'll list the maps inside so you can pick one or more — no manual extracting needed).
6. Optionally pick an export folder (defaults to a `map_export` folder next to the map).
7. Optionally tick **Fast** (skip texture alignment reconstruction — quicker, but uglier UVs) or **Force** (try to read broken/unsupported BSPs too — `q3map2` may crash).
8. Click **Convert**. The resulting `.map` is named after the source `.bsp` (the `_converted` suffix `q3map2` adds is dropped).

#### Why the `GameData/base` (and extra mod folder) fields matter
`q3map2` only knows which `.shader` files to read from `shaders/shaderlist.txt`. If your `base` folder has a loose `shaders/shaderlist.txt` sitting in it (common on real JKA installs - it's the stock list, or a leftover from some other mod), `q3map2` treats that as the *complete* list and silently ignores any custom map's own shader file, even though it ships right there in the map's `.pk3`. That shows up as a wall of `Couldn't find image for shader ...` warnings for textures that do exist - and, since q3map2 can't read that image's real pixel size either, wrong texture scale on the result.

When you set these fields, the tool hardlinks just the `.pk3` files from `base` (and the extra mod folder, if set) into a single private staging copy (your real install is never modified) with no loose `shaderlist.txt` in it, so `q3map2` falls back to loading every shader script it can find - including the map's own, and a mod's. If that turns up a broken `.shader` file in some unrelated installed mod (large, long-running JKA installs accumulate plenty), the tool detects which `.pk3` `q3map2` choked on, excludes just that one, and retries automatically.

That staging copy shows up as a hidden `_bsp2map_clean_gamebase` folder right next to your `base` folder (hardlinks only work within the same drive, so it can't live in a generic temp folder elsewhere) - it's reused between runs, costs no real disk space, and is safe to delete any time; the tool just rebuilds it on the next conversion.

That staging copy only helps the conversion itself - it has no effect on a separately running Radiant editor, which reads shaders through its own configured engine/project paths. So after a successful conversion, the tool also looks at the shader scripts the source `.pk3` ships (`shaders/*.shader` inside it) and **appends** any that are missing to the real, loose `shaders/shaderlist.txt` in `GameData/base` (and in the extra mod folder too, if it has its own) - so Radiant's own texture browser and viewport can find them too when you open the result. It only ever appends (never removes or reorders anything already there), skips names already present, and makes a one-time `shaderlist.txt.bak` backup before its first change. This only happens for maps picked as a `.pk3` (or a `.bsp` previously extracted from one by this tool, so the original `.pk3` can be traced back) - a bare `.bsp` with no known source `.pk3` is skipped.

### Drag-and-drop (`Convert_BSP_to_MAP.bat`)
Open the `.bat` in a text editor first and set `Q3MAP2=` to your `q3map2.exe` path, and `GAME=` to `ja` or `jk2`.

Then just drag one or more `.bsp` files onto it. Each `.map` lands right next to its `.bsp`, named `name_converted.map` (the `.bat` doesn't move/rename it the way the GUI does, and it doesn't have the `GameData/base` shader fix above - for a map with custom shaders, use the GUI).

## Known limitations

Decompiling a BSP is inherently lossy — it reconstructs brushes and patches from the compiled geometry, it doesn't recover the original source file byte-for-byte:
- Texture alignment can come back slightly off and need manual touch-up.
- Some light entity keys and `misc_model` placements may not survive the round-trip.
- A small number of maps can still fail outright if `q3map2` hits something it doesn't understand — try the **Force** option for those.
- Windows only.

## Rebuilding the `.exe` from source

```
pip install pyinstaller pillow
python -m PyInstaller --clean --noconfirm BSP2MAP_Converter.spec
```

The built `.exe` will be in `dist/`.

## Credits

- [q3map2](https://github.com/Garux/netradiant-custom) (part of GtkRadiant / NetRadiant) — does all the actual BSP decompiling this tool depends on.
