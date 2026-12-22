# The Cloud & Architecture Chronicle

A 4-page classic warm newsprint digital broadsheet covering Google Cloud, Google AI, Release Notes, Architecture Musings, Google Cloud Medium, and the broader cloud-native ecosystem. Curated by Romin Irani.

## Read Online

- **Newsstand & Back Issues:** https://rominirani.github.io/cloud-architecture-chronicle/
- **Subscribe by Email (Substack):** https://gcptechnuggets.substack.com/s/the-cloud-and-architecture-chronicle
- **Latest Edition (Always Current):** https://rominirani.github.io/cloud-architecture-chronicle/latest/
- **RSS Feed:** https://rominirani.github.io/cloud-architecture-chronicle/feed.xml
- **Reader Feedback:** https://forms.gle/AYmdmG2pJhnoFja46

## What Is Inside Each 4-Page Edition

- **Page 1 (Front Page):** Lead engineering deep dive with a vintage pen-and-ink etching, two front-page briefs, By The Numbers, and the Tell The Editor QR box.
- **Page 2 (Release Wire & Obituaries):** Google Cloud and AI Release Wire, In Memoriam Cloud Obituaries (real deprecations and breaking changes), The Chronicle Cartoon, and more Google Cloud Blog briefs.
- **Page 3 (Architecture & Community):** Richard Seroter's Daily Reading List, Around The Ecosystem (Kubernetes, CNCF, Dev.to, Go, Martin Fowler), Watch Tonight (Google Cloud Tech YouTube), six curated Google Cloud Medium guides, and The Editor's Column.
- **Page 4 (Puzzles & Learning Desk):** A validated 9x9 interlocking Cloud Mini-Crossword, Edition Trivia, The 5-Minute Learning Desk (rotating FinOps, Security, SRE, AI, and Dev tracks), Thought of the Day, Cloud Almanac, Cloud Classifieds, and an upside-down Answer Key.

## Publishing a New Edition Locally

```bash
python3 scripts/publish_edition.py --date YYYY-MM-DD --push
```

This compresses the two pen-and-ink illustrations for fast web loading, builds the browser-ready edition page and compact 4-page PDF under `docs/editions/YYYY-MM-DD/`, updates `docs/index.html`, `docs/latest/index.html`, and `docs/feed.xml`, generates ready-to-paste Substack email drafts (`data/substack-YYYY-MM-DD.md` and `data/substack-YYYY-MM-DD.html`), and pushes to GitHub Pages.

Other useful options:
- `python3 scripts/publish_edition.py --date YYYY-MM-DD --substack-only` generates only the Substack drafts from `docs/editions.json`.
- `python3 scripts/publish_edition.py --refresh-site --push` refreshes the newsstand index, edition toolbars, and all Substack drafts across existing issues.
