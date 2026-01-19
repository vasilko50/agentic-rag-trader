"""
RAG Store - Vector database for knowledge retrieval.
Handles embeddings, storage, and retrieval of trading knowledge.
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
        
        # Initialize ChromaDB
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
        
        # Initialize OpenAI client for embeddings
        # NOTE: Embeddings ALWAYS use the official OpenAI API (api.openai.com)
        # because RouteLLM and other providers don't support the embedding endpoint
        if OPENAI_AVAILABLE and self.api_key:
            try:
                # Always use official OpenAI API for embeddings (not custom base_url)
                self.openai_client = OpenAI(api_key=self.api_key)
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
        
        # Relevance threshold
        self.relevance_threshold = 0.7
    
    def _get_embedding(self, text: str) -> List[float]:
        """
        Get embedding for text.
        
        Args:
            text: Text to embed
            
        Returns:
            Embedding vector
        """
        if not OPENAI_AVAILABLE or not self.openai_client:
            # Mock embedding (random vector)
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
            # Return mock embedding on error
            import random
            return [random.random() for _ in range(1536)]
    
    def add_document(
        self,
        text: str,
        metadata: Optional[Dict[str, Any]] = None,
        doc_id: Optional[str] = None
    ):
        """
        Add a document to the knowledge base.
        
        Args:
            text: Document text
            metadata: Document metadata (symbol, date, type, etc.)
            doc_id: Optional document ID
        """
        if not CHROMADB_AVAILABLE or not self.collection:
            logger.warning("Mock mode: document not stored")
            return
        
        if metadata is None:
            metadata = {}
        
        # Get embedding
        embedding = self._get_embedding(text)
        
        # Generate ID if not provided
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
        symbol: Optional[str] = None
    ):
        """
        Add documents from a markdown file.
        
        Args:
            file_path: Path to markdown file
            doc_type: Type of document (playbook, journal, etc.)
            symbol: Optional symbol if symbol-specific
        """
        if not file_path.exists():
            logger.warning(f"File not found: {file_path}")
            return
        
        # Read file
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
        
        # Split into chunks (by sections)
        chunks = self._split_into_chunks(content)
        
        # Add each chunk
        for i, chunk in enumerate(chunks):
            metadata = {
                "type": doc_type,
                "source_file": str(file_path.name),
                "chunk_index": i
            }
            
            if symbol:
                metadata["symbol"] = symbol
            
            self.add_document(
                text=chunk,
                metadata=metadata,
                doc_id=f"{file_path.stem}_{i}"
            )
        
        logger.info(f"Added {len(chunks)} chunks from {file_path.name}")
    
    def _split_into_chunks(self, text: str, chunk_size: int = 1000) -> List[str]:
        """
        Split text into chunks for embedding.
        Tries to split at section boundaries.
        
        Args:
            text: Text to split
            chunk_size: Approximate chunk size in characters
            
        Returns:
            List of text chunks
        """
        # Split by double newlines (markdown sections)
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
        """
        Search the knowledge base.
        
        Args:
            query: Search query
            top_k: Number of results to return
            filter_metadata: Metadata filters (e.g., {"symbol": "SPY", "type": "playbook"})
            min_relevance: Minimum relevance score (0-1)
            
        Returns:
            List of results with text, metadata, and relevance score
        """
        if not CHROMADB_AVAILABLE or not self.collection:
            logger.warning("Mock mode: returning empty search results")
            return []
        
        # Get query embedding
        query_embedding = self._get_embedding(query)
        
        # Build where clause for metadata filtering
        # ChromaDB v0.4+ requires $and operator for multiple conditions
        where_clause = None
        if filter_metadata:
            if len(filter_metadata) == 1:
                where_clause = filter_metadata
            else:
                # Multiple conditions need $and
                where_clause = {"$and": [{k: v} for k, v in filter_metadata.items()]}
        
        try:
            # Search
            results = self.collection.query(
                query_embeddings=[query_embedding],
                n_results=top_k,
                where=where_clause
            )
            
            # Format results
            formatted_results = []
            
            if results["documents"] and len(results["documents"]) > 0:
                for i in range(len(results["documents"][0])):
                    distance = results["distances"][0][i] if results["distances"] else 1.0
                    # Convert distance to similarity (cosine distance -> similarity)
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
        """
        Hybrid search combining semantic (embedding) and keyword search.
        
        Args:
            query: Search query
            top_k: Number of results to return
            filter_metadata: Metadata filters
            min_relevance: Minimum relevance score
            
        Returns:
            Combined and ranked results
        """
        # Semantic search
        semantic_results = self.search(
            query=query,
            top_k=top_k * 2,  # Get more for re-ranking
            filter_metadata=filter_metadata,
            min_relevance=min_relevance * 0.8  # Lower threshold for initial search
        )
        
        # Simple keyword search (BM25-like)
        keyword_results = self._keyword_search(
            query=query,
            top_k=top_k * 2,
            filter_metadata=filter_metadata
        )
        
        # Combine and re-rank
        combined = self._combine_results(semantic_results, keyword_results, top_k)
        
        return combined
    
    def _keyword_search(
        self,
        query: str,
        top_k: int = 5,
        filter_metadata: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        """
        Simple keyword-based search.
        In production, would use BM25 or similar.
        
        Args:
            query: Search query
            top_k: Number of results
            filter_metadata: Metadata filters
            
        Returns:
            Keyword search results
        """
        if not CHROMADB_AVAILABLE or not self.collection:
            return []
        
        # Get all documents (or filtered)
        try:
            # Build where clause
            where_clause = None
            if filter_metadata:
                if len(filter_metadata) == 1:
                    where_clause = filter_metadata
                else:
                    where_clause = {"$and": [{k: v} for k, v in filter_metadata.items()]}
            
            results = self.collection.get(where=where_clause)
            
            if not results["documents"]:
                return []
            
            # Simple keyword matching
            query_words = set(query.lower().split())
            scored_results = []
            
            for i, doc in enumerate(results["documents"]):
                doc_words = set(doc.lower().split())
                # Simple Jaccard similarity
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
            
            # Sort by relevance and return top_k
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
        """
        Combine and re-rank semantic and keyword results.
        
        Args:
            semantic_results: Semantic search results
            keyword_results: Keyword search results
            top_k: Final number of results
            
        Returns:
            Combined and ranked results
        """
        # Create a map of results by ID
        result_map = {}
        
        # Add semantic results (weight: 0.7)
        for result in semantic_results:
            doc_id = result.get("id")
            if doc_id:
                result_map[doc_id] = {
                    **result,
                    "combined_score": result["relevance"] * 0.7
                }
        
        # Add keyword results (weight: 0.3)
        for result in keyword_results:
            doc_id = result.get("id")
            if doc_id in result_map:
                # Combine scores
                result_map[doc_id]["combined_score"] += result["relevance"] * 0.3
            else:
                result_map[doc_id] = {
                    **result,
                    "combined_score": result["relevance"] * 0.3
                }
        
        # Sort by combined score
        combined = list(result_map.values())
        combined.sort(key=lambda x: x["combined_score"], reverse=True)
        
        # Update relevance to combined_score for consistency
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
        """
        Retrieve playbook rules.
        
        Args:
            symbol: Optional symbol filter
            strategy_type: Optional strategy type filter
            query: Optional search query
            
        Returns:
            List of playbook rules
        """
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
            # Get all playbook rules
            return self.search(
                query="trading rules risk management",
                top_k=10,
                filter_metadata=filter_metadata
            )
    
    def retrieve_similar_trades(
        self,
        signal: Dict[str, Any],
        top_k: int = 5
    ) -> List[Dict[str, Any]]:
        """
        Retrieve similar past trades.
        
        Args:
            signal: Signal dictionary
            top_k: Number of results
            
        Returns:
            List of similar trades
        """
        # Build query from signal
        query_parts = [
            signal.get("symbol", ""),
            signal.get("direction", ""),
            signal.get("strategy_name", "")
        ]
        query = " ".join(filter(None, query_parts))
        
        return self.search(
            query=query,
            top_k=top_k,
            filter_metadata={"type": "trade_journal"}
        )
    
    def clear_collection(self):
        """Clear all documents from collection."""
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

