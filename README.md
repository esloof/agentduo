# AgentDuo on a Raspberry Pi 5

AgentDuo lets one AI coding assistant build (Codex) and another review (Claude Code). A small program without any AI runs the tests in a sandbox in between, and a human decides what happens with the result. Nothing is pushed, merged or deployed automatically. This is a personal experiment on a Raspberry Pi 5, not a finished product: read [what has and hasn't been tested](docs/verification.md) first.

AgentDuo makes one proposal per task, based on a local Git commit. Codex builds, the validator runs the preconfigured test profile and Claude reviews. The models run at their providers.

**Status on 30 December 2026** — The local mock demo with real Git, SQLite and isolated Python unit tests works on this Pi. The Redis configuration and the installation script were tested in temporary containers. The installation has been running on this Pi since 30 December 2026, including the admin socket. One small live test with Codex as builder and Claude as reviewer succeeded. Before you use it, read [the checks](docs/verification.md), [the architecture](docs/architecture.md) and [the permission model](docs/security.md).

## Try it right away

The existing project environment has Pydantic and PyYAML from the local uv cache. From a normal terminal on this Pi, this works without installing anything and without logging in.

```bash
cd ~/agentduo
scripts/agentduo doctor
scripts/agentduo demo --mock
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

Doctor returns exit code 1 if, for example, the Docker daemon cannot be reached. The demo can still run on its own. On a fresh checkout, first create a Python 3.11+ venv with `python3 -m venv .venv` and install the dependencies with `.venv/bin/pip install -e .`. The script `scripts/agentduo` always uses the source code in this checkout.

The demo creates a private directory in /tmp and shows its path. The fake builder first subtracts the numbers. The real test fails, and then the sum is correct. The reviewer still finds a missing docstring. The second correction gives a passing test result and approval on the same commit. Check `original/`, `control/*/candidate.patch` and `control/*/report.json`. Afterwards, delete only that specific demo directory. A sandbox may clean up /tmp when it ends. The demo uses one foreground process and a local file bus. The live version uses four processes and Redis Streams.

## Installation on Debian 13 ARM64

The administrative steps below are for the operator, after approval. Use a cooled Pi with 8 GB, local NVMe or SSD, a recent Git, systemd, Python with venv and pip, util-linux, openssl, bubblewrap, Docker Engine with Compose and the two official Linux ARM64 binaries. Check origin and versions before you install files as root. Do not use personal configuration as service configuration. Install Docker according to the [Debian guide](https://docs.docker.com/engine/install/debian/). The CLIs must be standalone ELF files. Install them from the [Codex releases](https://github.com/openai/codex/releases) and [Claude setup](https://code.claude.com/docs/en/setup). The adapter checks the versions listed in [verification.md](docs/verification.md).

```bash
cd ~/agentduo
sudo apt install python3-venv python3-pip git bubblewrap util-linux openssl sqlite3
scripts/install.sh
cat scripts/install.sh systemd/*.service config/config.example.yaml
docker compose config
file -L "$(command -v codex)" "$(command -v claude)"
wheels=$(mktemp -d)
.venv/bin/pip wheel --wheel-dir "$wheels" .
ls -l "$wheels"
sudo scripts/install.sh --apply "$(command -v codex)" "$(command -v claude)" "$wheels"
sudo usermod -aG agentduo-admin "$USER"
```

The script refuses existing installation paths and accounts. It creates service accounts, three handover groups, an admin group, Redis keys that are only generated locally, a venv, a tmpfiles rule and four units. It starts nothing. If it is interrupted, check which new paths already exist. Log in again for the group membership to take effect. Run the installation from a trusted checkout and wheel directory that you have checked yourself.

Adjust the approved profile with `sudoedit /etc/agentduo/config.yaml`. The only profile is called `python`. By default it runs /usr/bin/python3 -P -m unittest discover. Existing test files that match `protected_tests` are restored from the base commit after every build step. If a task has to change existing tests, make that change yourself in the base commit beforehand. For pytest, the operator explicitly installs `sudo apt install python3-pytest` beforehand and changes argv to `["/usr/bin/python3", "-m", "pytest", "-q"]`. Add only reviewed dependencies to the runtime image under /usr. There is no pip or network step during tests. Paths and port in the YAML must match the units, tmpfiles, Compose and the installation script.

## Logging in outside the build session

Log in to each provider as the corresponding Unix role. The account login may require a browser on a second device. Run this from /tmp so that no user project is loaded. Do not pass a key through arguments or chat.

```bash
cd /tmp
B=/var/lib/agentduo/auth/builder/codex
R=/var/lib/agentduo/auth/reviewer/claude
sudo -u agentduo-builder env -i PATH=/usr/bin:/bin HOME="$B" CODEX_HOME="$B/.codex" /opt/agentduo/bin/codex login --device-auth
sudo -u agentduo-builder env -i PATH=/usr/bin:/bin HOME="$B" CODEX_HOME="$B/.codex" /opt/agentduo/bin/codex login status
sudo -u agentduo-reviewer env -i PATH=/usr/bin:/bin HOME="$R" /opt/agentduo/bin/claude auth login --claudeai
sudo -u agentduo-reviewer env -i PATH=/usr/bin:/bin HOME="$R" /opt/agentduo/bin/claude auth status --json
```

If device login is disabled, use `codex login` in the same environment. For API billing you can feed a locally protected key file through stdin to `codex login --with-api-key` in the same environment. For Claude there is `claude auth login --console`, or a file `$R/api.key` containing only the key, owned by agentduo-reviewer, mode 0600. The wrapper then sets ANTHROPIC_API_KEY for Claude only. Delete that file when you go back to account login. Do not use production secrets. Account limits differ from API billing. Only an authorized live test can confirm that the subscription and administrator policy in question allow this.

## Services and checks

```bash
cd /opt/agentduo
export PATH=/opt/agentduo/venv/bin:$PATH
sudo docker compose up -d
sudo docker compose ps
sudo systemd-analyze verify /etc/systemd/system/agentduo-*.service
sudo systemctl start agentduo-{control,builder,reviewer,validator}
systemctl status agentduo-{control,builder,reviewer,validator}
agentduo list
cd ~/agentduo
sudo env AGENTDUO_HOST_TEST=1 /opt/agentduo/venv/bin/python -m unittest discover -s tests -p test_host.py -v
```

The host test runs Python as root. Use only test files you have checked. See the [test details](docs/verification.md) for the separate Redis test. Also check `sudo docker compose -f /opt/agentduo/compose.yaml port redis 6379` and `sudo journalctl -u 'agentduo-*' -n 50`. Enable autostart only after these checks, with `sudo systemctl enable agentduo-{control,builder,reviewer,validator}`. The foreground commands are `agentduo run coordinator` and `agentduo run builder`, `reviewer` or `validator` inside the corresponding hardened service environment. For development outside that environment, use the mock demo.

## Registering and using it

Use only a trusted Git repository without local secrets. Register a clean, explicit local path outside /home. ProtectHome hides personal projects. For a project in your home directory you can make a one-time copy that only control can access. The following command uses only the committed HEAD. First check that /srv/agentduo-input does not exist yet.

```bash
source_repo=/absolute/path/to/repo
sudo install -d -m700 -o agentduo-control -g agentduo-control /srv/agentduo-input
git -C "$source_repo" bundle create - HEAD | sudo -u agentduo-control tee /srv/agentduo-input/base.bundle >/dev/null
sudo -u agentduo-control git clone --no-checkout /srv/agentduo-input/base.bundle /srv/agentduo-input/project
agentduo repo register /srv/agentduo-input/project
```

The base stays fixed. It is not synchronized with later commits. No symlinks, submodules, LFS, .gitattributes, .env, .gitmodules, AGENTS.md, CLAUDE.md or local CLI configuration in the export. See the list in gitops.py. The limits are 4096 entries, depth 32, 4 MiB per file, 32 MiB of source, a SHA-1 Git repository and a 256 KiB review patch.

Submit a task **only after explicit permission for a live test**. First check that the example fits the registered repository. Adjust the title, instruction and criteria locally. Submitting can cost money immediately.

```bash
agentduo submit --file examples/task.yaml
agentduo list
id=YOUR_TASK_UUID
agentduo status "$id"
agentduo logs "$id" --follow
agentduo artifacts "$id"
agentduo artifacts "$id" --get ATTEMPT_UUID/candidate.patch > proposal.patch
git -C "$source_repo" apply --check "$PWD/proposal.patch"
```

Look at the patch, validator reports and summary before you apply anything by hand. `logs` follows status and history. `agentduo cancel "$id"` can be repeated safely. `agentduo retry "$id"` creates a new task that refers to the previous one. If the costs are uncertain, `--accept-uncertain` is also required. See [operations and recovery](docs/operations.md) for stuck attempts, swapping roles, backup, restore and removal.

The current test results are in [verification.md](docs/verification.md).
