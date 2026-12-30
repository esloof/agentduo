# Uitvoering en herstel

Alleen de coördinator opent control/tasks.db met WAL, synchronous FULL, foreign keys en busy_timeout 5000 ms. De Unix-socket levert beheeropdrachten. Taken staan in rijvolgorde. Eén proceslock per rol houdt het aantal gelijktijdige aanroepen op één. De coördinator controleert eerst bestaande taken en plant maximaal één actieve taak. Het geconfigureerde profiel, de rollen en limieten worden bij start vastgelegd.

| Van | Mogelijke vervolgstaten |
|---|---|
| queued | preparing, cancelled |
| preparing | building, failed, cancelled, needs_human |
| building of correcting | validating, failed, cancelled, needs_human |
| validating | reviewing, correcting, failed, cancelled, needs_human |
| reviewing | ready_for_human, correcting, failed, cancelled, needs_human |
| ready_for_human, cancelled, failed, needs_human | geen |

Preparing en de eerste opdracht zitten in één transactie. Ontbrekende criteria of onbekende profielnamen worden al bij indiening geweigerd. Profielproblemen, ontbrekende tests, ongeldige uitvoer, blocked, een verlopen lease en te grote patches vragen menselijk oordeel. Na één bouw zijn maximaal drie correcties mogelijk. Een testfout stuurt alleen falende checks terug. Een review stuurt alleen bevindingen terug. De reviewer krijgt AC1 t/m ACn in invoervolgorde. Goedkeuring vereist alle criteria passed, geen high of critical, geldige testresultaten en exact dezelfde commit. Een test kan zelf misleidende uitvoer geven. Beoordeel ook gewijzigde tests.

## Transport

Redis 7 Streams met groepen builder, reviewer en validator op agentduo:jobs:ROL en coordinator op agentduo:events. XREADGROUP blokkeert kort. XAUTOCLAIM herstelt pending entries na 60 seconden. Eén lokale consumer per rol voorkomt concurrerende claims tijdens een lange stap. Redis-idle is geen startbewijs. De feitelijke start vereist ook een exact overeenkomend, door control geschreven active-bestand en een geldige deadline. SQLite legt inbox-ID, status en nieuwe outboxrij atomair vast voordat het resultaat wordt bevestigd. De worker schrijft het rapport en een eigen resultaatjournal met fsync, rename en directory-fsync vóór publicatie en XACK. Een herlevering gebruikt hetzelfde journal. Redis bevat referenties met UUID, grootte en SHA-256. Alleen ongeldige berichtmetadata gaat naar de begrensde deadletterstream.

Bij een crash voor of na XADD wordt dezelfde logische opdracht opnieuw aangeboden, ook na een herstart of verlies van Redis-data. Open outboxrijen worden om de 20 seconden herhaald. Oude pogingen worden vergeleken op taak, afzender, stap, poging, ronde, aflevering, causaal ID, deadline, commit en oplopend fencingtoken. Heartbeats om de 10 s tonen leven en bytes voortgang afzonderlijk. Een stille CLI mag tot de harde deadline werken. Standaard 900 s per stap en 3600 s per taak. Een expliciete tijdelijke fout kan twee nieuwe afleveringen met backoff en jitter krijgen. Een netwerkfout in de bus wordt begrensd herprobeerd voordat systemd het proces opnieuw kan starten.

Bij annuleren of verlopen trekt control het startbewijs in. Het lokale proces controleert dit circa elke 200 ms, stuurt TERM en na 400 ms KILL naar de procesgroep. De PID-namespace en systemd KillMode beperken achterblijvende kinderen. Workers markeren een start duurzaam vóór uitvoering. Onzekere afloop of een achtergebleven running-bestand blokkeert verdere writes totdat een operator de processtatus controleert. Een handmatige retry start vanaf de oorspronkelijke basis met een nieuwe taak-ID. Een crash tussen een externe aanroep en het opslaan van het resultaat kan kosten veroorzaken zonder rapport. Er is geen exactly-once garantie.

AOF everysec kan bij stroomverlies ongeveer één seconde busdata verliezen. Journal en SQLite zijn de herstelbron. XDEL gebeurt pas na XACK op de eigen stream met één groep. Een crash tussen die twee kan bevestigde entries laten staan. Er is geen automatische lengtetrim van werkstreams. Terminale artifacts verlopen na 14 dagen via control en opruimopdrachten aan de worker. Metadata en inbox blijven bewaard. Git-objecten kunnen na verwijdering van refs nog bestaan tot Git gc. Een crash buiten SQLite kan ongekoppelde bestanden of refs achterlaten. Controleer die handmatig wanneer alle diensten gestopt zijn. Defecte opslag vereist een back-up.

## CLI-contract

Elke poging krijgt een verse context en privé-scratch. Sessies worden met taak, rol, adapter en poging in de stapgeschiedenis geregistreerd. Geen globale hervatting. Codex gebruikt een rolgebonden CODEX_HOME voor login, --ephemeral voor taakscheiding en een apart bestand per poging voor het schema. Claude krijgt een expliciete sessie-ID. Beide ontvangen stdin. De wrapper vertrouwt alleen gevalideerde Build of Review, nooit door het model opgegeven processtatus. JSONL vereist thread.started, turn.started, item.completed met agent_message en turn.completed met usage. Claude vereist een succesvol result met structured_output. Onbekende protocollen stoppen de taak. De schema’s staan in schemas/.

De softlimiet is 5 USD aan gemelde kosten. Ontbrekende kosten verschijnen als unknown. Claude krijgt het resterende budget en maximaal 12 beurten. Codex krijgt geen fictief beurt- of dollarbudget. Een lopende beurt kan overschrijden. De strikte kostenoptie blokkeert daarom al vóór de eerste modelstap. De limiet geldt per taak, ook bij handmatige herstart ontstaat een nieuw budget.
