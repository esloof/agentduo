# Maintaining AgentDuo

Work with Python 3.11+ and the project environment. Run `PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v` and `scripts/agentduo demo --mock`. After contract changes, export the schemas and the example configuration with `PYTHONPATH=src .venv/bin/python -m agentduo.schemas`.

Only the coordinator manages SQLite, Git, handover and follow-up steps. Workers never change authoritative Git metadata or system configuration. Only the builder changes the attempt assigned to it. The reviewer and validator work on the same commit. Keep model content separate from execution evidence. Give the validator no network or credentials. Do not delete pending work. If hardening is missing, do not switch off security.

Use only mocks unless there is explicit permission for a paid live test. Do not start a second build session in the same directory. Do not change accounts or services without permission. Claude receives its instruction through stdin in adapters.py. This document is not included in exports as authorization or as a local CLI configuration file.

## Handover, 30 December 2026

Claude Code finished the build that Codex started and installed AgentDuo on this Pi: four `agentduo-*` systemd units with autostart and the container `agentduo-redis-1`. The first live test ended in ready_for_human. Read docs/verification.md for what has and hasn't been tested. The installation in /opt/agentduo does not follow changes in this directory automatically.

Changed after the original build:

- RLIMIT_NPROC is set inside the new user namespace. Before that, all of the user's processes counted and the demo and tests failed outside the Codex sandbox. So run the tests outside that sandbox too.
- `protected_tests` are restored from the base commit. New tests from the builder do not count as independent evidence.
- `codex-code-mode-host` belongs next to the codex binary. Without this file Codex 0.180.0 cannot run any commands.
- The Codex parser accepts items of type error only with severity warning.

Open items: a repository cannot be unregistered yet, and a live test with a correction round has not been done.
