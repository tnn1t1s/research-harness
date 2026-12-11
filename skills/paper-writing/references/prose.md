# Prose rules for papers

The reader knows the field and was not in the room. Write so that person can follow every sentence without the session that produced it.

## Every noun resolves

- Each term, symbol, and abbreviation is defined at first use, then used the same way throughout. Pick one name for a thing and keep it; a second name reads as a second thing.
- No private references: a nickname, an internal run label, a threshold from a lab notebook. Either explain it in the reader's terms or leave it out.
- Don't open a sentence on "This", "That", "These", or "It" pointing back at something the reader must hunt for. Name it: "This shrinkage ..." rather than "This ...".
- Code identifiers and file names go in `\texttt{}` and are never the grammatical subject of a sentence.

## One point per unit

- One reason per sentence; if two reasons are given, say whether either alone is sufficient.
- One point per paragraph. A paragraph that restates the cells of a table belongs in the table.
- State the positive claim before, or instead of, a negation. "Ridge shrinks tc from -792 to -84" says more than "OLS does not regularize".

## Sentences readers can parse

- Keep subject and verb close; move long qualifiers after the verb.
- Put familiar context first and the new information at the end of the sentence, where stress falls.
- Put the action in the verb: "we compared", not "we performed a comparison".
- Active voice by default; use passive only when the actor is irrelevant.
- Vary sentence length. Avoid runs of short declarative sentences; connect related facts with subordinate clauses, semicolons, or "because", "although", "so".

## Words

- Specific over general: "mean squared error", not "performance"; "442 patients", not "a large cohort".
- Numbers carry units and scope, and come from macros.
- No marketing or filler vocabulary: novel, groundbreaking, remarkable, seamless, leverage, delve, crucial, pivotal, robust (without evidence), comprehensive, very, really, quite, essentially, basically.
- Don't hedge what was measured ("may suggest a possible improvement"), and don't inflate what was done ("propose" and "introduce" are for things that did not exist before; otherwise say "use", "combine", "adapt").
- No contractions in a paper (unlike other writing).

## Punctuation and shape

- At most one em dash per 500 words. In LaTeX source write `---` and `--`, and ``` ``quotes'' ```; keep `.tex` files pure ASCII.
- No rule-of-three lists by reflex, no aphorism closers, no rhetorical questions, no emoji, no bold phrases for emphasis in body text.
- Bulleted lists only for genuinely parallel items (contributions, assumptions); otherwise write sentences.

## Self-check before calling a draft done

1. Can every noun be resolved by a reader who joined today?
2. Does any sentence open on a bare pointer word or an identifier?
3. Does every number come from a macro, and does the sentence around it still match the number?
4. Is every claim worded at its ledger type?
5. Any filler, marketing word, or more than one em dash per 500 words?
6. Does the Limitations section cover every scope entry in the ledger?
