# Verification on 30 December 2026

Raspberry Pi 5 Model B Rev 1.0, aarch64, Debian 13.8, kernel 6.18.65+rpt-rpi-2712, 7.9 GiB RAM, 817 GiB free on NVMe at the start. Python 3.13.5, Pydantic 2.14.4 with pydantic-core 2.50.5, PyYAML 6.0.5 from the local uv cache. Git 2.47.3, systemd 257, bubblewrap 0.12.0, Docker client 29.10.2 and Compose v5.8.1. Model speeds were not measured.

## Sources and options

- [Claude platform](https://code.claude.com/docs/en/setup), [headless](https://code.claude.com/docs/en/headless) and [CLI](https://code.claude.com/docs/en/cli-reference). Claude Code 2.1.358. Checked --help, auth login --help and auth status --help locally. The local --bare skips OAuth. Chosen: --print --safe-mode --restricted --strict-mcp-config --disable-slash-commands --output-format json --json-schema with session-id, max-budget-usd and role-bound tools. --max-turns is in the official reference but not in the local help overview. The combination with --version was accepted. The actual turn behavior still has to be confirmed live.
- [Codex ARM64](https://github.com/openai/codex), [non-interactive](https://developers.openai.com/codex/noninteractive), redirected to [ChatGPT Learn](https://learn.chatgpt.com/docs/non-interactive-mode). Codex CLI 0.180.0. Checked exec --help, exec resume --help and login --help locally. exec --json --output-schema --skip-git-repo-check --sandbox workspace-write or read-only. Also --ignore-user-config, --ignore-rules, --no-subagents, --no-read-memories and --ephemeral. --output-last-message and exec resume SESSION_ID are available and not needed for these fresh exports.
- [Redis Streams](https://redis.io/docs/latest/develop/data-types/streams/) and [AOF](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/). Use Redis 7.4 for ACL selectors and XAUTOCLAIM. redis-py 5 or 6 is intended. The network block prevented installing redis-py and validating its version.

Both locally installed binaries are ELF ARM aarch64 and also report their version inside the CLI mounts. The JSONL and Claude results are representative test fixtures, not recorded paid sessions. No personal login was viewed or copied.

## Reproducing

```bash
cd ~/agentduo
scripts/agentduo doctor
scripts/agentduo demo --mock
PYTHONPATH=src .venv/bin/python -W error::ResourceWarning -m unittest discover -s tests -v
bash -n scripts/install.sh
docker compose config --format json
systemd-analyze verify systemd/*.service
```

The local suite checks the state matrix, schemas, stub executables, overlapping pipes, Git, snapshots, duplicate delivery, bus loss through the file bus, crash recovery, old leases and markers, cancellation, role swapping, wrong commits, retention and the maximum number of corrections. Real Linux tests check stopping process groups, the read-only reviewer mount and the validator with invisible host files, its own network namespace, tmp and test copy. This does not prove that the complete installed stack works.

The build sandbox refuses the Docker socket, Unix socket bind and SO_PASSCRED with systemd-analyze. The rendered Compose binding is 127.0.0.1:6387. The separate command bwrap --unshare-all failed on NETLINK_ROUTE. The tested combination of unshare -Urn and bubblewrap uses a fully isolated network namespace without bringing up loopback.

For the real Redis integration test on Debian you can unpack the server and tools without a permanent system service. Do this as a normal user with a working package network and the Python dependencies from pyproject.toml.

```bash
cd ~/agentduo
.venv/bin/pip install 'redis>=5,<7'
redis_test=$(mktemp -d)
(cd "$redis_test" && apt download redis-server redis-tools && for f in *.deb; do dpkg-deb -x "$f" local; done)
PATH="$redis_test/local/usr/bin:$PATH" PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p test_host.py -v
```

If libraries are missing, check `ldd "$redis_test/local/usr/bin/redis-server"`. The test uses its own random loopback port and temporary password and restarts only that test server. The other two host tests require the installation from the README. After that, also check the four systemd units, Redis ACLs, the separate logins and the final sandboxes. Let the first explicitly approved live test be a small project with limited costs.

## Measured results

Run on this Pi from a normal session, outside the Codex build sandbox.

| Check | Result |
|---|---|
| test_core and test_execution | 39 passed |
| Redis 7.4 container with the supplied redis.conf and ACL rules, including a forced stop during a correction round | passed |
| Mock demo | ready_for_human after two correction rounds |
| Doctor | exit code 0 |
| Codex sandbox inside the AgentDuo bubblewrap, without a model call | workspace-write writes, read-only does not |
| install.sh in a clean Debian 13 container, with systemctl as a stub | passed, a second installation refuses |
| test_unix_accounts in that container | passed |
| systemd-analyze verify in that container | units valid |

Skipped: test_streams_and_loss (needs a local redis-server, the container test covers the same path). test_admin only runs after installation. Since the installation on the Pi on 30 December 2026, Redis and the four units are running, and test_admin and test_unix_accounts pass. Both account logins and the test isolation were checked under the hardening of the units.

**Live test.** One small task (`add(a, b)`) with real models. The first attempt stopped in needs_human: install.sh did not copy `codex-code-mode-host` and the adapter did not know warning items in JSONL. After the fix, the second attempt went from building through validating and reviewing to ready_for_human in 22 seconds, without correction rounds. Claude reported 0.075852 USD, Codex reports no amount.

**Not yet tested live:** a correction round with real models, swapped roles, larger projects, cancelling during a model call, a real reboot, backup and restore. Autostart is on. Simulated: units start 15 seconds before Redis and recover by themselves after two restarts per unit.

Run the container test with:

```bash
AGENTDUO_DOCKER_TEST=1 PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p test_host.py -v
```

The original build reported 30 passed tests, but the demo and five tests failed outside the Codex sandbox. RLIMIT_NPROC counted all of the user's processes there. The limit is now set inside the new user namespace.
