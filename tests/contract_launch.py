"""The voice service as the contract kit starts it:

    bigscreen-contract check assist --launch "python -m tests.contract_launch"

The kit gives the program a private bus and fresh HOME and XDG folders. This starts the fake Home
Assistant on 127.0.0.1, saves credentials for it, puts the stub audio tools and overlay first in
PATH, and runs plasma-assist-voice until the kit's SIGTERM, which it passes on. So `activate`
can start a turn and the kit can watch State change, and nothing records, plays or shows."""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from plasma_assist.adapters.files import CredentialsFile, config_dir

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "eyJhbGciOiJIUzI1NiJ9." + "c" * 100


def main() -> int:
    state = Path(os.environ["XDG_STATE_HOME"]) / "contract"
    state.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "PATH": f"{ROOT / 'tests' / 'fixtures' / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
        "PYTHONPATH": f"{ROOT / 'src'}{os.pathsep}{ROOT}",
        "STUB_LOG": str(state / "stubs.jsonl"),
        "STUB_PW_STATE": str(state / "pipewire.json"),
    }
    (state / "pipewire.json").write_text(
        json.dumps({"volumes": {}, "nodes": [], "sources": ["@DEFAULT_AUDIO_SOURCE@"]})
    )
    scenario = state / "scenario.json"
    scenario.write_text(json.dumps({"token": TOKEN}))
    fake = subprocess.Popen(
        [sys.executable, "-m", "tests.fake_ha", str(scenario)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        port = int(fake.stdout.readline().split()[1])
        CredentialsFile(config_dir() / "credentials.json").save(f"http://127.0.0.1:{port}", TOKEN)
        service = subprocess.Popen([sys.executable, "-m", "plasma_assist.cli", "voice"], cwd=state, env=env)
        signal.signal(signal.SIGTERM, lambda *_: service.send_signal(signal.SIGTERM))
        return service.wait()
    finally:
        fake.terminate()
        fake.wait()


if __name__ == "__main__":
    sys.exit(main())
