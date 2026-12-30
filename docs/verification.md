# Verificatie op 30 december 2026

Raspberry Pi 5 Model B Rev 1.0, aarch64, Debian 13.8, kernel 6.18.65+rpt-rpi-2712, 7,9 GiB RAM, bij aanvang 817 GiB vrij op NVMe. Python 3.13.5, Pydantic 2.14.4 met pydantic-core 2.50.5, PyYAML 6.0.5 uit lokale uv-cache. Git 2.47.3, systemd 257, bubblewrap 0.12.0, Docker-client 29.10.2 en Compose v5.8.1. Geen gemeten modelsnelheden.

## Bronnen en opties

- [Claude platform](https://code.claude.com/docs/en/setup), [headless](https://code.claude.com/docs/en/headless) en [CLI](https://code.claude.com/docs/en/cli-reference). Claude Code 2.1.358. Lokaal --help, auth login --help en auth status --help gecontroleerd. De lokale --bare slaat OAuth over. Gekozen --print --safe-mode --restricted --strict-mcp-config --disable-slash-commands --output-format json --json-schema met session-id, max-budget-usd en rolgebonden tools. --max-turns staat in de officiële referentie maar niet in het lokale help-overzicht. De combinatie met --version werd geaccepteerd. Het feitelijke beurtgedrag moet nog live worden bevestigd.
- [Codex ARM64](https://github.com/openai/codex), [niet-interactief](https://developers.openai.com/codex/noninteractive), doorgestuurd naar [ChatGPT Learn](https://learn.chatgpt.com/docs/non-interactive-mode). Codex CLI 0.180.0. Lokaal exec --help, exec resume --help en login --help gecontroleerd. exec --json --output-schema --skip-git-repo-check --sandbox workspace-write of read-only. Ook --ignore-user-config, --ignore-rules, --no-subagents, --no-read-memories en --ephemeral. --output-last-message en exec resume SESSION_ID zijn beschikbaar en niet nodig voor deze verse exports.
- [Redis Streams](https://redis.io/docs/latest/develop/data-types/streams/) en [AOF](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/). Gebruik Redis 7.4 voor ACL-selectors en XAUTOCLAIM. redis-py 5 of 6 is voorzien. De netwerkblokkade verhinderde installatie en versievalidatie van redis-py.

Beide lokaal geïnstalleerde binaries zijn ELF ARM aarch64 en geven ook binnen de CLI-mounts hun versie terug. JSONL en Claude-resultaten zijn representatieve testfixtures, geen vastgelegde betaalde sessies. Geen persoonlijke login bekeken of overgenomen.

## Reproduceren

```bash
cd ~/agentduo
scripts/agentduo doctor
scripts/agentduo demo --mock
PYTHONPATH=src .venv/bin/python -W error::ResourceWarning -m unittest discover -s tests -v
bash -n scripts/install.sh
docker compose config --format json
systemd-analyze verify systemd/*.service
```

De lokale suite controleert de toestandsmatrix, schema’s, stubexecutables, overlappende pipes, Git, snapshots, dubbele aflevering, busverlies via de bestandsbus, crashherstel, oude leases en markers, annulering, rolwisseling, foutieve commits, retentie en het correctiemaximum. Echte Linux-tests controleren het stoppen van procesgroepen, de read-only reviewer-mount en de validator met onzichtbare hostbestanden, eigen netwerknamespace, tmp en testkopie. Dit bewijst geen werking van de volledige geïnstalleerde stack.

Het bouwsandbox weigert de Docker-socket, Unix-socket bind en SO_PASSCRED bij systemd-analyze. De gerenderde Compose-binding is 127.0.0.1:6387. De losse opdracht bwrap --unshare-all faalde bij NETLINK_ROUTE. De geteste combinatie unshare -Urn en bubblewrap gebruikt een volledig geïsoleerde netwerknamespace zonder loopback op te brengen.

Voor de echte Redis-integratietest op Debian kun je zonder een permanente systeemdienst de server en tools uitpakken. Doe dit als gewone gebruiker met werkend pakketnetwerk en de Python-dependencies uit pyproject.toml.

```bash
cd ~/agentduo
.venv/bin/pip install 'redis>=5,<7'
redis_test=$(mktemp -d)
(cd "$redis_test" && apt download redis-server redis-tools && for f in *.deb; do dpkg-deb -x "$f" local; done)
PATH="$redis_test/local/usr/bin:$PATH" PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p test_host.py -v
```

Controleer bij missende bibliotheken `ldd "$redis_test/local/usr/bin/redis-server"`. De test gebruikt een eigen willekeurige loopbackpoort en tijdelijk wachtwoord en herstart uitsluitend die testserver. De twee overige hosttests vereisen de installatie uit README. Controleer daarna ook de vier systemd-units, redis-ACL's, eigen logins en de uiteindelijke sandboxes. Laat de eerste expliciet goedgekeurde liveproef een klein, kostenbegrensd project betreffen.

## Gemeten resultaat

Uitgevoerd op deze Pi vanuit een gewone sessie, buiten de bouwsandbox van Codex.

| Controle | Resultaat |
|---|---|
| test_core en test_execution | 39 geslaagd |
| Redis 7.4-container met de meegeleverde redis.conf en ACL-regels, inclusief geforceerde stop tijdens een correctieronde | geslaagd |
| Mockdemo | ready_for_human na twee correctierondes |
| Doctor | exitcode 0 |
| Codex-sandbox binnen de AgentDuo-bubblewrap, zonder modelaanroep | workspace-write schrijft, read-only niet |
| install.sh in een schone Debian 13-container, met systemctl als stub | geslaagd, tweede installatie weigert |
| test_unix_accounts in die container | geslaagd |
| systemd-analyze verify in die container | units geldig |

Overgeslagen: test_streams_and_loss (vraagt een lokale redis-server, de containertest dekt hetzelfde pad) (test_admin draait pas na installatie). Na installatie op de Pi op 30 december 2026 draaien Redis en de vier units, en slagen test_admin en test_unix_accounts. Beide accountlogins en de testisolatie zijn onder de hardening van de units gecontroleerd.

**Liveproef.** Eén kleine taak (`add(a, b)`) met echte modellen. De eerste poging stopte in needs_human: install.sh kopieerde `codex-code-mode-host` niet mee en de adapter kende waarschuwingsitems in JSONL niet. Na herstel ging de herkansing in 22 seconden van building via validating en reviewing naar ready_for_human, zonder correctierondes. Claude meldde 0,075852 USD, Codex meldt geen bedrag.

**Nog niet live getest:** een correctieronde met echte modellen, omgekeerde rollen, grotere projecten, annuleren tijdens een modelaanroep, een echte reboot, back-up en restore. Autostart staat aan. Nagebootst: units starten 15 seconden eerder dan Redis en herstellen vanzelf na twee herstarts per unit.

De containertest draai je met:

```bash
AGENTDUO_DOCKER_TEST=1 PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p test_host.py -v
```

De oorspronkelijke bouw meldde 30 geslaagde tests, maar demo en vijf tests faalden buiten de Codex-sandbox. RLIMIT_NPROC telde daar alle processen van de gebruiker mee. De limiet wordt nu binnen de nieuwe user-namespace gezet.
