"""
Initialize RAG store with playbook documents.
Run this once to populate the knowledge base.
"""

import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from agentic_rag.rag_store import RAGStore
from loguru import logger


def main():
    """Initialize RAG store with playbooks."""
    print("="*60)
    print("INITIALIZING RAG STORE")
    print("="*60)
    
    # Create RAG store
    rag_store = RAGStore(
        collection_name="trading_knowledge",
        embedding_model="text-embedding-3-small",
        persist_directory="./data/rag_store"
    )
    
    # Clear existing collection (optional - comment out to keep existing data)
    # rag_store.clear_collection()
    
    # Playbook directory
    playbook_dir = Path("playbooks")
    
    if not playbook_dir.exists():
        print(f"Error: Playbook directory not found: {playbook_dir}")
        return
    
    # Load all markdown files from playbooks directory
    playbook_files = list(playbook_dir.glob("*.md"))
    
    if not playbook_files:
        print(f"No playbook files found in {playbook_dir}")
        return
    
    print(f"\nFound {len(playbook_files)} playbook files:")
    for file in playbook_files:
        print(f"  - {file.name}")
    
    # Add each playbook file
    print("\nLoading playbooks into RAG store...")
    for file in playbook_files:
        print(f"\nProcessing {file.name}...")
        rag_store.add_documents_from_file(
            file_path=file,
            doc_type="playbook"
        )
    
    # Test retrieval
    print("\n" + "="*60)
    print("TESTING RAG RETRIEVAL")
    print("="*60)
    
    # Test 1: General risk management query
    print("\nTest 1: Risk management query")
    results = rag_store.search(
        query="What are the risk management rules for position sizing?",
        top_k=3
    )
    for i, result in enumerate(results, 1):
        print(f"\n  Result {i} (relevance: {result['relevance']:.3f}):")
        print(f"  {result['text'][:200]}...")
    
    # Test 2: Symbol-specific query
    print("\n\nTest 2: SPY-specific rules")
    results = rag_store.search(
        query="What are the trading rules for SPY?",
        top_k=3,
        filter_metadata={"symbol": "SPY"}
    )
    for i, result in enumerate(results, 1):
        print(f"\n  Result {i} (relevance: {result['relevance']:.3f}):")
        print(f"  {result['text'][:200]}...")
    
    # Test 3: Hybrid search
    print("\n\nTest 3: Hybrid search for mean reversion")
    results = rag_store.hybrid_search(
        query="mean reversion strategy rules",
        top_k=3
    )
    for i, result in enumerate(results, 1):
        print(f"\n  Result {i} (relevance: {result['relevance']:.3f}):")
        print(f"  {result['text'][:200]}...")
    
    print("\n" + "="*60)
    print("RAG STORE INITIALIZATION COMPLETE")
    print("="*60)
    print(f"\nKnowledge base ready with {len(playbook_files)} playbook files.")
    print("You can now use the RAG store in the agent layer.")


if __name__ == "__main__":
    main()

