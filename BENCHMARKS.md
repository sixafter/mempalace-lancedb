# Benchmarks

`mempalace-lancedb` compared with MemPalace's default Chroma backend. Both backends were driven through MemPalace's own backend interface with the same data and the same calls.

## Summary

At 1,000,000 drawers:

| Operation | Chroma | LanceDB | Result |
|---|---:|---:|---|
| Bulk load | 513.8 s | 48.4 s | LanceDB 10.6x faster |
| Keyword search | 677 ms | 11.2 ms | LanceDB 61x faster ([see limitations](#limitations)) |
| `source_file` metadata scan | 1,636 ms | 311 ms | LanceDB 5.3x faster |
| Vector search within a wing | 236 ms | 101 ms | LanceDB 2.3x faster |
| Vector search, unfiltered | 0.99 ms | 90.9 ms | Chroma 92x faster |
| Vector search, unfiltered, [approximate mode](README.md#approximate-search) | 0.99 ms | 10.7 ms | Chroma 11x faster |
| Get 10 drawers by ID | 0.19 ms | 2.3 ms | Chroma 12x faster |
| Upsert 1 drawer | 3.3 ms | 18.6 ms | Chroma 5.6x faster |
| Facet counts by wing | not supported | 10.0 ms | |
| Disk use | 5.04 GB | 5.11 GB | About the same |

A full `mempalace mine` into an empty palace took about 5% less time on LanceDB.

By default this backend compares the query with every vector in scope. Its vector search is therefore exact, but its time grows with the size of the palace. The opt-in approximate mode uses an index for broad searches. Chroma uses an approximate HNSW index, which stays fast as the palace grows but can miss some of the nearest drawers.

## Environment

| | |
|---|---|
| Machine | Apple M6, 12 cores, 32 GB RAM, macOS |
| Python | 3.14 |
| mempalace-lancedb | 0.4.0 (the full mine used 0.3.0) |
| MemPalace | 3.12.1 |
| LanceDB | 0.42.1 |
| ChromaDB | 1.5.9 |
| Date | Chroma and the full mine 2026-12-30, LanceDB 2026-12-31 |

Both backends ran with the settings MemPalace gives them by default, except where a result is marked as approximate mode.

## Storage and search

Latencies are medians. Bulk load is total time. Embeddings were computed in advance, so embedding time is excluded.

### 1,000,000 drawers

One run per backend, loaded in batches of 1,000. LanceDB is in its default exact mode.

| Operation | Chroma median | Chroma p95 | LanceDB median | LanceDB p95 |
|---|---:|---:|---:|---:|
| Vector search, unfiltered | 0.99 ms | 1.09 ms | 90.88 ms | 92.44 ms |
| Vector search within a wing | 236.07 ms | 236.93 ms | 101.30 ms | 120.57 ms |
| Keyword search | 676.95 ms | 1,267.24 ms | 11.18 ms | 12.79 ms |
| `source_file` metadata scan | 1,636.46 ms | 1,645.18 ms | 311.48 ms | 362.53 ms |
| Get 10 drawers by ID | 0.19 ms | 0.22 ms | 2.33 ms | 2.82 ms |
| Upsert 1 drawer | 3.31 ms | 4.19 ms | 18.55 ms | 19.02 ms |
| Facet counts by wing | not supported | | 9.95 ms | 10.12 ms |

A separate LanceDB run in approximate mode differed as follows. The other operations were within 5% of the table above.

| | Exact (default) | Approximate |
|---|---:|---:|
| Vector search, unfiltered | 90.88 ms | 10.73 ms |
| Recall@10, unfiltered | 1.000 | 1.000 |
| Bulk load | 48.4 s | 51.6 s |
| Disk use | 5.11 GB | 6.68 GB |

Each wing here holds 10% of the drawers, so searches within a wing stay exact in both modes.

### 50,000 drawers

Three runs per backend, loaded in batches of 500. Each cell is the median of the three runs, with the range in parentheses.

| Operation | Chroma | LanceDB | Result |
|---|---:|---:|---|
| Bulk load | 12.41 s (12.18-12.67) | 1.41 s (1.37-1.43) | LanceDB 8.8x faster |
| `source_file` metadata scan | 64.91 ms (62.13-66.31) | 6.68 ms (6.66-6.72) | LanceDB 9.7x faster |
| Keyword search | 39.11 ms (37.43-41.61) | 8.08 ms (7.59-8.22) | LanceDB 4.8x faster |
| Vector search within a wing | 12.14 ms (11.83-12.36) | 7.46 ms (7.43-7.52) | LanceDB 1.6x faster |
| Vector search, unfiltered | 0.46 ms (0.45-0.47) | 5.14 ms (5.10-5.16) | Chroma 11x faster |
| Get 10 drawers by ID | 0.18 ms (0.17-0.18) | 1.48 ms (1.46-1.50) | Chroma 8.2x faster |
| Upsert 1 drawer | 2.07 ms (2.01-2.11) | 4.24 ms (4.23-4.24) | Chroma 2.0x faster |
| Facet counts by wing | not supported | 2.45 ms (2.44-2.45) | |

### Search accuracy

Recall@10 is the share of the true 10 nearest drawers that a search returned, averaged over 40 queries. LanceDB is in its default exact mode.

| Drawers | Search | Chroma | LanceDB |
|---:|---|---:|---:|
| 50,000 | Unfiltered | 1.000 | 1.000 |
| 50,000 | Within a wing | 0.997 | 1.000 |
| 1,000,000 | Unfiltered | 0.722 | 1.000 |
| 1,000,000 | Within a wing | 0.955 | 1.000 |

## Full `mempalace mine`

These figures are from mempalace-lancedb 0.3.0, measured in the same session as Chroma. A later test of six alternating pairs on 30 of the files found no difference between 0.3.0 and 0.4.0: the median was 17.0 s for both.

This times the whole command, including reading files, chunking, and computing embeddings. The input was the Python source of MemPalace 3.12.1: 159 files, 5,975 drawers. Each run started with an empty palace. The second row mines the same input again with nothing changed.

| Pass | Chroma (3 runs) | Chroma median | LanceDB (3 runs) | LanceDB median |
|---|---:|---:|---:|---:|
| First mine | 58.17, 61.09, 61.99 s | 61.09 s | 56.97, 57.80, 59.67 s | 57.80 s |
| Nothing changed | 0.79, 0.81, 0.84 s | 0.81 s | 0.70, 0.72, 0.74 s | 0.72 s |

LanceDB was faster in each of the three rounds, but the ranges overlap. The storage advantage is much smaller here than in the bulk load, probably because most of the time goes to computing embeddings, which costs the same on either backend.

Right after the first mine, the palace took 52 MiB on Chroma and 85 MiB on LanceDB. This backend prunes old LanceDB table versions only when it compacts, and only those older than 5 minutes. Each mine took about a minute, so none were old enough to prune, which probably accounts for much of the difference. This was not confirmed by measuring again after pruning.

## Method

- **Vectors:** synthetic, 384 dimensions, normalized, drawn around 100 random cluster centers with a fixed seed.
- **Text:** synthetic, 60 words per drawer from a 2,000-word vocabulary, plus a short prefix.
- **Metadata:** 10 wings, 7 rooms, and 5 drawers per source file. Wing-filtered searches therefore cover 10% of the drawers.
- **Samples:** 40 timed calls per operation, except 30 for upserts, 15 for facet counts, and 8 for metadata scans. One untimed call ran first.
- **Isolation:** each backend used a new palace, and benchmarks ran one at a time.

## Limitations

- **The 1M results come from a single run.** Treat small differences there as noise.
- **Keyword search may be a slow case for Chroma.** Every query contained one word that appears in every drawer. The two backends' keyword results were not compared with each other.
- **Recall depends on the data.** The vectors form tight clusters with many near-ties, which is hard for an approximate index. Chroma's recall on real embeddings may be higher.
- **The backends were measured on different days.** The LanceDB results were updated after its code changed. The machine and package versions were the same.
- **The LanceDB tables were freshly loaded.** The last rows loaded were not yet in the indexes, which slows upserts and lookups by ID. Many small writes leave fragments that can slow reads until the table is compacted.
- **Not measured:** memory use, concurrent readers and writers, and mining into a palace that is already large.

## Reproducing

Save the script below as `compare.py` and run it in an environment with `mempalace` and `mempalace-lancedb` installed. It creates temporary palaces beside the script and deletes them afterward. The 1M run took about 11 minutes and needs at least 5 GB of free disk space.

```sh
python compare.py 50000       # Chroma first
python compare.py 50000 rev   # LanceDB first
python compare.py 1000000
python compare.py 1000000 lance   # one backend only
MEMPALACE_LANCE_SEARCH=approximate python compare.py 1000000 lance
```

The script loads in batches of 1,000. The 50,000-drawer results above used batches of 500, so set `BATCH=500` to match them.

For the full mine, run each backend against its own empty palace. `MEMPALACE_CONFIG_DIR` keeps the test away from your own MemPalace configuration:

```sh
export MEMPALACE_CONFIG_DIR="$(mktemp -d)"
time mempalace --palace "$MEMPALACE_CONFIG_DIR/palace" mine --backend lance --direct --wing bench <dir>
```

Repeat with a new directory and `--backend chroma`.

<details>
<summary>compare.py</summary>

```python
import sys, time, statistics as st, tempfile, traceback, os
import numpy as np
from mempalace.backends import PalaceRef
from mempalace.backends.chroma import ChromaBackend
from mempalace_lancedb import LanceBackend
N=int(sys.argv[1]); BATCH=1000; DIM=384; Q=40
rng=np.random.default_rng(0)
cent=rng.normal(size=(100,DIM))
def vecs(n):
    out=np.empty((n,DIM),dtype=np.float32)
    for s in range(0,n,50000):
        m=min(50000,n-s); v=cent[rng.integers(0,100,m)]+rng.normal(size=(m,DIM))*0.8
        out[s:s+m]=v/np.linalg.norm(v,axis=1,keepdims=True)
    return out
E=vecs(N); QV=vecs(Q); E1=vecs(30)
words=[f"word{i}" for i in range(2000)]
docs=[f"drawer {i} about topic {i%50} "+" ".join(words[j] for j in rng.integers(0,2000,60)) for i in range(N)]
meta=[{"wing":f"w{i%10}","room":f"r{i%7}","source_file":f"/f{i//5}.md"} for i in range(N)]
sims=QV@E.T
truth=[set(f"d{i}" for i in np.argsort(-s)[:10]) for s in sims]
w3=np.arange(N)%10==3
truthw=[set(f"d{i}" for i in np.argsort(-np.where(w3,s,-9))[:10]) for s in sims]
def med(fn,n=Q):
    fn(0); t=[]
    for i in range(n):
        a=time.perf_counter(); fn(i); t.append((time.perf_counter()-a)*1e3)
    return f"median {st.median(t):9.2f} ms  p95 {np.percentile(t,95):9.2f}"
def rep(name,label,fn,n=Q):
    try: print(f"{N:>6} {name:7}{label:22}{med(fn,n)}",flush=True)
    except Exception as e: print(f"{N:>6} {name:7}{label:22}FAILED {type(e).__name__}: {str(e)[:150]}",flush=True)
order=[("chroma",ChromaBackend),("lance",LanceBackend)]
if "rev" in sys.argv: order.reverse()
if "lance" in sys.argv or "chroma" in sys.argv: order=[o for o in order if o[0] in sys.argv]
for name,B in order:
    with tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as d:
        p=os.path.join(d,"palace"); b=B()
        c=b.get_collection(palace=PalaceRef(id=p,local_path=p),collection_name="mempalace_drawers",create=True)
        a=time.perf_counter()
        for s in range(0,N,BATCH):
            r=range(s,min(s+BATCH,N)); c.add(ids=[f"d{i}" for i in r],documents=[docs[i] for i in r],metadatas=[meta[i] for i in r],embeddings=[E[i].tolist() for i in r])
        print(f"{N:>6} {name:7}bulk load ({BATCH}/batch)  {time.perf_counter()-a:.2f} s  count={c.count()}",flush=True)
        for lab,w,tr in (("query",None,truth),("query wing",{"wing":"w3"},truthw)):
            try:
                rec=[len(set(c.query(query_embeddings=[QV[i].tolist()],n_results=10,where=w).ids[0])&tr[i])/10 for i in range(Q)]
                print(f"{N:>6} {name:7}{lab} recall@10 {np.mean(rec):.3f}",flush=True)
            except Exception: traceback.print_exc()
            rep(name,lab,lambda i:c.query(query_embeddings=[QV[i%Q].tolist()],n_results=10,where=w))
        rep(name,"lexical",lambda i:c.lexical_search(query=f"topic word{i}",n_results=10))
        rep(name,"facets wing",lambda i:c.facet_counts("wing"),15)
        rep(name,"prefetch source_file",lambda i:list(c.iter_metadata(("source_file",),require_key="source_file")),8)
        rep(name,"get 10 by id",lambda i:c.get(ids=[f"d{i*7+j}" for j in range(10)]))
        rep(name,"upsert 1",lambda i:c.upsert(ids=[f"n{i}"],documents=[docs[i]],metadatas=[meta[i]],embeddings=[E1[i%30].tolist()]),30)
        print(f'{N:>6} {name:7}disk {sum(os.path.getsize(os.path.join(q,f)) for q,_,fs in os.walk(p) for f in fs)/1e9:.2f} GB',flush=True)
        b.close()
```

</details>
