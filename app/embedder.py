"""Embedding provider. Only talks to a local Ollama server.

To swap the model, implement a class with `embed(texts) -> list[list[float]]`
and `check() -> (ok, message)`, then register it in `get_embedder`.
"""
import json
import urllib.error
import urllib.request

from . import config, db

# Never route local embedding calls through any HTTP proxy.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class EmbeddingError(RuntimeError):
    pass


class OllamaEmbedder:
    def __init__(self, base_url: str, model: str, batch: int = 16):
        self.base_url = base_url
        self.model = model
        self.batch = batch

    def _post(self, path: str, payload: dict, timeout: int = 300) -> dict:
        req = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with _opener.open(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:300]
            raise EmbeddingError(f"Ollama HTTP {e.code}: {body}") from e
        except (urllib.error.URLError, OSError) as e:
            raise EmbeddingError(
                f"无法连接本机 Ollama ({self.base_url})：{e}。请先运行 `ollama serve`。"
            ) from e

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch):
            part = texts[i:i + self.batch]
            try:
                res = self._post("/api/embed", {"model": self.model, "input": part})
                vecs = res["embeddings"]
            except EmbeddingError as e:
                if "HTTP 404" in str(e) and "not found" not in str(e).lower():
                    # older Ollama: single-prompt endpoint
                    vecs = [self._post("/api/embeddings", {"model": self.model, "prompt": t})["embedding"]
                            for t in part]
                else:
                    raise
            if len(vecs) != len(part):
                raise EmbeddingError("Ollama 返回的向量数量与输入不符")
            out.extend(vecs)
        return out

    def check(self) -> tuple[bool, str]:
        try:
            req = urllib.request.Request(self.base_url + "/api/tags")
            with _opener.open(req, timeout=5) as r:
                names = [m.get("name", "") for m in json.loads(r.read()).get("models", [])]
        except Exception as e:  # noqa: BLE001
            return False, f"Ollama 未运行或无法连接：{e}"
        if not any(n == self.model or n.split(":")[0] == self.model for n in names):
            return False, f"Ollama 已运行，但未拉取模型 {self.model}（运行 `ollama pull {self.model}`）"
        return True, "ok"


_embedder = None


def effective_model() -> str:
    """Embedding model in force: page setting > POLICY_INDEX_EMBED_MODEL > code default."""
    return db.get_setting("embed_model") or config.EMBED_MODEL


def reset_embedder() -> None:
    """Drop the singleton; the next get_embedder() is built from the current setting."""
    global _embedder
    _embedder = None


def get_embedder():
    global _embedder
    if _embedder is None:
        if config.EMBED_PROVIDER != "ollama":
            raise EmbeddingError(f"不支持的 embedding 提供方: {config.EMBED_PROVIDER}")
        _embedder = OllamaEmbedder(config.OLLAMA_URL, effective_model(), config.EMBED_BATCH)
    return _embedder
