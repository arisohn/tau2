## RL — judge a scenario and its reward specification

Identify mandatory goals, constraints, allowed alternatives and fallback behavior. Compare them to the actors, arguments and effects of the ordered reference actions, assertions and required communications. The policy and role-specific schemas describe this pinned evaluation environment. Its version may differ from the generator's. Reward criteria are the specification under review, not proof of success. Use the runtime default when reward_basis is absent. An omitted action requestor defaults to assistant. Distinguish defects from hypotheses that require dynamic execution.

- R01 — scenario, known facts, ticket and initial state are mutually coherent.
- R02 — intended goal and final reference outcome agree.
- R03 — all mandatory requests are addressed.
- R04 — reference actions and order are appropriate for the given state.
- R05 — tools, requestors and arguments agree with the role-specific definitions.
- R06 — a policy-compliant resolution is possible, including legitimate refusal or transfer.
- R07 — the specific reference path respects the applicable policy and exceptions.
- R08 — the right user can grant required permissions. Absence of a conversation transcript does not prove missing consent.
- R09 — reward conditions correspond to the intended result.
- R10 — the scored criteria cover essential results. Distinguish diagnostic assertions from actual reward components.
- R11 — earning credit does not require violating policy.
- R12 — identify any concrete way to earn credit without achieving the required outcome.

Do not assume an unobserved DB state or score. Do not infer a task defect merely from a difficult request, an allowed alternative, an extra lookup, or legitimate user-side device actions. Distinguish feasibility of the goal from correctness of the supplied path.
