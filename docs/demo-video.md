# Ripple demo recording script

Target 1 minute 40 seconds. Record the browser at 1080p and read the English voiceover as you perform the actions. The demo uses fictional Provider A data. Keep the full video under two minutes.

Start with a fresh project so the scene opens with 13 items and zero reviews. Run this from the repository using an unused database filename, then open [Ripple on port 8001](http://127.0.0.1:8001).

```powershell
.\.venv\Scripts\python.exe -m ripple --database data/recording-demo.rl --port 8001
```

| Time | Show on screen | Voiceover |
| --- | --- | --- |
| 0:00–0:14 | Open on Ripple. Point to **Pricing & free-tier limits**, **Use Provider A**, and **Build the API integration**. | “Our team chose an API provider because its free plan covered the pilot. If the provider changes that limit, what else do we need to revisit? Ripple follows the connections between the source, the decision, and the work that depends on it.” |
| 0:14–0:32 | Open **Pricing & free-tier limits**. Change `10,000` to `1,000` on the first line only and click **Save change**. Pause on the count of seven. | “Here the free tier drops from ten thousand requests a month to one thousand. I save the change, and Ripple finds seven items that need review. The branding tasks are independent, so they stay up to date.” |
| 0:32–0:53 | Click **Use Provider A** in the queue. Show the old and new text. Click the path through **API budget estimate** to highlight it. | “I can see how the provider decision depends on the budget estimate, and how that estimate depends on the pricing source. The review shows both versions. Ripple also tells me which assumptions I need to check before confirming the decision.” |
| 0:53–1:12 | Open **API budget estimate**. Change the content to `Budget $29 per month for the paid plan.` and save. Add the note `Updated the estimate for the paid plan.` and confirm the selected reason. | “I update the budget to twenty-nine dollars and leave a review note. Confirming the budget resolves its review reason. The provider decision still needs attention because the capacity plan is still in the queue.” |
| 1:12–1:30 | Refresh the browser and select the budget item again. Open its **Change & review history** and show the note. Briefly show `examples/launch-demo.rl` in the repo or file listing. | “The review note survives a refresh. Ripple embeds Relate, uses Cypher to find affected items, and keeps the graph and review history together in a single local file.” |
| 1:30–1:40 | End on the map and queue or a simple card with the actual public repo URL. | “The repository includes the sample graph and setup instructions. You can run Ripple locally and try the whole workflow with your own data.” |

Keep the source title, the seven-item count, and the highlighted path legible. Run through the sequence once before recording. The budget edit can add new reasons downstream, so only show the count of seven immediately after the pricing edit. Use the actual repository URL in the final frame and verify that the uploaded video plays without an account.
