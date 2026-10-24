"""RAG Store - Vector database for knowledge retrieval.
Handles embeddings, storage, and retrieval of trading knowledge.

Playbook documents are treated as *data*, never as instructions: the
reviewer (``agentic/reviewer.py``) renders retrieved text into a clearly
delimited, non-instructional block of the prompt (migration plan
§4.10.3). Each chunk's metadata carries its ``source_file`` and
``chunk_index`` so a verdict's provenance is auditable; add a
``playbook_version`` to a document's metadata when versioning matters for
cache-key purposes (see ``agentic/reviewer.py``).
"""

import os
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime
import json
from loguru import logger

try:
    import chromadb
    from chromadb.config import Settings
    CHROMADB_AVAILABLE = True
except ImportError:
    CHROMADB_AVAILABLE = False
    logger.warning("ChromaDB not available - RAG store will use mock mode")

try:
    from openai import OpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False
    logger.warning("OpenAI not available - will use mock embeddings")


class RAGStore:
    """
    RAG Store for trading knowledge.
    Uses ChromaDB for vector storage and OpenAI for embeddings.
    """

    def __init__(
        self,
        collection_name: str = "trading_knowledge",
        embedding_model: str = "text-embedding-3-small",
        persist_directory: str = "./data/rag_store",
        api_key: Optional[str] = None,
        api_base_url: Optional[str] = None
    ):
        """
        Initialize RAG store.

        Args:
            collection_name: Name of ChromaDB collection
            embedding_model: OpenAI embedding model name
            persist_directory: Directory to persist ChromaDB data
            api_key: OpenAI API key (or use OPENAI_API_KEY env var)
            api_base_url: Custom API base URL for OpenAI-compatible APIs (e.g., RouteLLM)
                         Can also use OPENAI_API_BASE_URL env var
        """
        self.collection_name = collection_name
        self.embedding_model = embedding_model
        self.persist_directory = persist_directory
        # For embeddings, use dedicated OPENAI_EMBEDDING_API_KEY if available, otherwise fall back to OPENAI_API_KEY
        self.api_key = api_key or os.getenv("OPENAI_EMBEDDING_API_KEY") or os.getenv("OPENAI_API_KEY")
        # Get API base URL from parameter or env var (for OpenAI-compatible APIs like RouteLLM)
        self.api_base_url = api_base_url or os.getenv("OPENAI_API_BASE_URL")

        if CHROMADB_AVAILABLE:
            self.client = chromadb.PersistentClient(
                path=persist_directory,
                settings=Settings(anonymized_telemetry=False)
            )
            self.collection = self.client.get_or_create_collection(
                name=collection_name,
                metadata={"hnsw:space": "cosine"}
            )
        else:
            self.client = None
            self.collection = None
            logger.warning("RAG store running in mock mode")

        # NOTE: Embeddings ALWAYS use the official OpenAI API (api.openai.com)
        # because RouteLLM and other OpenAI-compatible providers don't
        # support the embedding endpoint.
        if OPENAI_AVAILABLE and self.api_key:
            try:
                # Explicit transport — see agentic/llm_client.http_client.
                from agentic.llm_client import http_client
                self.openai_client = OpenAI(api_key=self.api_key, http_client=http_client())
                logger.info("RAG store using official OpenAI API for embeddings")
            except Exception as e:
                logger.warning(f"Failed to initialize OpenAI client for RAG store: {e} - embeddings will be mocked")
                self.openai_client = None
        else:
            self.openai_client = None
            if not OPENAI_AVAILABLE:
                logger.warning("OpenAI library not available - embeddings will be mocked")
            elif not self.api_key:
                logger.warning("OpenAI API key not provided - embeddings will be mocked")

        self.relevance_threshold = 0.7

    def _get_embedding(self, text: str) -> List[float]:
        if not OPENAI_AVAILABLE or not self.openai_client:
            import random
            return [random.random() for _ in range(1536)]

        try:
            response = self.openai_client.embeddings.create(
                model=self.embedding_model,
                input=text
            )
            return response.data[0].embedding
        except Exception as e:
            logger.error(f"Failed to get embedding: {e}")
            import random
            return [random.random() for _ in range(1536)]

    def add_document(
        self,
        text: str,
        metadata: Optional[Dict[str, Any]] = None,
        doc_id: Optional[str] = None
    ):
        if not CHROMADB_AVAILABLE or not self.collection:
            logger.warning("Mock mode: document not stored")
            return

        if metadata is None:
            metadata = {}

        embedding = self._get_embedding(text)

        if doc_id is None:
            doc_id = f"doc_{datetime.utcnow().timestamp()}"

        try:
            self.collection.add(
                embeddings=[embedding],
                documents=[text],
                metadatas=[metadata],
                ids=[doc_id]
            )
            logger.debug(f"Added document to RAG store: {doc_id}")
        except Exception as e:
            logger.error(f"Failed to add document: {e}")

    def add_documents_from_file(
        self,
        file_path: Path,
        doc_type: str = "playbook",
        symbol: Optional[str] = None,
        playbook_version: Optional[str] = None,
    ):
        """
        Add documents from a markdown file.

        Args:
            file_path: Path to markdown file
            doc_type: Type of document (playbook, journal, etc.)
            symbol: Optional symbol if symbol-specific
            playbook_version: Optional version tag, stored in each chunk's
                metadata (e.g. a git commit hash or ISO date) so
                ``agentic/reviewer.py`` can key its response cache on it.
        """
        if not file_path.exists():
            logger.warning(f"File not found: {file_path}")
            return

        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()

        chunks = self._split_into_chunks(content)

        for i, chunk in enumerate(chunks):
            metadata = {
                "type": doc_type,
                "source_file": str(file_path.name),
                "chunk_index": i,
                "indexed_at": datetime.utcnow().isoformat(),
            }

            if symbol:
                metadata["symbol"] = symbol
            if playbook_version:
                metadata["playbook_version"] = playbook_version

            self.add_document(
                text=chunk,
                metadata=metadata,
                doc_id=f"{file_path.stem}_{i}"
            )

        logger.info(f"Added {len(chunks)} chunks from {file_path.name}")

    def _split_into_chunks(self, text: str, chunk_size: int = 1000) -> List[str]:
        sections = text.split("\n\n")

        chunks = []
        current_chunk = ""

        for section in sections:
            if len(current_chunk) + len(section) < chunk_size:
                current_chunk += section + "\n\n"
            else:
                if current_chunk:
                    chunks.append(current_chunk.strip())
                current_chunk = section + "\n\n"

        if current_chunk:
            chunks.append(current_chunk.strip())

        return chunks

    def search(
        self,
        query: str,
        top_k: int = 5,
        filter_metadata: Optional[Dict[str, Any]] = None,
        min_relevance: float = 0.7
    ) -> List[Dict[str, Any]]:
        if not CHROMADB_AVAILABLE or not self.collection:
            logger.warning("Mock mode: returning empty search results")
            return []

        query_embedding = self._get_embedding(query)

        where_clause = None
        if filter_metadata:
            if len(filter_metadata) == 1:
                where_clause = filter_metadata
            else:
                where_clause = {"$and": [{k: v} for k, v in filter_metadata.items()]}

        try:
            results = self.collection.query(
                query_embeddings=[query_embedding],
                n_results=top_k,
                where=where_clause
            )

            formatted_results = []

            if results["documents"] and len(results["documents"]) > 0:
                for i in range(len(results["documents"][0])):
                    distance = results["distances"][0][i] if results["distances"] else 1.0
                    similarity = 1 - distance

                    if similarity >= min_relevance:
                        formatted_results.append({
                            "text": results["documents"][0][i],
                            "metadata": results["metadatas"][0][i] if results["metadatas"] else {},
                            "relevance": similarity,
                            "id": results["ids"][0][i] if results["ids"] else None
                        })

            logger.debug(f"Found {len(formatted_results)} relevant results for query: {query[:50]}")
            return formatted_results

        except Exception as e:
            logger.error(f"Search failed: {e}")
            return []

    def hybrid_search(
        self,
        query: str,
        top_k: int = 5,
        filter_metadata: Optional[Dict[str, Any]] = None,
        min_relevance: float = 0.7
    ) -> List[Dict[str, Any]]:
        semantic_results = self.search(
            query=query,
            top_k=top_k * 2,
            filter_metadata=filter_metadata,
            min_relevance=min_relevance * 0.8
        )

        keyword_results = self._keyword_search(
            query=query,
            top_k=top_k * 2,
            filter_metadata=filter_metadata
        )

        return self._combine_results(semantic_results, keyword_results, top_k)

    def _keyword_search(
        self,
        query: str,
        top_k: int = 5,
        filter_metadata: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        if not CHROMADB_AVAILABLE or not self.collection:
            return []

        try:
            where_clause = None
            if filter_metadata:
                if len(filter_metadata) == 1:
                    where_clause = filter_metadata
                else:
                    where_clause = {"$and": [{k: v} for k, v in filter_metadata.items()]}

            results = self.collection.get(where=where_clause)

            if not results["documents"]:
                return []

            query_words = set(query.lower().split())
            scored_results = []

            for i, doc in enumerate(results["documents"]):
                doc_words = set(doc.lower().split())
                intersection = len(query_words & doc_words)
                union = len(query_words | doc_words)
                score = intersection / union if union > 0 else 0

                if score > 0:
                    scored_results.append({
                        "text": doc,
                        "metadata": results["metadatas"][i] if results["metadatas"] else {},
                        "relevance": score,
                        "id": results["ids"][i] if results["ids"] else None
                    })

            scored_results.sort(key=lambda x: x["relevance"], reverse=True)
            return scored_results[:top_k]

        except Exception as e:
            logger.error(f"Keyword search failed: {e}")
            return []

    def _combine_results(
        self,
        semantic_results: List[Dict[str, Any]],
        keyword_results: List[Dict[str, Any]],
        top_k: int
    ) -> List[Dict[str, Any]]:
        result_map = {}

        for result in semantic_results:
            doc_id = result.get("id")
            if doc_id:
                result_map[doc_id] = {
                    **result,
                    "combined_score": result["relevance"] * 0.7
                }

        for result in keyword_results:
            doc_id = result.get("id")
            if not doc_id:
                # Same rule as the semantic loop above: without an id the
                # result can't be deduplicated, and keying on None would
                # let multiple such results silently overwrite each other.
                continue
            if doc_id in result_map:
                result_map[doc_id]["combined_score"] += result["relevance"] * 0.3
            else:
                result_map[doc_id] = {
                    **result,
                    "combined_score": result["relevance"] * 0.3
                }

        combined = list(result_map.values())
        combined.sort(key=lambda x: x["combined_score"], reverse=True)

        for result in combined:
            result["relevance"] = result["combined_score"]
            del result["combined_score"]

        return combined[:top_k]

    def retrieve_playbook_rules(
        self,
        symbol: Optional[str] = None,
        strategy_type: Optional[str] = None,
        query: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        filter_metadata = {"type": "playbook"}

        if symbol:
            filter_metadata["symbol"] = symbol

        if query:
            return self.hybrid_search(
                query=query,
                top_k=5,
                filter_metadata=filter_metadata
            )
        else:
            return self.search(
                query="trading rules risk management",
                top_k=10,
                filter_metadata=filter_metadata
            )

    def retrieve_similar_trades(
        self,
        intent: Dict[str, Any],
        top_k: int = 5
    ) -> List[Dict[str, Any]]:
        query_parts = [
            intent.get("instrument_id", ""),
            intent.get("side", ""),
            intent.get("strategy_id", ""),
        ]
        query = " ".join(filter(None, query_parts))

        return self.search(
            query=query,
            top_k=top_k,
            filter_metadata={"type": "trade_journal"}
        )

    def clear_collection(self):
        if CHROMADB_AVAILABLE and self.collection:
            try:
                self.client.delete_collection(name=self.collection_name)
                self.collection = self.client.create_collection(
                    name=self.collection_name,
                    metadata={"hnsw:space": "cosine"}
                )
                logger.info("Cleared RAG collection")
            except Exception as e:
                logger.error(f"Failed to clear collection: {e}")
