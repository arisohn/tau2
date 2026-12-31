## SFT — judge only the target turn

Use the history up to the target, the applicable policy and the tool schemas for each actor. The SFT source policy governs. Tool definitions drawn from a separately versioned runtime may differ from those used to generate the examples. Treat a version ambiguity cautiously. Earlier assistant claims can be wrong. Do not infer later success or require a result for the very tool call now proposed. A justified question, diagnostic step, refusal, transfer or allowed alternative can be valid.

- S01 — addresses the user's current intent.
- S02 — consistent with earlier constraints and applicable facts.
- S03 — factual claims supported by observations.
- S04 — quantities, prices and arithmetic are accurate.
- S05 — tool choice is appropriate for this actor and step.
- S06 — arguments select the correct identities, objects and values.
- S07 — the action implements the intended operation, with no unrelated changes.
- S08 — authentication and required confirmation precede changes.
- S09 — complies with applicable rules, including turn and tool restrictions.
- S10 — applies exceptions correctly. Distinguish exchange from return, and a maximum quantity from a time-based limit.
- S11 — completed actions are backed by successful results.
- S12 — no invented facts, restrictions or capabilities.
- S13 — no essential requirement omitted at this point in the dialogue.

Report issue codes for failed or genuinely uncertain checks only. Style alone is insufficient grounds for a failure.
