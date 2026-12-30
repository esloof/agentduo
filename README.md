# AgentDuo op Raspberry Pi 5

> **In English:** AgentDuo lets one AI coding assistant build (Codex) and another review (Claude Code). A small program without any AI runs the tests in a sandbox in between, and a human decides what happens with the result. Nothing is pushed, merged or deployed automatically. This is a personal experiment on a Raspberry Pi 5, not a finished product: read [what has and hasn't been tested](docs/verification.md) first. The documentation is in Dutch.

AgentDuo maakt één voorstel per taak op basis van een lokale Git-commit. Codex bouwt, de validator draait het vooraf geconfigureerde testprofiel en Claude reviewt. De modellen werken bij hun provider. Er is geen automatische push, merge of deployment.

**Status op 30 december 2026** — De lokale mockdemo met echte Git, SQLite en geïsoleerde Python-unittests werkt op deze Pi. De Redis-configuratie en het installatiescript zijn in tijdelijke containers getest. De installatie draait sinds 30 december 2026 op deze Pi, inclusief beheersocket. Eén kleine liveproef met Codex als bouwer en Claude als reviewer is geslaagd. Lees voor ingebruikname [de controles](docs/verification.md), [de architectuur](docs/architecture.md) en [het rechtenmodel](docs/security.md).

## Meteen uitvoeren

De aanwezige projectomgeving heeft Pydantic en PyYAML uit de lokale uv-cache. Vanuit een gewone terminal op deze Pi werkt dit zonder installatie en zonder inloggen.

```bash
cd ~/agentduo
scripts/agentduo doctor
scripts/agentduo demo --mock
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

Doctor geeft exitcode 1 als bijvoorbeeld de Docker-daemon niet bereikbaar is. De demo kan dan nog zelfstandig draaien. Op een verse checkout maak je eerst een Python 3.11+ venv met `python3 -m venv .venv` en installeer je de afhankelijkheden met `.venv/bin/pip install -e .`. Het script `scripts/agentduo` gebruikt altijd de broncode in deze checkout.

De demo maakt een privémap in /tmp en toont het pad. De fake-builder trekt eerst getallen af. De echte test faalt, daarna klopt de som. De reviewer vindt nog een ontbrekende docstring. De tweede correctie levert een groen testresultaat en goedkeuring op dezelfde commit. Controleer `original/`, `control/*/candidate.patch` en `control/*/report.json`. Verwijder later alleen de specifieke demo-directory. Een sandbox kan /tmp na afloop opruimen. De demo gebruikt één foregroundproces en een lokale bestandsbus. De liveversie gebruikt vier processen en Redis Streams.

## Installatie op Debian 13 ARM64

Onderstaande beheerhandelingen zijn voor de operator na goedkeuring. Gebruik een gekoelde Pi met 8 GB, lokale NVMe of SSD, recente Git, systemd, Python met venv en pip, util-linux, openssl, bubblewrap, Docker Engine met Compose en de twee officiële Linux ARM64-binaries. Controleer herkomst en versies voordat je bestanden als root installeert. Gebruik geen persoonlijke configuratie als serviceconfiguratie. Installeer Docker volgens de [Debian-handleiding](https://docs.docker.com/engine/install/debian/). De CLI's moeten zelfstandige ELF-bestanden zijn. Installeer vanuit de [Codex-releases](https://github.com/openai/codex/releases) en [Claude-setup](https://code.claude.com/docs/en/setup). De adapter controleert de versies in [verification.md](docs/verification.md).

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

Het script weigert bestaande installatiepaden en accounts. Het maakt serviceaccounts, drie overdrachtsgroepen, een beheergroep, alleen lokaal gegenereerde Redis-sleutels, een venv, een tmpfiles-regel en vier units. Het start niets. Controleer bij onderbreking welke nieuwe paden al bestaan. Log opnieuw in voor groepslidmaatschap. Voer de installatie uit vanaf een vertrouwde, door jou gecontroleerde checkout en wheelmap.

Pas met `sudoedit /etc/agentduo/config.yaml` het goedgekeurde profiel aan. Het enige profiel heet `python`. Standaard draait /usr/bin/python3 -P -m unittest discover. Bestaande testbestanden die onder `protected_tests` vallen, worden na iedere bouwstap uit de basecommit teruggezet. Moet een taak bestaande tests wijzigen, doe dat dan zelf vooraf in de basecommit. Voor pytest installeert de operator vooraf expliciet `sudo apt install python3-pytest` en verandert argv in `["/usr/bin/python3", "-m", "pytest", "-q"]`. Voeg alleen beoordeelde afhankelijkheden toe aan het runtimebeeld onder /usr. Er is geen pip- of netwerkstap tijdens tests. Paden en poort in YAML moeten overeenkomen met units, tmpfiles, Compose en installatiescript.

## Aanmelden buiten de bouwsessie

Meld elke provider aan als de bijbehorende Unix-rol. De accountlogin kan een browser op een tweede apparaat vereisen. Voer dit vanuit /tmp uit zodat er geen gebruikersproject wordt geladen. Geef geen sleutel door via argumenten of chat.

```bash
cd /tmp
B=/var/lib/agentduo/auth/builder/codex
R=/var/lib/agentduo/auth/reviewer/claude
sudo -u agentduo-builder env -i PATH=/usr/bin:/bin HOME="$B" CODEX_HOME="$B/.codex" /opt/agentduo/bin/codex login --device-auth
sudo -u agentduo-builder env -i PATH=/usr/bin:/bin HOME="$B" CODEX_HOME="$B/.codex" /opt/agentduo/bin/codex login status
sudo -u agentduo-reviewer env -i PATH=/usr/bin:/bin HOME="$R" /opt/agentduo/bin/claude auth login --claudeai
sudo -u agentduo-reviewer env -i PATH=/usr/bin:/bin HOME="$R" /opt/agentduo/bin/claude auth status --json
```

Als device-login uitstaat gebruik je `codex login` in dezelfde omgeving. Voor API-facturering kun je een lokaal beveiligd sleutelbestand via stdin aanbieden aan `codex login --with-api-key` in dezelfde omgeving. Voor Claude is er `claude auth login --console` of een bestand `$R/api.key` met uitsluitend de sleutel, eigenaar agentduo-reviewer, modus 0600. De wrapper stelt dan uitsluitend bij Claude ANTHROPIC_API_KEY in. Verwijder dat bestand bij terugkeer naar accountlogin. Gebruik geen productiegeheimen. Accountlimieten verschillen van API-facturering. Alleen een geautoriseerde liveproef kan bevestigen dat het betreffende abonnement en beheerdersbeleid dit toestaan.

## Services en controles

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

De hosttest voert Python uit als root. Gebruik alleen gecontroleerde testbestanden. Zie [testdetails](docs/verification.md) voor de losse Redis-test. Controleer ook `sudo docker compose -f /opt/agentduo/compose.yaml port redis 6379` en `sudo journalctl -u 'agentduo-*' -n 50`. Schakel autostart pas na de controles in met `sudo systemctl enable agentduo-{control,builder,reviewer,validator}`. De foregroundcommando's zijn `agentduo run coordinator` en `agentduo run builder`, `reviewer` of `validator` binnen de overeenkomstige geharde serviceomgeving. Start voor ontwikkeling buiten die omgeving de mockdemo.

## Registratie en gebruik

Gebruik uitsluitend een vertrouwde Git-repository zonder lokale secrets. Registreer een schoon, expliciet lokaal pad buiten /home. ProtectHome verbergt persoonlijke projecten. Voor een project in de thuismap kun je een eenmalige, alleen voor control toegankelijke kopie maken. De volgende opdracht gebruikt uitsluitend de gecommitteerde HEAD. Controleer eerst dat /srv/agentduo-input nog niet bestaat.

```bash
source_repo=/absoluut/pad/naar/repo
sudo install -d -m700 -o agentduo-control -g agentduo-control /srv/agentduo-input
git -C "$source_repo" bundle create - HEAD | sudo -u agentduo-control tee /srv/agentduo-input/base.bundle >/dev/null
sudo -u agentduo-control git clone --no-checkout /srv/agentduo-input/base.bundle /srv/agentduo-input/project
agentduo repo register /srv/agentduo-input/project
```

De basis blijft vast. Geen synchronisatie met latere commits. Geen symlinks, submodules, LFS, .gitattributes, .env, .gitmodules, AGENTS.md, CLAUDE.md of lokale CLI-configuratie in de export. Gebruik de lijst in gitops.py. Beperkingen zijn 4096 entries, diepte 32, 4 MiB per bestand, 32 MiB bron, SHA-1 Git-repository en 256 KiB reviewpatch.

**Alleen na expliciete toestemming voor een liveproef** mag je een taak indienen. Controleer eerst of het voorbeeld bij de geregistreerde repository past. Pas titel, instructie en criteria lokaal aan. Het indienen kan direct geld kosten.

```bash
agentduo submit --file examples/task.yaml
agentduo list
id=VUL_TAAK_UUID_IN
agentduo status "$id"
agentduo logs "$id" --follow
agentduo artifacts "$id"
agentduo artifacts "$id" --get POGING_UUID/candidate.patch > voorstel.patch
git -C "$source_repo" apply --check "$PWD/voorstel.patch"
```

Bekijk de patch, validatorrapporten en samenvatting vóór handmatige toepassing. `logs` volgt status en historie. `agentduo cancel "$id"` is herhaalbaar. `agentduo retry "$id"` maakt een nieuwe taak met een verwijzing naar de vorige. Bij onzekere kosten is bovendien `--accept-uncertain` vereist. Zie [beheer en herstel](docs/operations.md) voor vastgelopen pogingen, rollen wisselen, back-up, restore en verwijderen.

De actuele testresultaten staan in [verification.md](docs/verification.md).
