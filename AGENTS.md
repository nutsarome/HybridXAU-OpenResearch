# HybridXAU · Required shared handoff

Read [AI_HANDOFF.md](AI_HANDOFF.md) from disk before each task, takeover or resumed session, including its latest work log. Follow the handoff procedure there. The user requires this for every AI working in this folder.

- Append START with your agent name, task and scope before editing. Recheck outstanding work and preserve concurrent edits.
- Append UPDATE after each meaningful unit of work, data change, decision or new test result. Refresh the current summary when facts change. Include file paths, failures and remaining work. Logging itself needs no extra entry.
- Before returning control append DONE or BLOCKED with verification and the next step. Check the last entry was saved. Never delete prior entries or log secrets.
- Use `scripts/handoff.py` as documented in the shared file, or append UTF-8 Markdown manually if Python is unavailable. If writing fails, tell the user what was not recorded.
- Respond in Thai. Keep research and Replay isolated from trading. A handoff does not authorize a deployment, order, control change, or new phase.
