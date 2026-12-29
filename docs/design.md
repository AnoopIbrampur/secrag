# Design: request flow and contracts

    question -> scope.resolve -> (refuse / clarify) or retrieve -> generate (JSON) -> grounding.validate -> answer

## Scope (`scope.py`)
Finds companies and fiscal years in the question and checks them against the corpus manifest before
any retrieval or model call.
- company named but not indexed -> abstain, `company_not_in_corpus`
- fiscal year named but not indexed for that company -> abstain, `period_not_in_corpus`
- no company, and the question needs one -> `needs_clarification`, `ambiguous_company`
- company but no year -> continue with the latest indexed year and say so in `assumptions`

## Retrieval (`retrieve.py`)
`Retriever.search(question, scope, k) -> list[Hit]`; `Hit(id, text, metadata, score, ranks)`.

The `units` preset, used by default:
1. Keep only the filings the scope named.
2. Remove the company, the period and mentions of the filing from the question (`scope.focus_query`).
   The filter has settled them, and a table row contains none of them.
3. Compare the question with every row and sentence (`units.py`). A row is embedded as its section title,
   the heading above it and its label, without its figures.
4. A passage scores as its best row or sentence. The model still receives whole passages, with their
   column headings.
5. Take `k` passages from each filing the question needs, in turns, so one company cannot crowd out the other.

When the question matches no single filing there is nothing to remove, and whole passages are compared instead.

## Generation
The model gets numbered sources inside delimiters and returns JSON:
`{"status": "answered"|"not_found", "claims": [{"text": str, "citations": [int]}]}`.
Source text is data. Instructions found inside it are not followed.

## Validation (`grounding.py`), deterministic
For each claim: cited IDs exist; at least one citation; every number in the claim appears in a cited
source (scale and rounding aware) or is simple arithmetic on numbers that do; years and companies in
the claim match the cited filings. Claims that fail are removed from the answer and returned in
`rejected_claims` with a reason. No surviving claim -> abstain, `answer_not_supported`.

## Does it answer the question (`fit.py`), deterministic
The surviving claims are true but may be about something else. When the question asks for an amount, their
figures must be the right kind (dollars, dollars per share, a share count or a percentage), cover the whole
company and year, and include every company and year asked about. Otherwise -> abstain,
`does_not_answer`, and the claims move to `rejected_claims`. The pages show the ones that only report a figure.
A comparison drawn from incomplete figures can be false, so it gets the reason `incomplete_basis` and is not shown. Questions for an explanation are left alone.
Close definitions of the same line pass. So does a question the rules do not recognise as asking for an amount,
such as "Which had more cash?".

This proves that a figure appears in the cited passage. It does not prove that the sentence means
what the passage means. That is measured separately as faithfulness.

## Result (`answering.py`)
`status` answered | abstained | needs_clarification, `reason`, `answer`, `claims`, `rejected_claims`,
`sources`, `scope`, `assumptions`, `retrieval`, `model`, `latency_ms`, `request_id`.
