# Third-party notices

SkyDive is distributed under the MIT License (see `LICENSE`). This file lists the third-party material it contains
or depends on, and what each licence asks of anyone who redistributes SkyDive.

## Code SkyDive is built on

SkyDive was developed from the source code of **Freefall** (MIT License, Copyright (c) 2026 Freefall contributors),
at commit `736c8378bb37fabd003f4554ce3ec6a4c71f6af8` of https://github.com/walidboulanouar/freefall. Its copyright
and permission notice is reproduced in `LICENSE`, as the MIT License requires, and must stay with every copy or
substantial portion of the software.

The following later contributions by members of that project's community are included, credited in the commits
that brought them in:

| Change | Author |
|---|---|
| Forced recursive `rm` denied however its flags are written | @Oshikaka |
| Downloads run by Python, Perl, Ruby, Node, PHP or osascript denied | @myselfshravan |
| Deny rules and confirm combos for Linux clients | @frieddeli |
| Windows `^` and backtick obfuscation normalized before the deny check | @Yoosuf01 |
| Drive keystrokes stop when the shared app loses focus (Private mode) | @ArcQian-bit |
| Live's stop tool no longer cancels itself | @Theskr142 |
| Redaction of GitHub, Google OAuth, AWS, Slack, GitLab, npm, PyPI and Docker tokens | @prajwalsinha-ai |
| A reply cut off at the output limit never runs its unfinished last line (Chat Completions, Vercel) | @yutianjiang39 |
| Anthropic `max_tokens` cut-off; incomplete Vercel tool calls | @Theskr142 |
| Malformed OpenAI Decisions replies raise `ValueError`; Jev `noul` answers keep their confidence (upstream #255) | @751836594 |
| Unicode line separators inside streamed JSON no longer split an SSE line (upstream #475) | @yutianjiang39 |
| A rejected line skips the rest of its turn and cannot end the task (upstream #289: tests and design) | @Theskr142 |
| Live never clicks an unrelated element when "none of these" ties or wins (upstream #307) | @Theskr142 |
| A push-to-talk recording with a bad chunk is dropped whole, never transcribed in part (upstream #292) | @Theskr142 |
| A Live pump that dies ends the Live session instead of leaving it half-running (upstream #204) | @MSedgeMC |
| Refused and denied lines start no app-response clock and never crash clock reports (upstream #328) | @chenyangsu |
| Only a completed Codex turn counts; one timer bounds the turn and a cancel is never lost (upstream #693) | @Theskr142 |
| Idea: a takeover during a safety check skips the line and its prompt (upstream #327; written for SkyDive) | @Theskr142 |
| macOS frame numbers keep increasing when capture restarts (upstream #319) | @chenyangsu |
| macOS retries a screen change whose JPEG failed instead of losing it (upstream #681) | @Theskr142 |
| Windows privacy tests fail if UI Automation misses the password field (upstream #99) | @Theskr142 |
| Ideas: redacting error text before truncation (@Duggineniakhil); header and token edge cases (@751836594) | — |
| Ideas: MCP clients cannot override the decider (@yokshith09); non-loopback `--host` needs an opt-in (@TinkeringDao) | — |
| Idea: a stop or a takeover wins over an in-flight completion check, and a takeover forgets the planned field (upstream #495; written for SkyDive) | @Theskr142 |
| Idea: check the recipient before a send against strict header fields, with accent and possessive matching (upstream #188; re-implemented so it only adds caution) | @giampaolocasolla |
| Ideas: voice fails closed on incomplete decisions (upstream #445); no whole-utterance copy between partials (upstream #674); written for SkyDive | @Theskr142 |
| Discrete multichannel microphones keep their first channel instead of converting to silence (upstream #713) | @jiangjiangshishi123 |
| Ideas: hands-free consent that names where room audio goes, both voice checks, rejected speech dropped without logging, auto-off (upstream #585; design reviewed, written for SkyDive) | @ThalesMMS |
| Idea: a diagnostics bundle of five redacted entries with a payload scrubber and canary tests (upstream #394; written for SkyDive) | @merdiofriviaisherebitch |
| Reports with measurements and suggested fixes: the Windows client kept the startup monitor layout (upstream #748) and UIA actions in Background mode took the foreground while a blocked SetFocus reported success (upstream #747); fixes written for SkyDive | @Ch1nYu |

## Bundled or linked dependencies

Exact versions are pinned in `pyproject.toml`, `tools/release/brain-lock.txt` (hash-locked for the macOS DMG; the
AppImage and the MSI install the part that applies to them), `tools/release/brain-lock-windows.txt` (hash-locked
pins only the MSI installs) and `native/Cargo.lock`. The Swift app uses only Apple system frameworks.

**Obligations when redistributing builds:**
- **MIT, BSD, ISC, PSF and Apache-2.0** dependencies need their licence texts to ship with binary distributions.
  - In the DMG, the bundled Python packages keep their `LICENSE` files in their `*.dist-info` folders.
  - The AppImage and the MSI ship the licence, copyright and notice files of every Rust crate compiled into
    their client in `THIRD_PARTY_LICENSES-rust.txt`, next to `LICENSE` and this file (AppImage:
    `usr/share/doc/skydive/`; MSI: the install folder). `native/linux/packaging/build-appimage.sh` and
    `native/windows/packaging/build-msi.ps1` write it with `tools/release/rust_licenses.py bundle`, which fails
    the build when a crate other than an MIT one ships no licence file.
  - The AppImage and the MSI also keep `setuptools` and the standalone CPython's `pip`, each with its licence files
    in its `*.dist-info` folder (setuptools' vendored packages in theirs, under `setuptools/_vendor`). The DMG
    removes both.
- **Apache-2.0 components that carry a `NOTICE` file** need that notice reproduced as well. No Rust crate compiled
  into a SkyDive client ships a `NOTICE` file; `rust_licenses.py bundle` copies any it finds.
- **IJG (jpeg-encoder, Linux client):** binary distributions must state: "this software is based in part on the work
  of the Independent JPEG Group."
- **The embedded Python runtime** of the DMG, the AppImage and the MSI (python-build-standalone) is under the
  Python Software Foundation License, plus the licences of the libraries it bundles (OpenSSL, SQLite, libffi, zlib,
  among others; the runtime tables below). The `install_only` archive the builds unpack carries only CPython's
  `LICENSE.txt`; the other texts are in the `licenses/` folder of the same build's full archive. Each of the three
  ships `THIRD_PARTY_LICENSES-python-runtime.txt` with the runtime's `LICENSE.txt` and every file of that folder
  (DMG: `SkyDive.app/Contents/Resources/brain/`; AppImage: `usr/share/doc/skydive/`; MSI: the install folder).
  `tools/release/runtime_licenses.py bundle` writes it from the full archive pinned in
  `tools/release/runtime-licenses.json`, and stops the build when the runtime is not one that file covers.
- **Berkeley DB (Sleepycat) is not shipped.** In the Linux runtime it is linked only into CPython's `_dbm` module,
  which `native/linux/packaging/build-appimage.sh` deletes before the licences are written (neither the brain nor
  any locked dependency imports `dbm` or `shelve`). `runtime-licenses.json` records the removal, and
  `runtime_licenses.py bundle` stops the build if the module is still there. The DMG and MSI runtimes have no
  `_dbm`.

**Python, runtime**

| Package | Version | Licence |
|---|---|---|
| mcp | 2.3.0 | MIT License |
| mcp-types | 2.3.0 | MIT License |
| annotated-types | 0.8.0 | MIT |
| attrs | 26.1.0 | MIT |
| cffi | 2.1.1 | MIT-0 |
| pycparser | 3.12 | BSD-3-Clause |
| click | 8.5.1 | BSD-3-Clause |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| httpx-sse | 0.4.3 (releases before the mcp 2 update only) | MIT |
| httpcore2 | 2.18.1 | BSD-3-Clause |
| httpx2 | 2.18.1 | BSD-3-Clause |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| pydantic-settings | 2.16.4 (releases before the mcp 2 update only) | MIT |
| pyjwt | 2.15.1 | MIT |
| python-dotenv | 1.2.4 (releases before the mcp 2 update only) | BSD-3-Clause |
| opentelemetry-api | 1.46.2 | Apache-2.0 |
| python-multipart | 0.0.34 | Apache-2.0 |
| referencing | 0.37.0 | MIT |
| rpds-py | 2026.9.1 | MIT |
| sse-starlette | 3.8.0 | BSD-3-Clause |
| starlette | 1.10.0 | BSD-3-Clause |
| truststore | 0.10.5 | MIT |
| typing-inspection | 0.4.5 | MIT |
| uvicorn | 0.57.0 | BSD-3-Clause |
| pywin32 | 312 (sys_platform == 'win32'; MSI only) | PSF (declared); see the note below the table |
| httpx | 0.29.0 | BSD-3-Clause |
| anyio | 4.16.0 | MIT |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) |
| h11 | 0.16.0 | MIT License |
| httpcore | 1.0.9 | BSD-3-Clause |
| idna | 3.21 | BSD-3-Clause |
| typing-extensions | 4.16.0 | PSF-2.0 |
| websockets | 17.4 | BSD License |
| python-socks | 3.2.2 | Apache-2.0 |
| msgpack | 1.2.4 | Apache-2.0 |
| pillow | 13.0.0 | MIT-CMU |
| mss | 10.2.0 | MIT License |
| pyobjc-core | 13.1 (sys_platform == 'darwin') | MIT |
| pyobjc-framework-Cocoa | 13.1 (sys_platform == 'darwin') | MIT |
| pyobjc-framework-Quartz | 13.1 (sys_platform == 'darwin') | MIT |
| pyobjc-framework-ScreenCaptureKit | 13.1 (sys_platform == 'darwin') | MIT |
| pyobjc-framework-ApplicationServices | 13.1 (sys_platform == 'darwin') | MIT |
| pyobjc-framework-AVFoundation | 13.1 (sys_platform == 'darwin') | MIT |
| pyobjc-framework-CoreMedia | 13.1 (sys_platform == 'darwin') | MIT |
| pyobjc-framework-CoreAudio | 13.1 (sys_platform == 'darwin') | MIT |
| pyobjc-framework-CoreText | 13.1 (sys_platform == 'darwin') | MIT |

pywin32's wheel metadata declares `License: PSF` and no licence expression. The wheel installs more than one
licence: its `*.dist-info/licenses` folder holds BSD-3-Clause texts (`win32`, `com`, `pythonwin`), the GNU LGPL 2.1
(`adodbapi`), MIT (the MAPI stub library), the Scintilla licence and the Python licence (`pythonwin/pywin/idle`).
The MSI installs the whole wheel, these files included.

**Python, extra `voice`**

| Package | Version | Licence |
|---|---|---|
| sounddevice | 0.5.6 | MIT |

**Python, extra `local-stt`**

| Package | Version | Licence |
|---|---|---|
| onnx-asr | 0.13.0 (python_version >= '3.12' and python_version < '3.14') | MIT |
| onnxruntime | 1.23.2 (python_version >= '3.12' and python_version < '3.14') | MIT License |
| numpy | 2.5.5 (python_version >= '3.12' and python_version < '3.14') | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| flatbuffers | 26.12.11 (python_version >= '3.12' and python_version < '3.14') | Apache 2.0 |
| protobuf | 7.37.0 (python_version >= '3.12' and python_version < '3.14') | BSD-3-Clause |
| sympy | 1.14.0 (python_version >= '3.12' and python_version < '3.14') | BSD License |
| mpmath | 1.3.0 (python_version >= '3.12' and python_version < '3.14') | BSD License |
| coloredlogs | 15.0.1 (python_version >= '3.12' and python_version < '3.14') | MIT License |
| humanfriendly | 10.1 (python_version >= '3.12' and python_version < '3.14') | MIT License |
| packaging | 26.4 (python_version >= '3.12' and python_version < '3.14') | Apache-2.0 OR BSD-2-Clause |

**Python, build backend** (`[build-system]` in `pyproject.toml`; in `tools/release/brain-lock.txt`, installed in the
AppImage and MSI brain, removed from the DMG)

| Package | Version | Licence |
|---|---|---|
| setuptools | 84.2.1 | MIT |

**Python, extra `dev`**

| Package | Version | Licence |
|---|---|---|
| pytest | 9.2.0 | MIT |
| iniconfig | 2.3.1 | MIT |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pluggy | 1.7.0 | MIT License |
| pygments | 2.21.0 | BSD-2-Clause |
| coverage | 7.18.0 | Apache-2.0 |

The runtime tables list CPython and every extension module whose entry in the runtime's `PYTHON.json` names a
licence, except those the build deletes (named under the table), with its licence files and the libraries it links, verbatim, also where targets differ (the macOS
`_sqlite3` entry names Zlib, the Linux and Windows ones public domain; the Windows entries name `libcrypto-1_1-x64`
and `libssl-1_1-x64`, while that runtime ships `libcrypto-3-x64.dll` and `libssl-3-x64.dll`). `(system)` links are
loaded at run time: the operating system's libraries, and on macOS and Linux Tcl/Tk's, which the runtime keeps in its
`lib/` folder. The DMG removes tkinter and the Tcl/Tk libraries. On Windows, `PYTHON.json` names no licence for
pyexpat, _decimal and zlib; the bundle carries `LICENSE.expat.txt`, `LICENSE.mpdecimal.txt` and `LICENSE.zlib.txt`
all the same. The Windows runtime is not pinned in the tree (the `SKYDIVE_PY_URL` and `SKYDIVE_PY_SHA256`
repository variables): its table is for the archive `runtime-licenses.json` records, and `build-msi.ps1` stops on
any other. Generated by `tools/release/runtime_licenses.py table`; `runtime_licenses.py check`, run by the release
tests, fails when the tables or `runtime-licenses.json` drift from the runtimes the DMG and the AppImage pin.

<!-- runtime-licenses: generated by tools/release/runtime_licenses.py table; do not edit -->

**Python runtime in the macOS DMG: CPython 3.13.18 (aarch64-apple-darwin), python-build-standalone 20261124**

| Module | Licence (PYTHON.json) | Licence files | Links |
|---|---|---|---|
| CPython | Python-2.0, CNRI-Python | LICENSE.cpython.txt | — |
| _bz2 | bzip2-1.0.6 | LICENSE.bzip2.txt | bz2 |
| _ctypes | MIT | LICENSE.libffi.txt | dl (system), ffi |
| _curses | X11 | LICENSE.ncurses.txt | ncurses (system) |
| _curses_panel | X11 | LICENSE.ncurses.txt | ncurses (system), panel (system) |
| _decimal | BSD-2-Clause | LICENSE.mpdecimal.txt | m (system), mpdec |
| _hashlib | Apache-2.0 | LICENSE.openssl-3.txt | crypto |
| _lzma | 0BSD | LICENSE.liblzma.txt | lzma, pthread (system) |
| _sqlite3 | Zlib | LICENSE.sqlite.txt, LICENSE.zlib-ng.txt, LICENSE.zlib.txt | sqlite3, z (system) |
| _ssl | Apache-2.0 | LICENSE.openssl-3.txt | crypto, ssl |
| _tkinter | TCL, Zlib | LICENSE.tcl.txt, LICENSE.zlib-ng.txt, LICENSE.zlib.txt | CoreFoundation (system framework), pthread (system), tcl9.0 (system), tcl9tk9.0 (system), tclstub, tkstub, z (system) |
| _uuid | BSD-3-Clause | LICENSE.libuuid.txt | uuid |
| binascii | Zlib | LICENSE.zlib-ng.txt, LICENSE.zlib.txt | z (system) |
| pyexpat | MIT | LICENSE.expat.txt | expat |
| readline | BSD-3-Clause | LICENSE.libedit.txt | edit (system) |
| zlib | Zlib | LICENSE.zlib-ng.txt, LICENSE.zlib.txt | z (system) |

**Python runtime in the Linux AppImage: CPython 3.12.16 (x86_64-unknown-linux-gnu), python-build-standalone 20261124**

| Module | Licence (PYTHON.json) | Licence files | Links |
|---|---|---|---|
| CPython | Python-2.0, CNRI-Python | LICENSE.cpython.txt | — |
| _bz2 | bzip2-1.0.6 | LICENSE.bzip2.txt | bz2 |
| _ctypes | MIT | LICENSE.libffi.txt | dl (system), ffi |
| _curses | X11 | LICENSE.ncurses.txt | ncursesw |
| _curses_panel | X11 | LICENSE.ncurses.txt | ncursesw, panelw |
| _decimal | BSD-2-Clause | LICENSE.mpdecimal.txt | mpdec |
| _hashlib | Apache-2.0 | LICENSE.openssl-3.txt | crypto |
| _lzma | 0BSD | LICENSE.liblzma.txt | lzma, pthread (system) |
| _sqlite3 | public domain | LICENSE.sqlite.txt | dl (system), m (system), pthread (system), sqlite3 |
| _ssl | Apache-2.0 | LICENSE.openssl-3.txt | crypto, ssl |
| _tkinter | MIT, TCL, X11, Zlib | LICENSE.libX11.txt, LICENSE.libXau.txt, LICENSE.libxcb.txt, LICENSE.tcl.txt, LICENSE.zlib-ng.txt, LICENSE.zlib.txt | X11, Xau, dl (system), m (system), pthread (system), tcl9.0 (system), tcl9tk9.0 (system), tclstub, tkstub, xcb, z |
| _uuid | BSD-3-Clause | LICENSE.libuuid.txt | uuid |
| binascii | Zlib | LICENSE.zlib-ng.txt, LICENSE.zlib.txt | z |
| pyexpat | MIT | LICENSE.expat.txt | expat |
| readline | BSD-3-Clause, X11 | LICENSE.libedit.txt, LICENSE.ncurses.txt | edit, ncursesw |
| zlib | Zlib | LICENSE.zlib-ng.txt, LICENSE.zlib.txt | z |

Not shipped: the Linux AppImage build deletes `_dbm` (Sleepycat, LICENSE.bdb.txt; links db): `lib/python3*/lib-dynload/_dbm*.so`.

**Python runtime in the Windows MSI: CPython 3.12.16 (x86_64-pc-windows-msvc), python-build-standalone 20261124**

| Module | Licence (PYTHON.json) | Licence files | Links |
|---|---|---|---|
| CPython | Python-2.0, CNRI-Python | LICENSE.cpython.txt | — |
| _bz2 | bzip2-1.0.6 | LICENSE.bzip2.txt | — |
| _ctypes | MIT | LICENSE.libffi.txt | libffi-8.dll |
| _hashlib | Apache-2.0 | LICENSE.openssl-3.txt | ws2_32 (system), libcrypto-1_1-x64.dll |
| _lzma | 0BSD | LICENSE.liblzma.txt | — |
| _sqlite3 | public domain | LICENSE.sqlite.txt | sqlite3.dll |
| _ssl | Apache-2.0 | LICENSE.openssl-3.txt | crypt32 (system), ws2_32 (system), libcrypto-1_1-x64.dll, libssl-1_1-x64.dll |
| _tkinter | TCL | LICENSE.tcl.txt, LICENSE.tix.txt | tcl86t.dll, tk86t.dll, zlib1.dll |
| _uuid | BSD-3-Clause | LICENSE.libuuid.txt | rpcrt4 (system) |

<!-- runtime-licenses: end -->

The Rust table lists every crate in `native/Cargo.lock`, with the licence expression its own `Cargo.toml` declares
(verbatim; `Apache-2.0/MIT` is the older spelling of `Apache-2.0 OR MIT`). The lockfile holds every feature, the
Linux client's `pipewire` feature included (the AppImage is built with it), and every target, so the table also
lists crates that no SkyDive binary contains: build-time tools that only run during the build (bindgen, clang-sys,
libloading, cc, pkg-config, system-deps, cfg-expr, target-lexicon, regex, nom 7, and the like generate the PipeWire
bindings; autocfg serves build scripts), crates that only optional features of other crates would use, and crates
for other platforms. `tools/release/rust_licenses.py check`, run by the release tests, fails when the table and the
lockfile differ or a licence differs from the crate's `Cargo.toml`; `cargo-deny` checks every feature. Compiled into
the clients (normal dependencies, proc macros included; `rust_licenses.py list`):

- Windows client (`skydive-windows`, x86_64-pc-windows-msvc), in the MSI: 50 crates.
- Linux client (`skydive-linux --features pipewire`, x86_64-unknown-linux-gnu), in the AppImage: 103 crates. The
  `pipewire` feature adds pipewire, pipewire-sys, libspa, libspa-sys, nom 8.0.0 and cookie-factory (all MIT). The
  client uses the system's libpipewire-0.3 at run time; the AppImage does not bundle it.
- The macOS DMG contains no Rust.

**Rust (native/Cargo.lock), 165 crates**

| Crate | Version | Licence |
|---|---|---|
| aho-corasick | 1.1.5 | Unlicense OR MIT |
| annotate-snippets | 0.11.5 | MIT OR Apache-2.0 |
| anstyle | 1.0.14 | MIT OR Apache-2.0 |
| async-broadcast | 0.7.2 | MIT OR Apache-2.0 |
| async-channel | 2.5.0 | Apache-2.0 OR MIT |
| async-executor | 1.14.1 | Apache-2.0 OR MIT |
| async-io | 2.6.0 | Apache-2.0 OR MIT |
| async-lock | 3.5.0 | Apache-2.0 OR MIT |
| async-process | 2.5.0 | Apache-2.0 OR MIT |
| async-recursion | 1.2.0 | MIT OR Apache-2.0 |
| async-signal | 0.2.14 | Apache-2.0 OR MIT |
| async-task | 4.7.1 | Apache-2.0 OR MIT |
| async-trait | 0.1.92 | MIT OR Apache-2.0 |
| atomic-waker | 1.1.2 | Apache-2.0 OR MIT |
| autocfg | 1.5.1 | Apache-2.0 OR MIT |
| bindgen | 0.72.1 | BSD-3-Clause |
| bitflags | 2.13.2 | MIT OR Apache-2.0 |
| block-buffer | 0.12.2 | MIT OR Apache-2.0 |
| blocking | 1.7.0 | Apache-2.0 OR MIT |
| bumpalo | 3.20.4 | MIT OR Apache-2.0 |
| bytes | 1.12.2 | MIT |
| cc | 1.12.0 | MIT OR Apache-2.0 |
| cexpr | 0.6.0 | Apache-2.0/MIT |
| cfg-expr | 0.20.11 | MIT OR Apache-2.0 |
| cfg-if | 1.0.5 | MIT OR Apache-2.0 |
| chacha20 | 0.10.2 | MIT OR Apache-2.0 |
| clang-sys | 1.9.1 | Apache-2.0 |
| cmov | 0.5.4 | Apache-2.0 OR MIT |
| concurrent-queue | 2.5.0 | Apache-2.0 OR MIT |
| const-oid | 0.10.3 | Apache-2.0 OR MIT |
| cookie-factory | 0.3.3 | MIT |
| cpufeatures | 0.3.2 | MIT OR Apache-2.0 |
| crossbeam-utils | 0.8.23 | MIT OR Apache-2.0 |
| crypto-common | 0.2.2 | MIT OR Apache-2.0 |
| ctutils | 0.4.4 | Apache-2.0 OR MIT |
| data-encoding | 2.11.1 | MIT |
| digest | 0.11.3 | MIT OR Apache-2.0 |
| either | 1.19.0 | MIT OR Apache-2.0 |
| endi | 1.1.1 | MIT |
| enumflags2 | 0.7.12 | MIT OR Apache-2.0 |
| enumflags2_derive | 0.7.12 | MIT OR Apache-2.0 |
| equivalent | 1.0.3 | Apache-2.0 OR MIT |
| errno | 0.3.15 | MIT OR Apache-2.0 |
| event-listener | 5.4.2 | Apache-2.0 OR MIT |
| event-listener-strategy | 0.5.4 | Apache-2.0 OR MIT |
| fastrand | 2.5.0 | Apache-2.0 OR MIT |
| find-msvc-tools | 0.1.16 | MIT OR Apache-2.0 |
| futures-core | 0.3.34 | MIT OR Apache-2.0 |
| futures-io | 0.3.34 | MIT OR Apache-2.0 |
| futures-lite | 2.6.1 | Apache-2.0 OR MIT |
| futures-task | 0.3.34 | MIT OR Apache-2.0 |
| futures-util | 0.3.34 | MIT OR Apache-2.0 |
| gethostname | 1.1.0 | Apache-2.0 |
| getrandom | 0.4.4 | MIT OR Apache-2.0 |
| glob | 0.3.4 | MIT OR Apache-2.0 |
| hashbrown | 0.17.2 | MIT OR Apache-2.0 |
| heck | 0.5.0 | MIT OR Apache-2.0 |
| hermit-abi | 0.5.3 | MIT OR Apache-2.0 |
| hex | 0.4.3 | MIT OR Apache-2.0 |
| hmac | 0.13.0 | MIT OR Apache-2.0 |
| http | 1.6.0 | MIT OR Apache-2.0 |
| httparse | 1.10.1 | MIT OR Apache-2.0 |
| hybrid-array | 0.4.16 | MIT OR Apache-2.0 |
| indexmap | 2.14.2 | Apache-2.0 OR MIT |
| itertools | 0.13.0 | MIT OR Apache-2.0 |
| itoa | 1.0.19 | MIT OR Apache-2.0 |
| jpeg-encoder | 0.6.1 | (MIT OR Apache-2.0) AND IJG |
| js-sys | 0.3.107 | MIT OR Apache-2.0 |
| libc | 0.2.191 | MIT OR Apache-2.0 |
| libloading | 0.8.9 | ISC |
| libspa | 0.10.1 | MIT |
| libspa-sys | 0.10.1 | MIT |
| linux-raw-sys | 0.12.1 | Apache-2.0 WITH LLVM-exception OR Apache-2.0 OR MIT |
| log | 0.4.35 | MIT OR Apache-2.0 |
| memchr | 2.8.4 | Unlicense OR MIT |
| memoffset | 0.9.1 | MIT |
| minimal-lexical | 0.2.1 | MIT/Apache-2.0 |
| nom | 7.1.3 | MIT |
| nom | 8.0.0 | MIT |
| once_cell | 1.21.4 | MIT OR Apache-2.0 |
| ordered-stream | 0.2.0 | MIT OR Apache-2.0 |
| parking | 2.2.1 | Apache-2.0 OR MIT |
| pin-project-lite | 0.2.19 | Apache-2.0 OR MIT |
| piper | 0.2.5 | MIT OR Apache-2.0 |
| pipewire | 0.10.1 | MIT |
| pipewire-sys | 0.10.1 | MIT |
| pkg-config | 0.3.34 | MIT OR Apache-2.0 |
| polling | 3.11.0 | Apache-2.0 OR MIT |
| proc-macro-crate | 3.5.0 | MIT OR Apache-2.0 |
| proc-macro2 | 1.0.107 | MIT OR Apache-2.0 |
| quote | 1.0.47 | MIT OR Apache-2.0 |
| r-efi | 7.2.0 | MIT OR Apache-2.0 OR LGPL-2.1-or-later |
| rand | 0.10.5 | MIT OR Apache-2.0 |
| rand_core | 0.10.1 | MIT OR Apache-2.0 |
| regex | 1.13.2 | MIT OR Apache-2.0 |
| regex-automata | 0.4.19 | MIT OR Apache-2.0 |
| regex-syntax | 0.8.12 | MIT OR Apache-2.0 |
| rustc-hash | 2.1.3 | Apache-2.0 OR MIT |
| rustix | 1.1.6 | Apache-2.0 WITH LLVM-exception OR Apache-2.0 OR MIT |
| rustversion | 1.0.23 | MIT OR Apache-2.0 |
| serde | 1.0.230 | MIT OR Apache-2.0 |
| serde_core | 1.0.230 | MIT OR Apache-2.0 |
| serde_derive | 1.0.230 | MIT OR Apache-2.0 |
| serde_json | 1.0.157 | MIT OR Apache-2.0 |
| serde_repr | 0.1.21 | MIT OR Apache-2.0 |
| serde_spanned | 1.1.3 | MIT OR Apache-2.0 |
| sha1 | 0.11.0 | MIT OR Apache-2.0 |
| sha2 | 0.11.3 | MIT OR Apache-2.0 |
| shlex | 1.3.0 | MIT OR Apache-2.0 |
| shlex | 2.0.1 | MIT OR Apache-2.0 |
| signal-hook-registry | 1.4.8 | MIT OR Apache-2.0 |
| slab | 0.4.12 | MIT |
| smallvec | 1.16.6 | MIT OR Apache-2.0 |
| syn | 2.0.119 | MIT OR Apache-2.0 |
| syn | 3.0.10 | MIT OR Apache-2.0 |
| system-deps | 7.0.8 | MIT OR Apache-2.0 |
| target-lexicon | 0.13.5 | Apache-2.0 WITH LLVM-exception |
| tempfile | 3.27.0 | MIT OR Apache-2.0 |
| thiserror | 2.0.21 | MIT OR Apache-2.0 |
| thiserror-impl | 2.0.21 | MIT OR Apache-2.0 |
| toml | 1.2.3+spec-1.1.0 | MIT OR Apache-2.0 |
| toml_datetime | 1.1.3+spec-1.1.0 | MIT OR Apache-2.0 |
| toml_edit | 0.25.21+spec-1.1.0 | MIT OR Apache-2.0 |
| toml_parser | 1.1.7+spec-1.1.0 | MIT OR Apache-2.0 |
| toml_writer | 1.2.0+spec-1.1.0 | MIT OR Apache-2.0 |
| tracing | 0.1.44 | MIT |
| tracing-attributes | 0.1.31 | MIT |
| tracing-core | 0.1.36 | MIT |
| tungstenite | 0.30.0 | MIT OR Apache-2.0 |
| typenum | 1.20.1 | MIT OR Apache-2.0 |
| uds_windows | 1.2.1 | MIT |
| unicode-ident | 1.0.27 | (MIT OR Apache-2.0) AND Unicode-3.0 |
| unicode-width | 0.2.3 | MIT OR Apache-2.0 |
| uuid | 1.26.1 | Apache-2.0 OR MIT |
| version-compare | 0.2.1 | MIT |
| wasm-bindgen | 0.2.130 | MIT OR Apache-2.0 |
| wasm-bindgen-macro | 0.2.130 | MIT OR Apache-2.0 |
| wasm-bindgen-macro-support | 0.2.130 | MIT OR Apache-2.0 |
| wasm-bindgen-shared | 0.2.130 | MIT OR Apache-2.0 |
| windows | 0.101.0 | MIT OR Apache-2.0 |
| windows-collections | 0.101.0 | MIT OR Apache-2.0 |
| windows-core | 0.101.0 | MIT OR Apache-2.0 |
| windows-future | 0.101.0 | MIT OR Apache-2.0 |
| windows-implement | 0.101.0 | MIT OR Apache-2.0 |
| windows-interface | 0.101.0 | MIT OR Apache-2.0 |
| windows-link | 0.2.1 | MIT OR Apache-2.0 |
| windows-link | 0.101.0 | MIT OR Apache-2.0 |
| windows-numerics | 0.101.0 | MIT OR Apache-2.0 |
| windows-reference | 0.101.0 | MIT OR Apache-2.0 |
| windows-result | 0.101.0 | MIT OR Apache-2.0 |
| windows-strings | 0.101.0 | MIT OR Apache-2.0 |
| windows-sys | 0.61.2 | MIT OR Apache-2.0 |
| windows-threading | 0.101.0 | MIT OR Apache-2.0 |
| windows-time | 0.101.0 | MIT OR Apache-2.0 |
| winnow | 0.7.15 | MIT |
| winnow | 1.0.5 | MIT |
| x11rb | 0.14.0 | MIT OR Apache-2.0 |
| x11rb-protocol | 0.14.0 | MIT OR Apache-2.0 |
| zbus | 5.13.2 | MIT |
| zbus_macros | 5.13.2 | MIT |
| zbus_names | 4.3.1 | MIT |
| zmij | 1.0.23 | MIT |
| zvariant | 5.9.2 | MIT |
| zvariant_derive | 5.9.2 | MIT |
| zvariant_utils | 3.3.0 | MIT |

## Optional components you download separately

None of these are bundled. Each keeps its own terms.

| Component | Used for | Licence |
|---|---|---|
| NVIDIA Parakeet and Canary speech models (ONNX exports by istupakov) | On-device speech-to-text | CC BY 4.0 |
| OpenAI Whisper models (ONNX exports by onnx-community) | On-device speech-to-text | MIT |
| whisper.cpp server | Local speech-to-text over loopback | MIT |
| Dexter-1 pointer model and server (Steelman Labs) | Optional pointer lane | Apache-2.0 |
| Codex CLI (OpenAI) | The `chatgpt:` provider | see its distribution |
