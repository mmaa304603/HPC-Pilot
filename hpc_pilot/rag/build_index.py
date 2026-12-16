from hpc_pilot.rag.embeddings import build_vector_database


def main(): # build the local knowledge base
    
    print("=" * 50)
    print("DOCUMENT KNOWLEDGE BASE BUILDER")
    print("=" * 50)

    collection = build_vector_database()

    print("\n" + "=" * 50)
    print("KNOWLEDGE BASE BUILD COMPLETE")
    print("=" * 50)

    print(f"Total document chunks: {collection.count()}")
    print("Database location: hpc_pilot/rag/data/vector_db/")
    print("Your RAG pipeline is ready!")


if __name__ == "__main__":
    main()
