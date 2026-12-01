"""作用：在维护者本机环境中校验、导入并发布政策，不开放客户上传或发布接口。"""

import argparse
from pathlib import Path

from support_agent.core.config import get_settings
from support_agent.knowledge.embeddings import cached_embedder
from support_agent.knowledge.ingestion import DEFAULT_POLICY, import_bundle, load_bundle
from support_agent.repositories.database import create_factory


def main():
    """功能：执行政策导入命令。输入：目录、模式及维护者标识参数。输出：无密钥摘要回执。"""
    parser = argparse.ArgumentParser(description="Validate/import an immutable local policy bundle")
    parser.add_argument("--path", type=Path, default=DEFAULT_POLICY)
    parser.add_argument("--mode", choices=("lexical", "hybrid"))
    parser.add_argument("--actor", default="local-maintainer")
    arguments = parser.parse_args()
    settings = get_settings()
    bundle = load_bundle(arguments.path)
    mode = arguments.mode or settings.rag_mode
    embedder = (
        cached_embedder(settings.rag_model, settings.rag_cache_dir) if mode == "hybrid" else None
    )
    factory = create_factory(settings)
    try:
        result = import_bundle(factory, bundle, mode=mode, actor=arguments.actor, embedder=embedder)
        print(f"Policy activated: {result['policy_hash']}; mode={mode}; index={result['index_id']}")
    finally:
        factory.kw["bind"].dispose()


if __name__ == "__main__":
    main()
