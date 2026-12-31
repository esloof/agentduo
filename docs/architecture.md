# Execution and recovery

Only the coordinator opens control/tasks.db, with WAL, synchronous FULL, foreign keys and a busy_timeout of 5000 ms. The Unix socket delivers admin commands. Tasks are kept in queue order. One process lock per role limits the number of simultaneous calls to one. The coordinator first checks existing tasks and schedules at most one active task. The configured profile, roles and limits are fixed at the start.

| From | Possible next states |
|---|---|
| queued | preparing, cancelled |
| preparing | building, failed, cancelled, needs_human |
| building or correcting | validating, failed, cancelled, needs_human |
| validating | reviewing, correcting, failed, cancelled, needs_human |
| reviewing | ready_for_human, correcting, failed, cancelled, needs_human |
| ready_for_human, cancelled, failed, needs_human | none |

Preparing and the first job are in one transaction. Missing criteria or unknown profile names are refused at submission. Profile problems, missing tests, invalid output, blocked, an expired lease and patches that are too large need human judgment. After one build, at most three corrections are possible. A test failure sends back only the failing checks. A review sends back only findings. The reviewer receives AC1 to ACn in input order. Approval requires all criteria passed, no high or critical findings, valid test results and exactly the same commit. A test can itself produce misleading output. Review changed tests too.

## Transport

Redis 7 Streams with the groups builder, reviewer and validator on agentduo:jobs:ROLE and coordinator on agentduo:events. XREADGROUP blocks briefly. XAUTOCLAIM recovers pending entries after 60 seconds. One local consumer per role prevents competing claims during a long step. Redis idle time is not proof of a start. The actual start also requires an exactly matching active file written by control and a valid deadline. SQLite records the inbox ID, status and new outbox row atomically before the result is acknowledged. The worker writes the report and its own result journal with fsync, rename and directory fsync before publication and XACK. A redelivery uses the same journal. Redis contains references with UUID, size and SHA-256. Only invalid message metadata goes to the bounded dead-letter stream.

After a crash before or after XADD, the same logical job is offered again, also after a restart or loss of Redis data. Open outbox rows are repeated every 20 seconds. Old attempts are compared on task, sender, step, attempt, round, delivery, causation ID, deadline, commit and increasing fencing token. Heartbeats every 10 s show liveness and bytes of progress separately. A silent CLI may keep working until the hard deadline. The defaults are 900 s per step and 3600 s per task. An explicit temporary error can get two new deliveries with backoff and jitter. A network error in the bus is retried a limited number of times before systemd can start the process again.

On cancellation or expiry, control withdraws the proof of start. The local process checks this about every 200 ms, sends TERM to the process group and KILL after 400 ms. The PID namespace and systemd KillMode limit leftover children. Workers durably mark a start before execution. An uncertain outcome or a leftover running file blocks further writes until an operator checks the process status. A manual retry starts from the original base with a new task ID. A crash between an external call and storing its result can cause costs without a report. There is no exactly-once guarantee.

AOF everysec can lose about one second of bus data on a power failure. The journal and SQLite are the recovery source. XDEL happens only after XACK, on the role's own stream with one group. A crash between those two can leave acknowledged entries behind. Work streams are not trimmed by length automatically. Terminal artifacts expire after 14 days through control and cleanup jobs for the worker. Metadata and inbox are kept. After refs are removed, Git objects can still exist until Git gc. A crash outside SQLite can leave unlinked files or refs. Check those by hand when all services are stopped. Broken storage requires a backup.

## CLI contract

Every attempt gets a fresh context and private scratch space. Sessions are recorded in the step history with task, role, adapter and attempt. No global resume. Codex uses a role-bound CODEX_HOME for login, --ephemeral to separate tasks and a separate schema file per attempt. Claude gets an explicit session ID. Both receive stdin. The wrapper trusts only a validated Build or Review, never a process status reported by the model. JSONL requires thread.started, turn.started, item.completed with agent_message and turn.completed with usage. Claude requires a successful result with structured_output. Unknown protocols stop the task. The schemas are in schemas/.

The soft limit is 5 USD of reported costs. Missing costs appear as unknown. Claude gets the remaining budget and at most 12 turns. Codex gets no fictional turn or dollar budget. A turn in progress can exceed the limit. That is why the strict cost option blocks before the first model step. The limit applies per task, so a manual restart also gets a new budget.
