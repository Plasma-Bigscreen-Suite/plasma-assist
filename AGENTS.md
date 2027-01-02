# Plasma Assist: notes for agents

A system-wide voice assistant for KDE Plasma Bigscreen. `plasma-assist-voice` (Python, package
`plasma_assist`) owns `org.bigscreen.Assist` on the session bus and streams one microphone turn at
a time to Home Assistant's `assist_pipeline/run`; `plasma-assist-overlay` (C++/QML, `overlay/`)
shows it on a layer-shell surface that never takes focus. Contracts: `docs/contracts.md` in
`Plasma-Bigscreen-Suite/plasma-bigscreen-suite`, sections 1, 4, 5, 8 and 9.

## Rules

- Use conventional commit messages (`feat:`, `fix:`, `docs:` ...); they drive releases.
- Never mention Claude, Claude Code or Anthropic in commits, pull requests, code or docs. Do not add
  `Co-Authored-By` lines or "Generated with" lines.
- Third-party actions are pinned to a full commit SHA and run on node24.
- Reporting stays read-only: report jobs read and comment, they never change the repository.
- Python `>=3.12`: the television runs 3.12.3, Fedora 45 has 3.15 (CI: `ci` and `py315`). No syntax or
  standard library newer than 3.12, and none that 3.15 no longer has; one code path for all.
- Runtime dependencies are `aiohttp` and `dbus-fast`; extras `wakeword`
  (`pymicro-wakeword`) and `partials` (`sherpa-onnx`). Add nothing else. A television gets the versions
  and hashes of `src/plasma_assist/requirements/*.txt`, wheels only. After a change to `pyproject.toml`
  or a `.in` file run `python packaging/ci/locks.py` (`--upgrade`: the newest versions that are a week
  old); CI fails when a lock is not what its `.in` file asks for. Keep ranges in both, so that an
  update of one does not wait for the other. Dependabot updates the locks every week.
- dbus-fast finds an exported method by its name alone: no two `@method` with one name in one interface.
- Passing a file descriptor over D-Bus needs `MessageBus(negotiate_unix_fd=True)` on both connections.
- What the suite must know of a requirement is in `packaging/requirements.json`; it is judged alone.
- `core/` does no I/O. `service.py` imports no adapter. QML holds no decisions: bindings to model
  properties and animations only.
- No sudo anywhere, no network listener, no command executed on behalf of a request. Tokens are
  never logged, never in argv, never in `get_state`. TLS verification is never disabled.
- 100% combined line coverage over `src/plasma_assist` and `overlay/src`, gated in CI. No
  exclusion markers except `if __name__ == "__main__":`.
- Every merged change reaches televisions unattended through the nightly update: settings and
  credentials files an earlier release wrote must keep their meaning. Never rename a setting.
- Never start a compiled program before `packaging/fits.awk` read it: not in the installer, the updater
  or the service. The file is the suite's, the same in every component (`packaging/ci/fits.txt`); change
  it there first. `packaging/activate.sh` reads those of every release that is kept, as an earlier one
  starts them unread. An update never replaces a working program with none; one that runs works.
- An overlay that is built on a television looks like the release's: without the shader tools none is.
- systemd or the suite runs the services (`packaging/services.sh`): a change to a unit goes into
  `packaging/services.json.in` too. What an existing installation uses stays.
- CI and releases never depend on KDE neon's servers (`forbid-hosts` in `ci.yml`); only the
  scheduled `neon-live.yml` does. Release programs are built on Ubuntu 24.04 and need nothing newer
  than the television has (`elf-floor` in `ci.yml`).
- The television is live. Tests run on a private session bus (`tests/conftest.py` starts one),
  with `QT_QPA_PLATFORM=offscreen` and the stub audio tools of `tests/fixtures/bin` first in
  `PATH`. Never record from its microphone, never play audio on it, never run the installer there.

## Commands

```
pip install -r src/plasma_assist/requirements/tv.txt -r src/plasma_assist/requirements/wakeword.txt
pip install -e ".[test,wakeword]"
python -m pytest                                  # everything
python -m pytest --cov --cov-report=term-missing  # must report 100%
ruff check . && ruff format --check .
```
