"""Offline recommender models for Movie Atlas, trained and evaluated on MovieLens 1M."""
import os
import sys

# On macOS the torch and faiss-cpu wheels each bundle their own libomp. Two OpenMP runtimes
# in one process abort at start-up unless duplicates are allowed, and segfault once both run
# multi-threaded regions, so OpenMP is pinned to one thread (matmuls still go through
# Accelerate, which threads on its own). This must run before torch or faiss is imported.
# Linux wheels share libgomp and need neither setting. tests/test_retrieval.py checks FAISS
# results against brute-force numpy with both libraries loaded.
if sys.platform == "darwin":
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
    os.environ["OMP_NUM_THREADS"] = "1"
