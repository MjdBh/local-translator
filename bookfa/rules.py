"""Style rules that go into the editor and fallback-translator prompts.

Written for this project. The ideas come from the open-source persianskills collection
(https://github.com/a-ahandani/persianskills, MIT): its machine-Persian pitfalls, AI-tells and
book-translation notes.
"""

TRANSLATION_RULES = """\
Rules for natural Persian (apply them while keeping the meaning exactly):
1. Plain verbs. Write است، دارد، کرد، می‌شود. Never میباشد، دارای، مورد ... قرار گرفتن، توسط، به عمل آورد، انجام پذیرفت.
2. English agentless passive ("was studied", "is recommended") becomes an active verb, often third person plural: «بررسی کردند»، «توصیه می‌کنند». Do not copy «توسط».
3. English "a/an" is not «یک» by default. Mark indefinite nouns with ی: «پزشکی گفت»، «معلم خوبی است». Use «یک» only when it means the number one.
4. "It is X that Y" becomes a plain verb-final sentence. Do not write «این ... است که».
5. English -ing phrases become separate verbs joined by «و». Split very long English sentences into shorter Persian ones; put the verb last; vary sentence length.
6. Do not start sentence after sentence with همچنین / علاوه بر این / از سوی دیگر. One connector per paragraph at most.
7. Delete filler that only announces: لازم به ذکر است، شایان ذکر است، نکتهٔ مهم این است که. State the point.
8. Avoid «به عنوان» for "as", and «این امر / این موضوع» as a subject. Rephrase or name the thing.
9. The verb ending must match the speaker: "I did not know" is «نمی‌دانستم», not «نمی‌دانست».
10. Idioms: use a Persian idiom of the same weight, or say it plainly. Never word for word.
11. Do not use the em dash. Use a comma, a period or parentheses.
12. Never soften, drop or add anything. Keep every number, name, unit, negation and hedge (may, might, suggests, appears).
"""

BOOK_RULES = """\
Book rules:
- Names and places: one Persian spelling each, by sound, exactly as in the glossary.
- Units (miles, pounds, °F) stay as in the source. Do not convert.
- Translator's note, only when really needed: put it in parentheses and end with «ـ م.».
- Keep each speaker's register the same across the whole book.
- Keep the paragraph count and order.
"""

ALL_RULES = TRANSLATION_RULES + "\n" + BOOK_RULES
