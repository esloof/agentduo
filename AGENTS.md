# AgentDuo onderhouden

Werk onder Python 3.11+ met de projectomgeving. Draai `PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v` en `scripts/agentduo demo --mock`. Exporteer na contractwijzigingen de schema’s en voorbeeldconfiguratie met `PYTHONPATH=src .venv/bin/python -m agentduo.schemas`.

Alleen de coördinator beheert SQLite, Git, overdracht en opvolgstappen. Workers wijzigen nooit autoritatieve Git-metadata of systeemconfiguratie. Alleen de builder wijzigt de toegewezen poging. Reviewer en validator werken met dezelfde commit. Houd modelinhoud gescheiden van uitvoeringsbewijs. Geef de validator geen netwerk of inloggegevens. Verwijder geen pending werk. Schakel bij ontbrekende hardening geen beveiliging uit.

Gebruik uitsluitend mocks zonder expliciete toestemming voor een betaalde liveproef. Start geen tweede bouwsessie in dezelfde map. Wijzig geen accounts of diensten zonder toestemming. Claude krijgt zijn instructie via stdin in adapters.py. Dit document wordt niet als autorisatie of lokaal CLI-configuratiebestand in exports meegenomen.

## Overdracht, 30 december 2026

Claude Code heeft de bouw van Codex afgemaakt en AgentDuo op deze Pi geïnstalleerd: vier systemd-units `agentduo-*` met autostart en de container `agentduo-redis-1`. De eerste liveproef eindigde in ready_for_human. Lees docs/verification.md voor wat wel en niet is getest. De installatie in /opt/agentduo volgt wijzigingen in deze map niet vanzelf.

Gewijzigd na de oorspronkelijke bouw:

- RLIMIT_NPROC wordt binnen de nieuwe user-namespace gezet. Ervoor telden alle processen van de gebruiker mee en faalden demo en tests buiten de Codex-sandbox. Draai tests dus ook buiten die sandbox.
- `protected_tests` worden uit de basecommit teruggezet. Nieuwe tests van de builder tellen niet als onafhankelijk bewijs.
- `codex-code-mode-host` hoort naast de codex-binary. Zonder dit bestand kan Codex 0.180.0 geen opdrachten uitvoeren.
- De Codex-parser accepteert items van het type error alleen met severity warning.

Open punten: een repository loskoppelen kan nog niet, en een liveproef met correctieronde is nog niet gedaan.
