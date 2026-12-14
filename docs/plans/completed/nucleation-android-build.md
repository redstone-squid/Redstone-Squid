# Nucleation on Termux

[The Termux wrapper](../../../scripts/termux.sh) works around three failures found
when building `nucleation==0.10.14` from source on aarch64 Android, API 24,
with Python 3.14.6. Each issue includes a reproducer. Check it against the
[pinned version](../../../pyproject.toml) before removing the workaround.

| Issue | Symptom | Workaround |
| --- | --- | --- |
| [#38](https://github.com/Schem-at/Nucleation/issues/38) | `rquickjs-sys` lacks Android bindings. Removing more features leaves unresolved C++ symbols. | Enable the `bridge-full` features except `scripting-js`. |
| [#36](https://github.com/Schem-at/Nucleation/issues/36) | Import fails on `PyExc_ImportError`. CMake discovers `Python_SABI_LIBRARY` but links against `Python3_SABI_LIBRARY`. | Set `Python3_SABI_LIBRARY` to Termux’s stable ABI shim, `$PREFIX/lib/libpython3.so`. |
| [#37](https://github.com/Schem-at/Nucleation/issues/37) | The renderer fails to import on `ANativeWindow_setBuffersGeometry`. | Set `CMAKE_MODULE_LINKER_FLAGS=-landroid`. The extension is a CMake `MODULE`. |

Pass the definitions through `CMAKE_ARGS` to override cached values. For PyO3
extensions, the [linker wrapper](../../../scripts/android-link-with-libpython3.sh)
keeps `libpython3` in `DT_NEEDED` by repeating `-lpython3` with `--no-as-needed`.
Setting Rust flags alone left `cryptography` and `jsonschema-rs` unable to import.

The August 2026 device check covered imports, schematic round trips,
fingerprints and tick simulation. Rendering also needed a cross-platform
[adapter change](../../../squid/core/schematics/infrastructure/nucleation_adapter.py)
to call `RenderConfig.create(width, height)` before `set_isometric()`.
