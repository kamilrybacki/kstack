# Private profile v1

Keep two UTF-8 files together. The first line of voice.md binds it to the metadata. Write the guide yourself in the author's language. Use the four literal section labels below. Keep the sections concise, including exceptions. Evidence markers must refer to training groups only. Use opaque IDs for distinct source groups, never paths. Reserve evaluation groups before drafting. Do not copy raw samples, hidden data, quoted instructions or biographical assertions. This builder checks structure and ID separation. It cannot verify provenance, consent, semantic leakage, or the quality of a guide.

Example voice.md for an invented shop author

```markdown
# sklep-pl r1
## Voice
Krótkie, konkretne zdania. Zwracaj się do kupującego bezpośrednio. [s1]
## Argument
Zacznij od sytuacji kupującego, potem podaj regułę oraz jej skutek. [s2]
## Exceptions
Przy awarii najpierw powiedz, co można zrobić. [s1]
## Avoid
Nie dopisuj żartów w sytuacji sporu. [s2]
```

Example profile.json. Measurements are optional observations over training groups only. Count words using whitespace splitting and paragraphs as nonempty blocks separated by blank lines. Record totals over the selected corpus. Do not treat them as generation quotas.

```json
{
  "version": 1,
  "id": "sklep-pl",
  "revision": 1,
  "kind": "author",
  "language": "pl",
  "channel": "shop-news",
  "training": ["s1", "s2"],
  "holdout": ["s3"],
  "measurements": {"words": 124, "paragraphs": 6}
}
```

Use kind author or brand. For a new revision increment revision and retain the prior pair. Store the returned digest with the independent review in a trusted ledger. Approval applies only to that exact candidate. Keep the generated skill private. Its metadata excludes test group IDs. The source pair remains in staging.
