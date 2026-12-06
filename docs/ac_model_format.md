# SEDNO arithmetic model v1

`resources/ac_model.json` is a UTF-8 JSON object with this shape:

```json
{
  "version": 1,
  "word_unigram": {"12": 4, "Tamka": 10, "uwięzieni": 7},
  "word_bigram": {"": {"Tamka": 3}, "Tamka": {"12": 3}},
  "byte_contexts": {"": {"97": 4, "256": 2}, "61": {"256": 2}, "5461": {"109": 3}}
}
```

- Word symbols are exact, nonempty whitespace-free strings. Do not lowercase, strip punctuation or normalize Unicode. Train with Python's `str.split()`. Order the vocabulary by UTF-8 bytes.
- The bigram key is the previous word. Use `""` at message start. All other keys and all predictions must occur in the unigram vocabulary. For each word, the frequency is its unigram count plus eight times its count in the current bigram row. A missing row or count contributes zero. The internal escape symbol follows the entire vocabulary and has frequency 1.
- Byte keys are canonical lowercase hex strings for the last zero, one or two UTF-8 bytes. Each row maps decimal strings from `"0"` to `"256"` to counts. Symbol 256 marks the end of the sequence. Use the longest available row, starting with the empty context for each escaped word. Missing symbols in a row have frequency 1. The global row `""` is required and may be empty. All 257 symbols are ordered numerically.
- Counts are positive JSON integers, and each effective distribution must total less than `2**30`. JSON keys must be unique.

The sender and receiver load the same file with
`sedno.common.arith.configure_model(path, expected_sha)`. Set `ac_model_sha` in
the application configuration to the SHA-256 of the file's raw bytes. Any
change to JSON serialization changes that digest. The trainer must write
UTF-8 with LF newlines before computing the digest. Git also checks out these
model files with LF on Windows and Linux. The test fixture is an explicit
test input. The application supplies the production model at startup.

The first payload bit selects the representation. Zero codes the words of a
text that can be reconstructed by joining them with a single ASCII space.
An escaped word uses its UTF-8 bytes followed by byte symbol 256. One codes
the entire text as one UTF-8 byte sequence followed by symbol 256 and preserves
other whitespace exactly. Arithmetic bits follow MSB-first and the last byte
is zero-padded. The packet supplies the word count separately.

## Example Polish model

`examples/arithmetic/ac_model.json` is a demo model trained on the included
handwritten Polish corpus. It uses the same wire format. Both endpoints must
load the same model when exchanging packets. Regenerate the demo model from
the repository root with:

```sh
python -m examples.arithmetic.train_model examples/arithmetic/polish_corpus.txt examples/arithmetic/ac_model.json
```

The command prints the SHA-256 of the generated file. Evaluate compression
using messages outside the training corpus and compare the payload size in
bytes with the original UTF-8 size.
