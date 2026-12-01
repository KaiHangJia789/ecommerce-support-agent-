"""作用：使用本地 CPU 模型产生真实语义向量，并以模型制品摘要隔离索引。"""

import hashlib
from functools import lru_cache
from pathlib import Path

SUPPORTED_MODELS = (
    "BAAI/bge-small-zh-v1.5",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
)


class LocalEmbedder:
    """作用：封装锁文件固定版本的 FastEmbed；没有伪向量或隐式关键词降级。"""

    def __init__(self, model, cache_dir):
        """功能：加载 CPU 模型并绑定实际制品。输入：受支持模型、缓存目录。输出：实例。"""
        if model not in SUPPORTED_MODELS:
            raise ValueError("embedding_model_not_supported")
        from fastembed import TextEmbedding

        self.engine = TextEmbedding(
            model_name=model,
            cache_dir=str(cache_dir),
            threads=2,
            providers=["CPUExecutionProvider"],
        )
        model_dir = Path(self.engine.model._model_dir)
        checksum = hashlib.sha256()
        artifacts = sorted(
            item
            for item in model_dir.rglob("*")
            if item.is_file() and item.suffix in (".onnx", ".json", ".txt")
        )
        if not artifacts or not any(item.suffix == ".onnx" for item in artifacts):
            raise ValueError("embedding_artifact_missing")
        for artifact in artifacts:
            checksum.update(artifact.relative_to(model_dir).as_posix().encode())
            with artifact.open("rb") as stream:
                while block := stream.read(1024 * 1024):
                    checksum.update(block)
        self.identity = f"{model}:{checksum.hexdigest()}"

    def embed(self, texts):
        """功能：批量生成本地向量。输入：字符串列表。输出：归一化浮点向量列表。"""
        return [vector.tolist() for vector in self.engine.embed(texts)]


@lru_cache(maxsize=2)
def cached_embedder(model, cache_dir):
    """功能：每进程复用模型会话。输入：模型与目录。输出：本地向量器。"""
    return LocalEmbedder(model, cache_dir)


def get_embedder(settings):
    """功能：按显式模式选择依赖。输入：Settings。输出：真实向量器或 lexical 的 None。"""
    return (
        cached_embedder(settings.rag_model, settings.rag_cache_dir)
        if settings.rag_mode == "hybrid"
        else None
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Prepare a real local embedding model")
    parser.add_argument("--model", default=SUPPORTED_MODELS[0], choices=SUPPORTED_MODELS)
    parser.add_argument("--cache-dir", default="runtime/models")
    arguments = parser.parse_args()
    prepared = cached_embedder(arguments.model, arguments.cache_dir)
    print(f"Model ready: {prepared.identity}; dimension={len(prepared.embed(['测试'])[0])}")
