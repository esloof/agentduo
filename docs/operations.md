# Beheer

## Wisselen en storingzoeken

1. Stop nieuwe inzendingen en wacht met `agentduo list` tot er geen actieve of wachtende taken zijn. Stop dan `sudo systemctl stop agentduo-{control,builder,reviewer,validator}`.
2. Wissel alleen de waarden onder roles in /etc/agentduo/config.yaml. Meld de nieuwe combinatie aan volgens README met builder/claude en reviewer/codex en de bijbehorende accounts. Controleer het loginresultaat voor beide. Een actieve taak met andere instellingen verhindert starten van control.
3. Start de vier units opnieuw. Controleer de socket, laatste logregels en de rolverdeling. Gebruik een goedgekeurde kleine proef voor nieuwe versies of gewijzigde organisatie-instellingen.

| Signaal | Actie |
|---|---|
| login | Controleer HOME, CODEX_HOME, bestandsrechten en accountstatus onder de juiste service-identiteit. Meld opnieuw aan. |
| Geen adminverbinding | Controleer `id`, `namei -l /run/agentduo/admin`, actieve control-unit en vernieuwde groepssessie. |
| Redis unavailable | Controleer `sudo docker compose -f /opt/agentduo/compose.yaml ps`, containerlogs, ACL en vrije ruimte. Start eerst Redis, daarna zo nodig `sudo systemctl reset-failed 'agentduo-*'` en de vier units. |
| infrastructure | Test doctor, unshare, bubblewrap, prlimit en testdependencies. Controleer of unittest tests vindt en of het CLI-pad een zelfstandige binary is. Geen fallback naar hosttests. |
| lease, deadline, uncertain | Controleer status, workerlogs, resterende processen en mogelijk reeds verbruikte kosten. Geen automatische nieuwe betaalde aanroep. |
| invalid_result_or_snapshot | Controleer het schema, verboden paden, grootte en leesrechten. Verlaag geen restricties om een fout te omzeilen. |

Na een onzekere uitkomst kan een running-marker aanwezig blijven. Stop alle vier units. Controleer `systemctl show agentduo-builder -p ActiveState -p ControlGroup -p MainPID` en overeenkomstige rollen, `systemd-cgls` en `pgrep -a -u agentduo-builder` voor elke betrokken identiteit. Laat de blokkade intact zolang niet vaststaat dat alle processen zijn gestopt. Controleer met `sudo find /var/lib/agentduo/exchange -name 'running-*'` de exacte poging. Verplaats uitsluitend de bevestigde, achtergebleven marker naar een privéarchief van root. Laat journal, exports en SQLite ongemoeid. Start de diensten, controleer de taakstatus en kies bewust of je opnieuw kosten accepteert. Bij een onvoltooide taak herstelt control eerst de bestaande identiteit. Een herstart is geen nieuwe autorisatie.

## Back-up en herstel

Plan een beheervenster. Laat de queue leeglopen en stop de units. Gebruik onderstaande opdrachten als beheerder met een eigen nieuw back-uppad op een beveiligde schijf. Ze lezen geen auth-directory, API-sleutel of Redis-ACL. De bestanden kunnen wel gevoelige project- en modeldata bevatten.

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

Herstel alleen op een gestopte installatie van dezelfde versie. Controleer eerst het archief, bewaar alle bestaande data apart en gebruik lege doelmappen. Pak state.tar onder /var/lib/agentduo uit met eigenaars en ACL's. Kopieer tasks.db naar control/tasks.db als agentduo-control:agentduo-control, modus 0600. Gebruik geen oude -wal of -shm bestanden. Controleer de accountnamen en groepsrechten. Zet redis.tar inclusief de volledige appendonlydir terug in het lege, gestopte Compose-volume. Gebruik ACL en keys van de doelinstallatie. Controleer het profiel en meld beide providers afzonderlijk opnieuw aan. Start Redis en daarna de diensten. Controleer `agentduo list` en blokkeer bij twijfel over eerdere externe aanroepen. Bij verloren Redis-data reconstrueert de outbox alleen nog openstaande stappen. Test herstel regelmatig op een aparte installatie zonder liveaanroepen.

## Verwijderen

Bewaar vooraf gewenste voorstellen en back-ups. Controleer dat accounts en mappen exclusief aan deze installatie toebehoren. Stop en schakel de vier units uit. Onderstaande stappen behouden alle brondata, het volume en configuratie voor herstel.

```bash
sudo systemctl disable --now agentduo-{control,builder,reviewer,validator}
sudo docker compose -f /opt/agentduo/compose.yaml down
sudo rm /etc/systemd/system/agentduo-{control,builder,reviewer,validator}.service /etc/tmpfiles.d/agentduo.conf
sudo systemctl daemon-reload
```

Trek providerlogins in. Archiveer of verwijder daarna gericht /opt/agentduo, /etc/agentduo, /var/lib/agentduo en eventueel de speciaal gemaakte /srv/agentduo-input. Verwijder pas daarna de accounts met `sudo userdel agentduo-builder` en analoog voor reviewer, validator en control, zonder -r. Verwijder ongebruikte eigen groepen met groupdel en verwijder de operator uit agentduo-admin. Verwijder alleen na aparte controle desgewenst `sudo docker volume rm agentduo_data`. Laat Docker, de persoonlijke CLI's, andere projecten, algemene pakketten en de originele Git-repository intact.
