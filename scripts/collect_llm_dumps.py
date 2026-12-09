import argparse
import json
import os
from pathlib import Path
import torch
import transformers
from transformers import AutoModelForCausalLM, AutoTokenizer

#Run using this command: .venv/Scripts/python.exe scripts/collect_llm_dumps.py --name qwen1.5b_bf16

# Map PyTorch dtypes to the exact strings required by the Compresso spec
DTYPE_MAP = {
    torch.float32: "fp32",
    torch.float16: "fp16",
    torch.bfloat16: "bf16",
    torch.int8: "int8",
    torch.uint8: "uint8",
}

def align_up(value: int, alignment: int) -> int:
    """Rounds `value` up to the nearest multiple of `alignment`."""
    return (value + alignment - 1) & ~(alignment - 1)

def tensor_to_raw_bytes(tensor: torch.Tensor) -> tuple[bytes, str]:
    """Extracts raw little-endian bytes and the Compresso dtype string from a tensor."""
    t = tensor.detach().cpu().contiguous()
    dtype_str = DTYPE_MAP.get(t.dtype, "unknown")

    # NumPy doesn't natively support bfloat16; view the raw 16-bit memory as uint16
    if t.dtype == torch.bfloat16:
        raw_bytes = t.view(torch.uint16).numpy().tobytes()
    elif dtype_str != "unknown":
        raw_bytes = t.numpy().tobytes()
    else:
        # Fallback for quantized/exotic dtypes: view as raw bytes
        raw_bytes = t.view(torch.uint8).numpy().tobytes()

    return raw_bytes, dtype_str

class DumpCollector:
    def __init__(self, bin_path: Path):
        self.bin_path = bin_path
        self.regions = []
        self.current_offset = 0
        # Open binary file for streaming writes so we don't blow up system RAM
        self.file = open(self.bin_path, "wb")

    def add_tensor(self, tensor: torch.Tensor, tag: str, kind: str):
        if tensor is None or tensor.numel() == 0:
            return

        # 1. Ensure the region starts on a 64-byte boundary
        aligned_offset = align_up(self.current_offset, 64)
        if aligned_offset > self.current_offset:
            pad_len = aligned_offset - self.current_offset
            self.file.write(b"\x00" * pad_len)
            self.current_offset = aligned_offset

        # 2. Write raw bytes
        raw_bytes, dtype_str = tensor_to_raw_bytes(tensor)
        length = len(raw_bytes)
        self.file.write(raw_bytes)

        # 3. Record region metadata
        self.regions.append({
            "offset": self.current_offset,
            "length": length,
            "tag": tag,
            "dtype": dtype_str,
            "kind": kind,
        })
        self.current_offset += length

    def finalize(self):
        """Pads the end of the file to a 4096-byte (4 KB) page boundary and closes."""
        final_size = align_up(self.current_offset, 4096)
        if final_size > self.current_offset:
            self.file.write(b"\x00" * (final_size - self.current_offset))
            self.current_offset = final_size
        self.file.close()
        return self.current_offset

def main():
    parser = argparse.ArgumentParser(description="Collect LLM memory dumps for Compresso.")
    parser.add_argument("--model", type=str, default="Qwen/Qwen2.5-1.5B", help="HuggingFace model ID")
    parser.add_argument("--name", type=str, required=True, help="Output dump name (creates data/dumps/NAME.bin & .json)")
    parser.add_argument("--prompt", type=str, default="Explain the architecture of modern memory hierarchies in computer systems.", help="Prompt to run")
    parser.add_argument("--max-new-tokens", type=int, default=64, help="Tokens to generate to populate KV cache")
    parser.add_argument("--dtype", type=str, default="bf16", choices=["fp32", "fp16", "bf16"], help="Model load precision")
    parser.add_argument("--skip-weights", action="store_true", help="Skip dumping static weights (only dump KV + activations)")
    args = parser.parse_args()

    torch_dtype = {"fp32": torch.float32, "fp16": torch.float16, "bf16": torch.bfloat16}[args.dtype]
    out_dir = Path("data/dumps")
    out_dir.mkdir(parents=True, exist_ok=True)
    bin_path = out_dir / f"{args.name}.bin"
    json_path = out_dir / f"{args.name}.json"

    print(f"Loading {args.model} in {args.dtype}...")
    tokenizer = AutoTokenizer.from_pretrained(args.model)
    model = AutoModelForCausalLM.from_pretrained(
        args.model,
        torch_dtype=torch_dtype,
        device_map="auto"
    )
    model.eval()

    collector = DumpCollector(bin_path)

    # --- 1. COLLECT WEIGHTS ---
    if not args.skip_weights:
        print("Dumping model weights...")
        for name, param in model.named_parameters():
            collector.add_tensor(param, tag=name, kind="weight")

    # --- 2. REGISTER HOOKS FOR ACTIVATIONS ---
    # We capture the hidden states exiting each transformer decoder layer during the final token step
    captured_activations = {}
    hooks = []

    def make_hook(layer_name):
        def hook_fn(module, inputs, output):
            # Decoder layers usually return a tuple where output[0] is the hidden_states tensor
            hidden_states = output[0] if isinstance(output, tuple) else output
            # Overwrite so we keep the snapshot from the final forward pass
            captured_activations[layer_name] = hidden_states.detach().cpu()
        return hook_fn

    for name, module in model.named_modules():
        # Targets standard HuggingFace transformer blocks (e.g., model.layers.0, transformer.h.0)
        if name.endswith(tuple(f".layers.{i}" for i in range(200))) or name.endswith(tuple(f".h.{i}" for i in range(200))):
            hooks.append(module.register_forward_hook(make_hook(f"{name}.output")))

    # --- 3. RUN INFERENCE TO POPULATE KV CACHE & ACTIVATIONS ---
    print(f"Running inference ({args.max_new_tokens} generated tokens)...")
    inputs = tokenizer(args.prompt, return_tensors="pt").to(model.device)
    with torch.no_grad():
        outputs = model.generate(
            **inputs,
            max_new_tokens=args.max_new_tokens,
            use_cache=True,
            return_dict_in_generate=True
        )

    for h in hooks:
        h.remove()

    # Dump captured activations
    print("Dumping activations...")
    for tag, act_tensor in captured_activations.items():
        collector.add_tensor(act_tensor, tag=tag, kind="activation")

    # --- 4. COLLECT KV CACHE ---
    print("Dumping KV cache...")
    # Newer transformers renamed past_key_values -> cache on the generate output
    past_kv = getattr(outputs, "cache", None)
    if past_kv is None:
        past_kv = getattr(outputs, "past_key_values", None)

    if past_kv is not None:
        if hasattr(past_kv, "layers"):
            # Newest transformers: Cache object holding per-layer objects with .keys / .values
            kv_pairs = [(layer.keys, layer.values) for layer in past_kv.layers]
        elif hasattr(past_kv, "key_cache") and hasattr(past_kv, "value_cache"):
            # Older DynamicCache
            kv_pairs = list(zip(past_kv.key_cache, past_kv.value_cache))
        else:
            # Legacy tuple-of-tuples; take only the first two entries per layer
            kv_pairs = [(entry[0], entry[1]) for entry in past_kv]

        for layer_idx, (k_tensor, v_tensor) in enumerate(kv_pairs):
            collector.add_tensor(k_tensor, tag=f"layers.{layer_idx}.attn.k_cache", kind="kv")
            collector.add_tensor(v_tensor, tag=f"layers.{layer_idx}.attn.v_cache", kind="kv")
    else:
        print("Warning: no KV cache found on generate output; skipping.")

    total_bytes = collector.finalize()

    # --- 5. WRITE SIDECAR JSON ---
    sidecar = {
        "source": f"collect_llm_dumps.py v0.1, torch {torch.__version__}, transformers {transformers.__version__}",
        "model": args.model,
        "prompt": args.prompt,
        "seq_length": int(outputs.sequences.shape[1]),
        "dump_point": f"post_generate_{args.max_new_tokens}_tokens",
        "regions": collector.regions,
    }

    with open(json_path, "w") as f:
        json.dump(sidecar, f, indent=2)

    print(f"Done! Wrote {total_bytes:,} bytes ({len(collector.regions)} regions) to {bin_path}")

if __name__ == "__main__":
    main()