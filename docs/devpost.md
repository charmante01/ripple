# Devpost submission draft

## Project name

Ripple

## Tagline

See which decisions and tasks need a second look when information changes.

## Description

### Inspiration

A team picks an API provider because its free plan covers the pilot. The provider later cuts the limit. The launch checklist still looks up to date, even though the budget, the provider choice, and the integration were based on the old number. Ripple gives teams a way to trace those dependencies before they act on stale information.

### What it does

Ripple is a local workspace for linking sources, assumptions, decisions, and tasks. When someone edits an item, Ripple finds everything that depends on it and opens a review reason for each affected item. The review shows the previous and new information and a path through the graph explaining why the item is in the queue.

The demo shows what happens when a fictional provider lowers its free plan limit from 10,000 to 1,000 requests per month. Seven items need review, including an integration task several links away. The unrelated branding tasks stay up to date. A reviewer can confirm one reason with a note while leaving other reasons open. A later change can reopen the review. You can also import your own graph from JSON and preview it before confirming a replacement.

### How we used Relate

Ripple embeds Relate through its Python client. `DEPENDS_ON` edges point from an item to the information it relies on. When an item changes, Cypher queries walk the reverse direction one layer at a time to find direct and indirect dependents. Relate stores the graph, revisions, impact records, and review notes in one portable `.rl` file. A transaction saves each edit with all of its review reasons. The same transaction model protects the current graph when an import fails partway through.

### Built with

Relate by Neo4j and its Python client, Cypher, Python 3.12, FastAPI, Uvicorn, HTML, CSS, JavaScript, and Cytoscape.js. OpenAI Codex assisted with project planning, implementation, testing, and documentation. Playwright was used to verify the browser workflow. The app runs locally without AI calls, paid services, or API keys.

### Try it

Follow the README to install the dependencies and run `python -m ripple` in the project environment. Open `http://127.0.0.1:8000`, choose **Pricing & free-tier limits**, and change the free limit to 1,000. The repository includes an inspectable Relate snapshot at `examples/launch-demo.rl` and a sample import at `examples/project.json`.

## Fields to fill before submitting

- Public GitHub repository URL. Apply the required `relate` topic. The optional topic is `relate-neo4j-hackathon`.
- Video URL. Check that judges can watch it without signing in or paying. Keep the screen recording within two minutes.
- Author and team details. Use the real names or accounts of the people entering the project.
- Optional screenshot. Capture the graph after the pricing edit, with the highlighted path and review reason visible.

[Official rules](https://relate.devpost.com/rules) · [Submission checklist](https://relate.devpost.com/)
