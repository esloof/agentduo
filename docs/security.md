# Permissions and boundaries

Use one trusted development project. Unix permissions and systemd are no security guarantee against hostile users on the same machine. The CLI can reach its own authentication state. Give these accounts no production keys, personal HOME, docker group or access to the Docker socket. The models need network access and can send source data to their provider. Check the entire history before registration. A prompt, repository text or review grants no extra authority.

Under /var/lib/agentduo we use C for agentduo-control, R for the role account in question and S for agentduo-share-ROLE. C gets S through systemd. R is itself a member of S. No worker is in agentduo-admin.

| Path | Owner and group | Mode | Access |
|---|---|---|---|
| /etc/agentduo/config.yaml | root root | 0644 | public policy, only root writes |
| /etc/agentduo/ROLE.key | root R, for coordinator root C | 0640 | Redis secret per service |
| /etc/agentduo/users.acl | root root | 0644 | only hashes of random 256-bit keys |
| /opt/agentduo | root root | 0755 | binaries, venv and Compose, only root writes |
| control/ | C C | 0700 | SQLite, Git, patches, reports, snapshots |
| builder/, reviewer/, validator/ | R R | 0700 | journal, work state and diagnostics |
| auth/ROLE/PROVIDER/ | R R | 0700 | only the identity in question, writes for refresh |
| exchange/ROLE/ | C S | 2750 | C publishes context and proof of start, 0640 |
| exchange/builder/UUID/ | C S | 2770 | attempt, files 0660 or 0770, new builder files through setgid |
| exchange/reviewer/UUID/ and exchange/validator/UUID/ | C S | 2750 | file 0640 or 0750, read-only |
| exchange/ROLE/out/ | R S | 2750 | R writes results 0640, C reads |
| /run/agentduo/ and admin | C agentduo-admin | 0750 and 0660 | operator through group and SO_PEERCRED, or root |

A worker has access only to the exchange area that belongs to its role. Inside the CLI, bubblewrap shows only the current export on /work, the provider's own HOME, the schema, the /usr runtime, system files for name resolution and CAs, its own proc/dev/tmp and one executable. Only the builder can write to /work. The reviewer also has a read-only mount, plus Codex read-only or Claude dontAsk. Agent providers never exchange Unix identities. Codex ignores user config and rules, loads no earlier sessions and uses no subagents. Claude uses safe-mode, restricted, strict-mcp-config and disabled slash commands. Check any organization policy and managed plugins separately. The CLI itself can have built-in features specific to its provider.

Through unshare -Urn, tests get their own user and network namespace with only an inactive loopback. Bubblewrap creates PID, IPC, UTS and mount namespaces, drops capabilities and mounts /usr read-only plus /lib as a symlink, /proc, /dev, its own /tmp and a writable /work on the test copy. The host root, /etc, /home, /run and auth are not mounted. Keep /usr, including /usr/local, free of private data. The environment contains only PATH, LANG and HOME. No Redis or API keys. The supervisor shares no open sockets with the test child. Validation stops on an isolation error. A normal non-zero test exit goes to correction. Diagnosing infrastructure problems from stderr is heuristic.

The builder cannot permanently change existing protected tests. Control restores them from the base commit before the candidate commit is made, and lists restored and new test files in `status` and in the review context. If the base commit has tests of its own and the builder adds test files, the validator first runs without those new files and then with everything. Every command gets a fresh test copy. For unittest and pytest, exit code 0 counts only with a visible final result. One limit remains: the code under test runs in the same process as the tests and can deliberately forge output. If the base commit has no tests, there is no independent test evidence (`independent: false`). So always read the patch.

By default, prlimit gives each test process 768 MiB of virtual memory, 40 processes within its own user namespace, 128 descriptors, 16 MiB per file and CPU seconds equal to the test timeout. In addition, systemd limits the whole validator group to 1152 MiB, 64 tasks and 150% CPU. Control has 640 MiB, both model roles 1536 MiB each. Redis uses at most a 96 MiB dataset with noeviction and a 384 MiB container limit, among other things for AOF rewrites. Together that is 5248 MiB of configured maximums, not a reservation. Take other services, page cache and temperature into account. Check `free -h`, `df -h` and `systemd-cgtop`. With less than 512 MiB free, control refuses new work. For hard write limits, use a separate volume with quotas.

Protect reports like source code. The validator limits stdout and stderr to 16 KiB each and redacts a few recognizable patterns. Model output and stderr are private diagnostics of up to 512 KiB each per attempt. JSONL lines are at most 128 KiB, messages 8 KiB, report and context 1 MiB each. Automatic redaction is incomplete. Read raw output only in a safe viewer. Use journald with its existing rotation and the rate limits in the units, and the local Docker log driver with three files of 5 MiB. Do not make global journald changes for AgentDuo. Use encrypted backup storage.
