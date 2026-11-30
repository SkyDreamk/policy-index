# Minimal Kaggle GPU embedding kernel for the policy-index v2.0.3 DB rebuild.
# Input: a JSONL file with one line per chunk: {"doc_id": int, "seq": int, "emb_in": str}.
# The input is fetched from a raw GitHub URL (set INPUT_URL below).
# Output: /kaggle/working/v203-vectors.npz with arrays doc_id, seq, vectors (float32, L2-normalized, bge-m3),
# plus /kaggle/working/v203-manifest.json with counts.
# Model: BAAI/bge-m3 via sentence-transformers, same as the round-2 library embedding.
import json
import subprocess
import sys
import time
import urllib.request

INPUT_URLS = [
    "https://raw.githubusercontent.com/SkyDreamk/policy-index/main/kaggle-embed-input-v203-aa.jsonl",
    "https://raw.githubusercontent.com/SkyDreamk/policy-index/main/kaggle-embed-input-v203-ab.jsonl",
    "https://raw.githubusercontent.com/SkyDreamk/policy-index/main/kaggle-embed-input-v203-ac.jsonl",
    "https://raw.githubusercontent.com/SkyDreamk/policy-index/main/kaggle-embed-input-v203-ad.jsonl",
    "https://raw.githubusercontent.com/SkyDreamk/policy-index/main/kaggle-embed-input-v203-ae.jsonl",
    "https://raw.githubusercontent.com/SkyDreamk/policy-index/main/kaggle-embed-input-v203-af.jsonl",
]
OUT_NPZ = "/kaggle/working/v203-vectors.npz"
OUT_MANIFEST = "/kaggle/working/v203-manifest.json"
MODEL_NAME = "BAAI/bge-m3"
EMBED_BATCH = 128


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main():
    t0 = time.time()
    try:
        import sentence_transformers  # noqa: F401
        log("deps already installed")
    except ImportError:
        log("pip installing sentence-transformers ...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "sentence-transformers"])
        log("deps installed")

    import numpy as np
    from sentence_transformers import SentenceTransformer

    log(f"downloading {len(INPUT_URLS)} input parts ...")
    raw = b""
    for url in INPUT_URLS:
        req = urllib.request.Request(url, headers={"User-Agent": "policy-index-rebuild/1.0"})
        with urllib.request.urlopen(req, timeout=120) as r:
            part = r.read()
        log(f"  {url.split('/')[-1]}: {len(part)} bytes")
        raw += part
    log(f"downloaded {len(raw)} bytes total")
    rows = []
    for line in raw.decode("utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        rows.append(json.loads(line))
    log(f"input rows: {len(rows)}")
    texts = [r["emb_in"] for r in rows]
    doc_ids = np.array([r["doc_id"] for r in rows], dtype=np.int64)
    seqs = np.array([r["seq"] for r in rows], dtype=np.int64)

    import torch
    device = "cuda" if torch.cuda.is_available() else "cpu"
    log(f"device: {device} (cuda available: {torch.cuda.is_available()})")
    if torch.cuda.is_available():
        log(f"GPU: {torch.cuda.get_device_name(0)}")
    model = SentenceTransformer(MODEL_NAME, device=device)
    log(f"model loaded: {MODEL_NAME}")
    t1 = time.time()
    vecs = model.encode(texts, batch_size=EMBED_BATCH,
                        normalize_embeddings=True, show_progress_bar=True,
                        convert_to_numpy=True).astype("float32")
    log(f"embedded {len(texts)} chunks in {time.time() - t1:.0f}s "
        f"({len(texts) / max(time.time() - t1, 1):.1f} chunks/s)")
    assert vecs.shape == (len(texts), 1024), f"unexpected shape {vecs.shape}"
    np.savez_compressed(OUT_NPZ, doc_id=doc_ids, seq=seqs, vectors=vecs)
    manifest = {
        "rows": len(rows),
        "dim": int(vecs.shape[1]),
        "model": MODEL_NAME,
        "doc_ids": sorted(set(int(x) for x in doc_ids)),
        "elapsed_s": round(time.time() - t0, 1),
    }
    with open(OUT_MANIFEST, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    log(f"wrote {OUT_NPZ} and {OUT_MANIFEST} (total {time.time() - t0:.0f}s)")


if __name__ == "__main__":
    main()
