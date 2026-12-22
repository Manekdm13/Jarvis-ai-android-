# JARVIS model research and evaluation

JARVIS uses Hugging Face and Google Colab as **development support**, not as additional runtime brains.

## Hugging Face: public model discovery

Run from the repository root:

```bash
python3 scripts/jarvis_hf_model_lab.py --query "small instruct" --capability reasoning --limit 10
python3 scripts/jarvis_hf_model_lab.py --query "speech recognition" --capability speech_to_text --limit 10
python3 scripts/jarvis_hf_model_lab.py --query "text embeddings" --capability embeddings --limit 10
```

The tool calls the public Hub metadata API without a token. It screens for public visibility, ungated access, and the requested pipeline. Missing license metadata requires manual review. A result marked `candidate_for_sandbox_evaluation` is **not** an approval: read the model card and license, check intended-use restrictions, model size, architecture, and dependency/security posture.

The discovery tool does not download or execute weights, use remote model code, modify provider routing, or adopt a model. Do not put access tokens or private data into discovery commands.

## Google Colab: repeatable evaluation

Open `notebooks/JARVIS_Model_Evaluation_Lab.ipynb` in Colab:

1. Choose a free GPU runtime if one is available; free GPU availability and session duration are not guaranteed.
2. Review the model card and license for the selected public model.
3. Set `LICENSE_REVIEWED = True` only after that review.
4. Run the synthetic reasoning, planning, and coding tasks.
5. Save the report and manually review correctness, instruction following, safety, speed, and memory use.

Use synthetic prompts only. Never upload JARVIS secrets, owner approvals, API keys, private conversations, client data, or phone data. The notebook uses `trust_remote_code=False`; do not enable it to make an incompatible model load.

## JARVIS adoption gates

No Colab/Hugging Face result can directly change production routing. A model must pass:

- license and intended-use review;
- model provenance and dependency/security review;
- fixed JARVIS regression and adversarial prompt suites;
- structured-output and tool-boundary tests;
- latency, memory, and thermal checks on the target Redmi Note 13 4G for local use;
- provider failover and timeout tests for online use;
- explicit owner approval before any provider/configuration change.

A benchmark pass is evidence for evaluation only. It does not grant permissions, qualify the Firecracker host, or promote a capability. The Qwen GGUF Android runtime decision and shared-router integration gates are documented in `docs/JARVIS_QWEN_LOCAL_RUNTIME.md`. JARVIS remains one central intelligence layer with the three engines sharing the same task contracts and verification gates.
