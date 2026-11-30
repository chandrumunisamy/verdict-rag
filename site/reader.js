// SQuAD 2 readers place both endpoints on CLS when the passage cannot answer.
// Only consider spans in the context and compare them to that passage's null score.
export async function loadReader(config, progress_callback) {
  const { AutoTokenizer, AutoModelForQuestionAnswering, env } =
    await import("https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1");
  env.allowLocalModels = false;
  env.backends.onnx.wasm.numThreads = 1;
  const { repo, revision, dtype } = config;
  const [tokenizer, model] = await Promise.all([
    AutoTokenizer.from_pretrained(repo, { revision, progress_callback }),
    AutoModelForQuestionAnswering.from_pretrained(repo, { revision, dtype, device: "wasm", progress_callback }),
  ]);
  return async function read(question, evidence) {
    let best = null;
    for (const source of evidence) {
      const inputs = tokenizer(question, { text_pair: source.text, truncation: true, max_length: 512 });
      const ids = Array.from(inputs.input_ids.data, Number);
      // RoBERTa encodes paired text as <s> question </s></s> passage </s>.
      const from = ids.indexOf(tokenizer.sep_token_id) + 2;
      const { start_logits, end_logits } = await model(inputs);
      const starts = start_logits.data, ends = end_logits.data;
      const nullScore = starts[0] + ends[0];
      for (let i = from; i < ids.length - 1; i++) {
        for (let j = i; j < Math.min(i + 40, ids.length - 1); j++) {
          const margin = starts[i] + ends[j] - nullScore;
          if (margin <= 2 || (best && margin <= best.margin)) continue;
          const span = tokenizer.decode(ids.slice(i, j + 1), { clean_up_tokenization_spaces: false }).trim();
          if (span && source.text.includes(span)) best = { text: span, sourceId: source.id, margin };
        }
      }
    }
    return best;
  };
}
