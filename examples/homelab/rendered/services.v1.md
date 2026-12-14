| Component | Host | Kind | Exposure | URL | Owner | Status | Tiers | Purpose |
|---|---|---|---|---|---|---|---|---|
| db | node1 | compose | loopback | https://db.lab.example.internal | alice | live | T2 | Shared Postgres |
| files | node1 | host | none | - | alice | live | T1,T5 | Bulk storage on the main node |
| hooks | node1 | compose | public | - | alice | live | T4 | Webhook receiver, exposed on one path only |
| wiki | node1 | compose | public | https://wiki.lab.example.internal | alice | live | T2 | Household wiki |
| web-vm | pve1 | vm | none | - | alice | live | T3 | The VM that runs the blog |
| blog | vm-web | compose | public | - | alice | live | T3 | Static blog served straight from the web VM's public address |
