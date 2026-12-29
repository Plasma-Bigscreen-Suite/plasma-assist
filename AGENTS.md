# Plasma Assist: notes for agents

A system-wide voice assistant for KDE Plasma Bigscreen. `plasma-assist-voice` (Python, package
`plasma_assist`) owns `org.bigscreen.Assist` on the session bus and streams one turn at a time to Home
Assistant's `assist_pipeline/run`, from the television's microphone or from a stream Couchloom Cast
hands over on the session bus (`org.bigscreen.Assist.Input`, `remote_input.py`: a phone's microphone,
or typed text); `plasma-assist-overlay` (C++/QML, `overlay/`)
shows it on a layer-shell surface that never takes focus. Contracts: `docs/contracts.md` in
`Plasma-Bigscreen-Suite/plasma-bigscreen-suite`, sections 1, 4, 5, 8, 9 and 14.

## Rules

- Use conventional commit messages (`feat:`, `fix:`, `docs:` ...); they drive releases.
- Never mention Claude, Claude Code or Anthropic in commits, pull requests, code or docs. Do not add
  `Co-Authored-By` lines or "Generated with" lines.
- Third-party actions are pinned to a full commit SHA and run on node24.
- Reporting stays read-only: report jobs read and comment, they never change the repository.
- Python `>=3.12`: the television runs 3.12.3. No syntax or standard library newer than 3.12.
- Runtime dependencies are `aiohttp` and `dbus-next==0.2.3`; extras `wakeword`
  (`pymicro-wakeword`) and `partials` (`sherpa-onnx`). Add nothing else.
- `core/` does no I/O. `service.py` imports no adapter. QML holds no decisions: bindings to model
  properties and animations only.
- `tests/fixtures/input` is shared with couchloom-cast, which holds a stamped copy: change it only with
  the contract.
- No sudo anywhere, no network listener, no command executed on behalf of a request. Tokens are
  never logged, never in argv, never in `get_state`. TLS verification is never disabled.
- 100% combined line coverage over `src/plasma_assist` and `overlay/src`, gated in CI. No
  exclusion markers except `if __name__ == "__main__":`.
- Every merged change reaches televisions unattended through the nightly update: settings and
  credentials files an earlier release wrote must keep their meaning. Never rename a setting.
- The television is live. Tests run on a private session bus (`tests/conftest.py` starts one),
  with `QT_QPA_PLATFORM=offscreen` and the stub audio tools of `tests/fixtures/bin` first in
  `PATH`. Never record from its microphone, never play audio on it, never run the installer there.

## Commands

```
pip install -e ".[test,wakeword]"
python -m pytest                                  # everything
python -m pytest --cov --cov-report=term-missing  # must report 100%
ruff check . && ruff format --check .
```
