# Catalogo gratuito Lumia

Pipeline a costo zero per costruire `catalog.json` senza account a pagamento.

## Fonti

- Sitemap pubbliche dichiarate in `robots.txt` dei negozi configurati in `shops.json`.
- Dati strutturati schema.org `Product`/`Offer` e metadati OpenGraph nelle pagine prodotto.
- Open Beauty Facts, solo per arricchire prodotti con EAN/GTIN: brand, formato, ingredienti, PAO, categorie e foto. Dati Open Beauty Facts sotto licenza ODbL, con attribuzione nel catalogo.

## Regole

- Rispetta `robots.txt`, inclusi eventuali `Crawl-delay`.
- Una richiesta alla volta per negozio, con pausa configurabile.
- Massimo 350 pagine prodotto per negozio a ogni esecuzione programmata.
- Le offerte recenti restano nel catalogo e vengono rinfrescate a rotazione, partendo dalle più vecchie.
- Nessun bypass di login, paywall o protezioni anti-bot.
- Prezzo e disponibilità vanno sempre ricontrollati sul sito del negozio prima dell'acquisto.

## Esecuzione

GitHub Actions esegue la pipeline due volte al giorno nella repository pubblica e aggiorna `catalog.json` solo se cambia. L'app legge quel file dalla stessa origine GitHub Pages e mantiene la ricerca live come riserva.
