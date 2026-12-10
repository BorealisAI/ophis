# Install Ophis

Ophis 0.7.0 is a fork of CPython 3.14.7 whose runtime contains a small
language model. It adds a `posit "<intent>" given <context>` expression and a
hook that lets the model resolve a failing operation in place. It is research
code: use it in a lab, never in a real application. The model can be wrong.

This file is written to be followed by a coding agent, top to bottom, without
improvising. Every command here exists as shown. Run each one and check its
result before going on.

The result is one directory, `~/.ophis`, and one command, `~/.ophis/bin/ophis`.
The install never uses `sudo`, never prompts, and writes nothing outside
`~/.ophis` unless you pass `--add-to-path`. It does not replace or shadow
`python3`: `~/.ophis/bin` holds only `ophis` and `ophis-uninstall`.

## Requirements

Run these and compare with the expected result.

```sh
uname -sm                         # expect: Darwin arm64
sysctl -n hw.memsize              # expect 17179869184 (16 GB) or more, for the model
df -g ~ | tail -1                 # 4th column: GB free; need 12, or 3 with --no-model
xcode-select -p                   # expect a path; if it fails: xcode-select --install
git --version                     # expect a version; it comes with the tools above
brew list --versions openssl@3 xz # expect two lines; if not: brew install openssl@3 xz
```

- macOS on Apple silicon only. Nothing else has been tested, and the installer
  refuses anything else.
- 16 GB of memory for the model. With less, the install still succeeds but
  skips the model (`model=skipped`); `--force-model` fetches it anyway.
- 12 GB of free disk, or 3 GB with `--no-model`.
- Network access, to clone the source, fetch the model engine (llama.cpp) and
  download the model (7.1 GB). Nothing uses the network after the install.
- The install path may contain only the characters `A-Za-z0-9/._+@-`. A path
  with a space, a quote or a `$` is refused (`reason=unsafe-prefix`). The same
  rule applies to the shell file given to `--add-to-path`
  (`reason=unsafe-shell-file`) and to the file given to `--model`
  (`reason=unsafe-model-path`).

## Install

The install command runs for a long time: the build takes 5 to 15 minutes,
and downloading the model takes longer than that on most connections. Run it
in the background, or with a timeout of at least 30 minutes plus the download
time. If your tool cut it off, there may be no final line: read
`tail ~/.ophis/install.log`, then run the same command again; it resumes. A
run stopped by Ctrl-C or a kill ends with `reason=interrupted`.

Clone the release into `~/.ophis/src`, check the machine, then install:

```sh
git clone --depth 1 --branch ophis-0.7.0 https://github.com/BorealisAI/ophis ~/.ophis/src
~/.ophis/src/Tools/ophis/install.sh --preflight-only
~/.ophis/src/Tools/ophis/install.sh
```

If `~/.ophis/src` already exists (you are rerunning after a failure, or
starting over from the top of this file), skip the clone: `git clone` refuses
to write into an existing directory. Rerun only the install command. This line
does both cases:

```sh
[ -d ~/.ophis/src ] || git clone --depth 1 --branch ophis-0.7.0 https://github.com/BorealisAI/ophis ~/.ophis/src
~/.ophis/src/Tools/ophis/install.sh
```

`--preflight-only` checks everything listed above, changes nothing, and ends
with `OPHIS-INSTALL PREFLIGHT OK prefix=<dir>`. Run it first. If it fails, it
prints every problem with its fix, then one `OPHIS-INSTALL FAILED` line (see
[If it fails](#if-it-fails)).

The same in one line, through the bootstrap script, which does the clone for
you:

```sh
curl -fsSL https://raw.githubusercontent.com/BorealisAI/ophis/ophis-0.7.0/Tools/ophis/bootstrap.sh | sh
curl -fsSL https://raw.githubusercontent.com/BorealisAI/ophis/ophis-0.7.0/Tools/ophis/bootstrap.sh | sh -s -- --preflight-only
```

Options (all optional; `~/.ophis/src/Tools/ophis/install.sh --help` lists them):

- `--no-model`: install without the model. `posit` and healing will not work
  until you run `~/.ophis/bin/ophis -m ophis.setup` later.
- `--model FILE`: use a GGUF file you already have (for example
  `gemma-4-12b-it-Q4_K_M.gguf`) instead of downloading it. The install links to
  the file; it does not copy it, and the uninstaller removes only the link.
- `--add-to-path`: append one line, `export PATH="/Users/you/.ophis/bin:$PATH"`
  (with your own path), tagged `# added by ophis-install`, to `~/.zshrc` (or to the file named by
  `--shell-file FILE`). Without it nothing outside `~/.ophis` is touched, and
  the last lines of the run show the line to add yourself.
- `--prefix DIR`: install somewhere other than `~/.ophis` (`OPHIS_HOME` does the
  same). The rest of this file assumes `~/.ophis`.
- `--force-model`, `--without-workbench`, `--jobs N`: see `--help`.

The installer never reads standard input, so it can run unattended.
Everything it prints is also appended to `~/.ophis/install.log`. If it stops,
run the same command again: it resumes after the last finished stage, and a
download continues where it stopped. The `fix` of a failure that a rerun
resolves is that command, with the installer's full path and the options you
gave.

The installer ignores the interpreter's own settings for its run:
`OPHIS_MODEL`, `OPHIS_MODELS_DIR`, `OPHIS_SEALED`, `OPHIS_LIVE_HEAL`,
`OPHIS_SMART_ERRORS`, `OPHIS_WORKBENCH`, `OPHIS_DISABLE_WORKBENCH`,
`OPHIS_PERSIST` and `OPHIS_BRAIN` are unset, and one `note:` line names those
that were set. So the model always goes into `~/.ophis`, and the checks run
the interpreter as installed. `OPHIS_HOME` is still read.

## What success looks like

The last lines of a successful run (paths shortened):

```text
==> [5/6] verify
==> [6/6] report
to put ophis on your PATH, add this line to your shell file:
  export PATH="/Users/you/.ophis/bin:$PATH"
to remove everything: /Users/you/.ophis/bin/ophis-uninstall --yes
OPHIS-INSTALL OK prefix=/Users/you/.ophis version=0.7.0 model=installed
```

The last line is the one to check: it starts with `OPHIS-INSTALL OK`, and
`model=` is `installed` or `skipped`. The exit status is 0.

Then check the result yourself:

```sh
~/.ophis/bin/ophis --version          # expect: Python 3.14.7 (Ophis 0.7.0)
~/.ophis/bin/ophis -m ophis.doctor
```

A healthy report (memory and GPU depend on the Mac):

```text
ok    version   Ophis 0.7.0 on Python 3.14.7, built from 1eefd12276c
ok    platform  darwin arm64
ok    memory    24 GiB
ok    engine    _ophis_llm loaded
ok    gpu       MTL0 (Apple M5 Pro)
ok    model     /Users/you/.ophis/python/share/ophis/models/gemma-4-12b-it-Q4_K_M.gguf (size matches; --verify checks the checksum)
ok    workbench included
ok    path      /Users/you/.ophis/bin/ophis
ok    settings  no OPHIS_* variables set
ophis doctor: ok
```

`warn` lines are not failures: `path` warns until `~/.ophis/bin` is on `PATH`,
and `model` warns after `--no-model`. Each warning prints its `fix:`. The
doctor exits 1 only when a check says `fail`. To also run one real `posit`
(loads the model, tens of seconds), use
`~/.ophis/bin/ophis -m ophis.doctor --run`.

## Time and disk

- Time: the build and install take about 5 to 15 minutes, depending on the
  Mac (5 minutes 16 seconds measured on an M5 Pro, from preflight to
  `OPHIS-INSTALL OK`, with the model linked from an existing file).
  Downloading the 7.1 GB model is extra and depends on the connection. A rerun
  of a finished install skips every stage and takes about a second.
- Disk after the install: about 1 GB without the model (the source and its
  build tree, about 470 MB, and the installed interpreter, about 320 MB), and
  about 8 GB with it. Before it starts, the installer checks for 12 GB free
  (3 GB with `--no-model`).
- Memory: 16 GB to run the model.

## If it fails

Every failure ends with exactly one line:

```text
OPHIS-INSTALL FAILED stage=<name> reason=<short> fix="<command>"
```

and the exit status names the stage. Run the `fix` command, then run the same
install command again; it resumes. `interrupted`, at any stage, means the run
was stopped by a signal (Ctrl-C, a closed terminal, a tool's timeout); its
`fix` is the same command, which resumes. `stamp-failed`, at any of build, install,
model or verify, means the stage finished but its progress marker could not be
written under `~/.ophis/.stamps`: make that directory writable
(`chmod u+w ~/.ophis/.stamps`) or free disk space, and rerun. The full output is in
`~/.ophis/install.log` once preflight has passed.

A preflight failure leaves nothing installed, so the uninstaller refuses the
directory (`reason=no-marker`). If the clone (yours, or the bootstrap's) left
`~/.ophis/src` behind and you will not install on this machine, remove it
with `rm -rf ~/.ophis/src`.

| Stage | Exit | Meaning | Reasons | What to do |
|---|---|---|---|---|
| `preflight` | 10 | The machine or the options are not right. Nothing was built. | `not-apple-silicon`, `missing-tools`, `low-disk`, `unsafe-prefix`, `not-an-ophis-directory`, `model-file-missing`, `unsafe-shell-file`, `unsafe-model-path`, `bad-arguments`, `unwritable-prefix`, `interrupted`, `preflight-failed` (more than one problem: each was printed above with its fix); from the bootstrap also `clone-failed`, `incomplete-checkout` | Run the `fix` command. `not-apple-silicon` has no fix: Ophis runs only on Apple silicon Macs. `not-an-ophis-directory` means the directory holds something that is not an Ophis install (or a `src` that is not its checkout): choose another `--prefix`. |
| `build` | 20 | Compiling the interpreter or the engine failed. | `build-failed`, `stamp-failed`, `interrupted` | Read the end of `~/.ophis/install.log`, fix the cause (often a missing tool or no network), and rerun. |
| `install` | 30 | `make install` into `~/.ophis/python` failed, or `~/.ophis/bin`, the uninstaller or the install record could not be written. | `make-install-failed`, `bin-setup-failed`, `uninstaller-copy-failed`, `marker-write-failed`, `stamp-failed`, `interrupted` | Rerun the same command. |
| `model` | 40 | The model download or check failed, or the file given to `--model` was not accepted. | `model-download-failed`, `model-file-rejected`, `stamp-failed`, `interrupted` | `model-download-failed`: rerun, the download resumes. `model-file-rejected`: the lines above say why (not the expected model, or it could not be linked); its `fix` shows the reason again; give the right file, or rerun with `--no-model`. Either way, `--no-model` installs without it, and `~/.ophis/bin/ophis -m ophis.setup` fetches it later. |
| `verify` | 50 | The installed interpreter does not pass its own checks. | `doctor-failed`, `uv-check-failed`, `uv-venv-failed`, `stamp-failed`, `interrupted` | Run the `fix` command (`~/.ophis/bin/ophis -m ophis.doctor`) and read the `fail` line. The uv reasons appear only when `uv` is installed. |
| `report` | 60 | The install itself succeeded, but the PATH line could not be written to the shell file (only with `--add-to-path`). | `shell-file-unwritable`, `interrupted` | Make the shell file writable, or add the line yourself: `export PATH="$HOME/.ophis/bin:$PATH"`. |

## Configure

Ophis is configured with environment variables. Each has a `-X ophis_<name>`
spelling for one run, which wins over the variable. All are off or unset by
default.

- `OPHIS_MODEL=PATH` (`-X ophis_model=PATH`): use this GGUF file in place of the
  default model.
- `OPHIS_MODELS_DIR=DIR` (`-X ophis_models_dir=DIR`): keep and look for model
  files in `DIR` instead of `~/.ophis/python/share/ophis/models`.
- `OPHIS_SMART_ERRORS=1` (`-X ophis_smart_errors`): when an exception is not
  caught, it is printed as usual, then explained by the model, and the process
  exits.
- `OPHIS_LIVE_HEAL=1` (`-X ophis_live_heal`): when an operation fails (a missing
  name, attribute or key, a bad `+`, a bad call) and nothing in the program
  would catch it, the model may supply a value and the program continues with
  it. It changes the control flow of a failing program.
- `OPHIS_PERSIST=1` (`-X ophis_persist`): a verified fix may be written back to
  the source file. Live healing only proposes it, as a diff in
  `.ophis/heals.jsonl`. Files of the standard library and of installed packages
  are never rewritten.
- `OPHIS_SEALED=1` (`-X ophis_sealed`): no `posit` asks the model; each raises
  an error instead, unless a recorded answer is replayed. It is honoured even
  under `-E` and `-I`.
- `OPHIS_WORKBENCH=1` (`-X ophis_workbench`): at a `breakpoint()` or a failure,
  the process parks and connects out over a Unix socket to an outside tool,
  which can then inspect and run code in it. Nothing listens inside the
  process. `OPHIS_DISABLE_WORKBENCH=1` rules it out entirely.

`OPHIS_SMART_ERRORS`, `OPHIS_LIVE_HEAL` and `OPHIS_WORKBENCH` act in every
process that inherits them, so set them for one command, not in a shell
profile:

```sh
OPHIS_SMART_ERRORS=1 ~/.ophis/bin/ophis app.py
~/.ophis/bin/ophis -X ophis_live_heal app.py
```

`~/.ophis/bin/ophis --help-env` and `--help-xoptions` list every variable and
option.

## uv

Ophis works with uv as an interpreter given by path. These are tested:

```sh
uv venv --python ~/.ophis/bin/ophis
uv run --python ~/.ophis/bin/ophis app.py
export UV_PYTHON=~/.ophis/bin/ophis
```

The model is shared: every virtual environment made from `~/.ophis` uses the
model installed there, so it is downloaded once, not per environment.
`uv python list` will not show Ophis; pass the path as above. Without uv,
install packages with `~/.ophis/bin/ophis -m pip install NAME`, or in a
virtual environment made with `~/.ophis/bin/ophis -m venv .venv`.

## First program

Save this as `first.py`:

```python
names = ["Ada Lovelace", "Grace Hopper", "Alan Turing"]

# The annotation is the contract: the answer must be a list of strings.
surnames: list[str] = posit "the family name of each person" given names

print(surnames)
```

Run it:

```sh
~/.ophis/bin/ophis first.py
```

`posit` asks the model for code that computes the value, checks the code, runs
it, and checks the result against the annotation. What the program prints is
the model's answer, and it can be wrong. On one run it printed
`['Lovelace', 'Hopper', 'Turing']`. An answer that is not a `list[str]` is
rejected and the `posit` raises an exception; there is no fallback value. The
first run loads the model, which takes tens of seconds. Without the model, the
program stops with `ophis.models.ModelNotInstalled`, whose message names the
setup command; run it as `~/.ophis/bin/ophis -m ophis.setup`.

## Uninstall

See what would be removed, then remove it:

```sh
~/.ophis/bin/ophis-uninstall --dry-run
~/.ophis/bin/ophis-uninstall --yes
```

Success ends with `OPHIS-UNINSTALL OK prefix=<dir>`; `--dry-run` ends with
`OPHIS-UNINSTALL DRY-RUN prefix=<dir>` and changes nothing. It removes
`~/.ophis` (with the source checkout in `~/.ophis/src`) and the PATH line the
installer added for it to `~/.zshrc` (`--shell-file FILE` for another file),
and nothing else: a tagged line for another install stays. Without `--yes` it
asks, and with no terminal to ask on it refuses (`reason=needs-yes`). Virtual
environments made from Ophis stop working.

- `--keep-model`: move the model out first, to `~/.ophis-models-kept`.
- `--purge`: also remove models kept outside `~/.ophis`, in `OPHIS_MODELS_DIR`
  or `~/Library/Application Support/ophis/models`. A model there is removed
  only when Ophis's own `.verified` record sits beside it; any other file is
  named and left alone.
- A model given with `--model FILE` loses its link; the file itself stays.

A refusal prints `OPHIS-UNINSTALL REFUSED reason=<short>`, exits 2, and changes
nothing. `reason=no-marker` means the directory is not an Ophis install. If a
step fails once removal has begun (a file that cannot be moved or deleted, a
shell file that cannot be rewritten), it ends with
`OPHIS-UNINSTALL FAILED reason=<short>` and exits 1: `keep-model-failed`,
`shell-file-failed`, `remove-failed` or `purge-failed`. Fix the permissions
the lines above point at and run the same command again.

## Do not

- Do not use `sudo` for any step. Nothing here needs it.
- Do not replace the system Python, link `ophis` to `python3`, or put
  `~/.ophis/python/bin` on `PATH` (it holds a `python3` that would shadow
  yours). Put only `~/.ophis/bin` on `PATH`.
- Do not attach Ophis to a real application, or run code you do not trust
  with it. The check on the code the model writes is not a sandbox.
- Do not delete `~/.ophis` by hand; run `~/.ophis/bin/ophis-uninstall --yes`,
  which also removes the PATH line.
- Do not set `OPHIS_LIVE_HEAL`, `OPHIS_SMART_ERRORS` or `OPHIS_WORKBENCH` in a
  shell profile.

## Reference

- Using the distribution: https://github.com/BorealisAI/ophis/blob/ophis-0.7.0/Doc/using/ophis.rst
- The `ophis` package: https://github.com/BorealisAI/ophis/blob/ophis-0.7.0/Doc/library/ophis.rst
- The tooling and its switches: https://github.com/BorealisAI/ophis/blob/ophis-0.7.0/Tools/ophis/README.md
