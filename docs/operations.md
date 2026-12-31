# Operations

## Swapping roles and troubleshooting

1. Stop new submissions and wait with `agentduo list` until there are no active or queued tasks. Then run `sudo systemctl stop agentduo-{control,builder,reviewer,validator}`.
2. Change only the values under roles in /etc/agentduo/config.yaml. Log in the new combination as described in the README, with builder/claude and reviewer/codex and the matching accounts. Check the login result for both. An active task with different settings prevents control from starting.
3. Start the four units again. Check the socket, the latest log lines and the role assignment. Use an approved small test for new versions or changed organization settings.

| Signal | Action |
|---|---|
| login | Check HOME, CODEX_HOME, file permissions and account status under the right service identity. Log in again. |
| No admin connection | Check `id`, `namei -l /run/agentduo/admin`, that the control unit is active and that your group session is renewed. |
| Redis unavailable | Check `sudo docker compose -f /opt/agentduo/compose.yaml ps`, container logs, ACL and free space. Start Redis first, then if needed `sudo systemctl reset-failed 'agentduo-*'` and the four units. |
| infrastructure | Test doctor, unshare, bubblewrap, prlimit and test dependencies. Check that unittest finds tests and that the CLI path is a standalone binary. There is no fallback to host tests. |
| lease, deadline, uncertain | Check status, worker logs, remaining processes and costs that may already have been made. There is no automatic new paid call. |
| invalid_result_or_snapshot | Check the schema, forbidden paths, size and read permissions. Do not loosen restrictions to get around an error. |

After an uncertain outcome, a running marker can remain. Stop all four units. Check `systemctl show agentduo-builder -p ActiveState -p ControlGroup -p MainPID` and the corresponding roles, `systemd-cgls` and `pgrep -a -u agentduo-builder` for every identity involved. Leave the block in place as long as it is not certain that all processes have stopped. Find the exact attempt with `sudo find /var/lib/agentduo/exchange -name 'running-*'`. Move only the confirmed, leftover marker to a private archive owned by root. Do not touch the journal, exports and SQLite. Start the services, check the task status and decide deliberately whether you accept new costs. For an unfinished task, control first recovers the existing identity. A restart is not a new authorization.

## Backup and restore

Plan a maintenance window. Let the queue run empty and stop the units. Use the commands below as administrator, with your own new backup path on a protected disk. They read no auth directory, API key or Redis ACL. The files can contain sensitive project and model data.

```bash
sudo -i
umask 077
cd /opt/agentduo
systemctl stop agentduo-{control,builder,reviewer,validator}
docker compose stop redis
backup=$(mktemp -d /mnt/backup/agentduo.XXXXXXXX)
cd /var/lib/agentduo
sqlite3 control/tasks.db ".backup '$backup/tasks.db'"
sqlite3 "$backup/tasks.db" 'PRAGMA integrity_check'
tar --acls --exclude='control/tasks.db*' --exclude='*/stdout' --exclude='*/stderr' -cpf "$backup/state.tar" control exchange builder reviewer validator
cp /etc/agentduo/config.yaml "$backup/"
volume=$(docker volume inspect agentduo_data --format '{{.Mountpoint}}')
tar -C "$volume" -cpf "$backup/redis.tar" .
cd /opt/agentduo
docker compose start redis
systemctl start agentduo-{control,builder,reviewer,validator}
exit
```

Restore only to a stopped installation of the same version. First check the archive, keep all existing data separately and use empty target directories. Unpack state.tar under /var/lib/agentduo with owners and ACLs. Copy tasks.db to control/tasks.db as agentduo-control:agentduo-control, mode 0600. Do not use old -wal or -shm files. Check the account names and group permissions. Put redis.tar, including the complete appendonlydir, back into the empty, stopped Compose volume. Use the ACL and keys of the target installation. Check the profile and log in to both providers again separately. Start Redis and then the services. Check `agentduo list` and block when in doubt about earlier external calls. If Redis data is lost, the outbox reconstructs only the steps that are still open. Test a restore regularly on a separate installation without live calls.

## Removal

First save the proposals and backups you want to keep. Check that the accounts and directories belong exclusively to this installation. Stop and disable the four units. The steps below keep all source data, the volume and the configuration for recovery.

```bash
sudo systemctl disable --now agentduo-{control,builder,reviewer,validator}
sudo docker compose -f /opt/agentduo/compose.yaml down
sudo rm /etc/systemd/system/agentduo-{control,builder,reviewer,validator}.service /etc/tmpfiles.d/agentduo.conf
sudo systemctl daemon-reload
```

Revoke the provider logins. Then archive or delete /opt/agentduo, /etc/agentduo, /var/lib/agentduo and, if present, the specially created /srv/agentduo-input, one by one. Only after that, remove the accounts with `sudo userdel agentduo-builder` and likewise for reviewer, validator and control, without -r. Remove unused groups of its own with groupdel and remove the operator from agentduo-admin. Only after a separate check, optionally run `sudo docker volume rm agentduo_data`. Leave Docker, the personal CLIs, other projects, general packages and the original Git repository intact.
