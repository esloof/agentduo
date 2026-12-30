# Rechten en grenzen

Gebruik één vertrouwd ontwikkelproject. Unix-rechten en systemd zijn geen beveiligingsgarantie voor vijandige gebruikers op dezelfde machine. De CLI kan eigen authenticatiestaat bereiken. Geef deze accounts geen productiesleutels, persoonlijke HOME, docker-groep of toegang tot de Docker-socket. De modellen hebben netwerk nodig en kunnen brongegevens naar hun provider sturen. Controleer de hele geschiedenis vóór registratie. Een prompt, repositorytekst of review verleent geen extra bevoegdheden.

Onder /var/lib/agentduo gebruiken we C voor agentduo-control, R voor de desbetreffende rolaccount en S voor agentduo-share-ROL. C krijgt S via systemd. R is zelf lid van S. Geen worker zit in agentduo-admin.

| Pad | Eigenaar en groep | Modus | Toegang |
|---|---|---|---|
| /etc/agentduo/config.yaml | root root | 0644 | publiek beleid, schrijven alleen root |
| /etc/agentduo/ROL.key | root R, voor coordinator root C | 0640 | Redis-secret per dienst |
| /etc/agentduo/users.acl | root root | 0644 | alleen hashes van willekeurige 256-bit sleutels |
| /opt/agentduo | root root | 0755 | binaries, venv en Compose alleen root schrijft |
| control/ | C C | 0700 | SQLite, Git, patches, verslagen, snapshots |
| builder/, reviewer/, validator/ | R R | 0700 | journal, werkstaat en diagnostiek |
| auth/ROL/PROVIDER/ | R R | 0700 | alleen betreffende identiteit, schrijft voor refresh |
| exchange/ROL/ | C S | 2750 | C publiceert context en startbewijs 0640 |
| exchange/builder/UUID/ | C S | 2770 | poging, bestanden 0660 of 0770, nieuwe bestanden van builder via setgid |
| exchange/reviewer/UUID/ en exchange/validator/UUID/ | C S | 2750 | bestand 0640 of 0750, alleen lezen |
| exchange/ROL/out/ | R S | 2750 | R schrijft resultaten 0640, C leest |
| /run/agentduo/ en admin | C agentduo-admin | 0750 en 0660 | operator via groep en SO_PEERCRED of root |

De worker heeft alleen toegang tot het bij zijn rol behorende overdrachtsgebied. Binnen de CLI toont bubblewrap uitsluitend de actuele export op /work, eigen provider-HOME, schema, runtime /usr, systeembestanden voor naamresolutie en CA's, eigen proc/dev/tmp en één executable. Alleen de builder krijgt /work schrijfbaar. De reviewer heeft daarnaast een read-only mount en Codex read-only of Claude dontAsk. Agentproviders wisselen nooit Unix-identiteiten uit. Codex negeert gebruikersconfig en rules, laadt geen vorige sessies en gebruikt geen subagents. Claude gebruikt safe-mode, restricted, strict-mcp-config en uitgeschakelde slashcommando's. Controleer apart eventueel organisatiebeleid en beheerde plugins. De CLI kan zelf providerspecifieke ingebouwde functies hebben.

Tests krijgen via unshare -Urn een eigen user- en netwerknamespace met alleen inactieve loopback. Bubblewrap maakt PID-, IPC-, UTS- en mountnamespaces, verwijdert capabilities en mount /usr read-only plus /lib als symlink, /proc, /dev, eigen /tmp en schrijfbare /work op de testkopie. Hostroot, /etc, /home, /run en auth worden niet gemount. Houd /usr inclusief /usr/local vrij van private gegevens. Environment bevat alleen PATH, LANG en HOME. Geen Redis- of API-sleutels. De supervisor deelt geen open sockets met het testchild. Bij een isolatiefout stopt validatie. Een gewone niet-nul testexit gaat naar correctie. Infrastructuurdiagnose op stderr is heuristisch.

De builder kan bestaande beschermde tests niet blijvend wijzigen. Control zet ze terug uit de basecommit voordat de candidatecommit ontstaat en vermeldt teruggezette en nieuwe testbestanden in `status` en in de reviewcontext. Heeft de basecommit eigen tests en voegt de builder testbestanden toe, dan draait de validator eerst zonder die nieuwe bestanden en daarna met alles. Ieder commando krijgt een verse testkopie. Exitcode 0 telt bij unittest en pytest alleen met een zichtbaar eindresultaat. Een restgrens blijft: de geteste code draait in hetzelfde proces als de tests en kan bij opzet uitvoer vervalsen. Heeft de basecommit geen tests, dan is er geen onafhankelijk testbewijs (`independent: false`). Lees daarom altijd de patch.

Standaard prlimit per testproces geeft 768 MiB virtueel geheugen, 40 processen binnen de eigen user-namespace, 128 descriptors, 16 MiB per bestand en CPU-seconden gelijk aan de testtimeout. systemd begrenst daarnaast de hele validatorgroep op 1152 MiB, 64 taken en 150% CPU. Control heeft 640 MiB, beide modelrollen elk 1536 MiB. Redis gebruikt maximaal 96 MiB dataset met noeviction en 384 MiB containerlimiet voor onder meer AOF-rewrites. Samen 5248 MiB aan ingestelde maxima, geen reservering. Houd rekening met andere diensten, pagecache en temperatuur. Controleer `free -h`, `df -h` en `systemd-cgtop`. Bij minder dan 512 MiB vrij weigert control nieuw werk. Gebruik voor harde schrijflimieten een apart volume met quota.

Bescherm rapporten als broncode. De validator begrenst stdout en stderr elk op 16 KiB en redigeert enkele herkenbare patronen. Modeluitvoer en stderr zijn privédiagnostiek tot elk 512 KiB per poging. JSONL-regels maximaal 128 KiB, berichten 8 KiB, rapport/context elk 1 MiB. Automatische redactie is onvolledig. Lees ruwe uitvoer uitsluitend in een veilige viewer. Gebruik journald met bestaande rotatie en rate limits in de units en de lokale Docker-logdriver met drie bestanden van 5 MiB. Maak geen globale journald-wijzigingen voor AgentDuo. Gebruik versleutelde back-upopslag.
