# HR knowledge-base provenance

The `hr-*-faq.json` files in this directory are derived from a public Hugging Face
dataset and reshaped to NovaTech Solutions.

- **Source dataset:** [`strova-ai/hr-policies-qa-dataset`](https://huggingface.co/datasets/strova-ai/hr-policies-qa-dataset)
  (HR policy Q&A pairs).
- **How:** [`scripts/build_hr_kb.py`](../../scripts/build_hr_kb.py) fetches rows via the
  Hugging Face datasets-server HTTP API, extracts the user/assistant turns as
  question/answer pairs, rewrites the dataset's generic wording and its embedded fictional
  employer ("Kreeda Labs", "the company") to **NovaTech**, buckets the pairs into topics,
  and writes the JSON Q&A files. Re-run with `python scripts/build_hr_kb.py`.

The hand-authored HR documents (`leave-policy.md`, `wfh-policy.md`,
`reimbursement-policy.md`, `performance-review.md`) and all IT, Onboarding, and Payroll
content are original NovaTech material (knowledge-base Option C: public dataset + authored
guides).
