"""Layer 1: Deterministic 3D Gram-Matrix PCA Projector for Electron 3D Star Map & 2D Graph.

Split out from `core/retrieval.py` to keep every module focused and under ~260 lines.
Pure stdlib math, read-only, zero model calls.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import heapq
import math
from operator import mul
import time
from typing import Any, Iterable

from .governance import is_scope_included, is_topic_included, load_governance
from .relations import RelationsService
from .retrieval import normalize_text, tokenize
from .store import MemoryStore
from .validators import classify_scope_kind

_KIND_LAYER = {"persona": 3, "user_profile": 2, "episode": 1, "transient": 0}
_HALF_LIFE_DAYS = {"persona": None, "user_profile": None, "episode": 180.0, "transient": 7.0}

AXIS_CATALOG_3D = [
    {"id": "semantic_pc1", "label": "语义主轴 1 / Semantic PC1", "short_label": "PC1", "unit": "PC", "kind": "continuous"},
    {"id": "semantic_pc2", "label": "语义主轴 2 / Semantic PC2", "short_label": "PC2", "unit": "PC", "kind": "continuous"},
    {"id": "semantic_pc3", "label": "语义主轴 3 / Semantic PC3", "short_label": "PC3", "unit": "PC", "kind": "continuous"},
    {"id": "time_created", "label": "创建时间 / Created", "short_label": "Created", "unit": "days", "kind": "continuous"},
    {"id": "time_updated", "label": "更新时间 / Updated", "short_label": "Updated", "unit": "days", "kind": "continuous"},
    {"id": "age_days", "label": "记忆龄期 / Age", "short_label": "Age", "unit": "days", "kind": "continuous"},
    {"id": "importance", "label": "重要度 / Importance", "short_label": "Imp", "unit": "0-1", "kind": "continuous"},
    {"id": "decay", "label": "时间衰减 / Decay", "short_label": "Decay", "unit": "0-1", "kind": "continuous"},
    {"id": "activation", "label": "综合活跃度 / Activation", "short_label": "Act", "unit": "0-1", "kind": "continuous"},
    {"id": "query_similarity", "label": "查询相关性 / Query Sim", "short_label": "QSim", "unit": "0-1", "kind": "continuous"},
    {"id": "association_degree", "label": "关联度 / Degree", "short_label": "Deg", "unit": "edges", "kind": "continuous"},
    {"id": "token_count", "label": "Token 估算 / Tokens", "short_label": "Tok", "unit": "tok", "kind": "continuous"},
    {"id": "content_length", "label": "文本字数 / Length", "short_label": "Len", "unit": "chars", "kind": "continuous"},
    {"id": "kind_layer", "label": "类型层级 / Kind Layer", "short_label": "Kind", "unit": "lvl", "kind": "categorical"},
    {"id": "version_depth", "label": "修订深度 / Versions", "short_label": "Ver", "unit": "v", "kind": "continuous"},
    {"id": "confidence_tier", "label": "证据层级 / Confidence", "short_label": "Conf", "unit": "0-1", "kind": "categorical"},
    {"id": "topic_cluster", "label": "主题簇 / Topic Cluster", "short_label": "Topic", "unit": "id", "kind": "categorical"},
]

PRESETS_3D = [
    {"id": "semantic_galaxy", "label": "语义星图", "short_label": "语义星图", "description": "三轴语义主成分 · 类型着色 · 重要度大小", "x_axis": "semantic_pc1", "y_axis": "semantic_pc2", "z_axis": "semantic_pc3", "color_by": "kind", "size_by": "importance"},
    {"id": "spacetime_decay", "label": "时空衰减场", "short_label": "时空衰减", "description": "创建时间 · 语义主轴 · 综合活跃度", "x_axis": "time_created", "y_axis": "semantic_pc1", "z_axis": "activation", "color_by": "kind", "size_by": "association_degree"},
    {"id": "recall_radar", "label": "检索雷达", "short_label": "检索雷达", "description": "查询相关性 · 重要度 · 衰减", "x_axis": "query_similarity", "y_axis": "importance", "z_axis": "decay", "color_by": "confidence_tier", "size_by": "token_count"},
    {"id": "knowledge_evolution", "label": "知识演进", "short_label": "知识演进", "description": "类型层级 · 版本深度 · 关联度", "x_axis": "kind_layer", "y_axis": "version_depth", "z_axis": "association_degree", "color_by": "topic_cluster", "size_by": "importance"},
]


def _parse_iso_epoch(ts: str) -> float:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except Exception:
        return time.time()


def _gram_pca_3d(vectors: list[list[float]]) -> list[tuple[float, float, float]]:
    n = len(vectors)
    if n == 0:
        return []
    if n == 1:
        return [(0.0, 0.0, 0.0)]
    dim = len(vectors[0])
    means = [sum(v[j] for v in vectors) / n for j in range(dim)]
    centered = [[v[j] - means[j] for j in range(dim)] for v in vectors]
    gram = [[0.0] * n for _ in range(n)]
    for i in range(n):
        ci = centered[i]
        for j in range(i, n):
            dot = sum(map(mul, ci, centered[j]))
            gram[i][j] = dot
            gram[j][i] = dot

    coords = [[0.0, 0.0, 0.0] for _ in range(n)]
    basis: list[list[float]] = []
    for comp in range(3):
        vec = [math.sin((i + 1) * (comp + 1.37)) + 0.1 * ((i + comp) % 5 - 2) for i in range(n)]
        for _ in range(28):
            nxt = [sum(gram[i][j] * vec[j] for j in range(n)) for i in range(n)]
            for b in basis:
                proj = sum(nxt[i] * b[i] for i in range(n))
                for i in range(n):
                    nxt[i] -= proj * b[i]
            norm = math.sqrt(sum(x * x for x in nxt))
            if norm < 1e-12:
                vec = [0.0] * n
                break
            vec = [x / norm for x in nxt]
        max_idx = max(range(n), key=lambda idx: abs(vec[idx]))
        if vec[max_idx] < 0:
            vec = [-x for x in vec]
        lam = sum(vec[i] * sum(gram[i][j] * vec[j] for j in range(n)) for i in range(n))
        scale = math.sqrt(max(0.0, lam))
        basis.append(vec)
        for i in range(n):
            coords[i][comp] = vec[i] * scale
    return [(round(c[0], 5), round(c[1], 5), round(c[2], 5)) for c in coords]


def _normalize_series(values: list[float]) -> list[float]:
    if not values:
        return []
    lo, hi = min(values), max(values)
    span = hi - lo
    if span <= 1e-12:
        return [0.5 for _ in values]
    return [round((v - lo) / span, 5) for v in values]


def _normalize_robust_series(values: list[float]) -> list[float]:
    """Outlier-resistant P5-P95 + tie-safe mid-rank blended normalization."""
    n = len(values)
    if n < 8:
        return _normalize_series(values)
    order = sorted(range(n), key=lambda i: values[i])
    sv = [values[i] for i in order]
    p5 = sv[max(0, int(0.05 * (n - 1)))]
    p95 = sv[min(n - 1, int(0.95 * (n - 1)))]
    span = p95 - p5
    if span <= 1e-12:
        return _normalize_series(values)
    # Assign mid-rank to ties so identical coordinates never form a diagonal bar
    ranks = [0.0] * n
    pos = 0
    while pos < n:
        end = pos + 1
        v0 = values[order[pos]]
        while end < n and abs(values[order[end]] - v0) <= 1e-12:
            end += 1
        mid_r = ((pos + end - 1) / 2.0) / max(1, n - 1)
        for k in range(pos, end):
            ranks[order[k]] = mid_r
        pos = end
    out = [0.0] * n
    for i, v in enumerate(values):
        lin = (v - p5) / span
        if lin < 0.0:
            lin = max(0.0, 0.04 * math.exp(lin))
        elif lin > 1.0:
            lin = min(1.0, 1.0 - 0.04 * math.exp(-(lin - 1.0)))
        else:
            lin = 0.04 + 0.92 * lin
        out[i] = round(0.70 * lin + 0.30 * ranks[i], 5)
    return out


def project_graph_3d(
    store: MemoryStore,
    relations_svc: RelationsService,
    *,
    scope: str | None = None,
    scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
    query: str = "",
    limit: int = 400,
    include_suppressed: bool = False,
) -> dict[str, Any]:
    """Build 2D/3D graph snapshot with Gram PCA coordinates, 17 axis metrics, and dual-layer edges."""
    lim = max(1, min(int(limit), 600))
    nodes = store.list_memories(
        scope=scope, scopes=scopes, bound_machine=bound_machine, include_suppressed=include_suppressed, include_forgotten=False, limit=lim
    )
    node_ids = [int(n["id"]) for n in nodes]
    id_set = set(node_ids)
    relations = [
        e for e in relations_svc.list_relations(limit=2000)
        if e["source_id"] in id_set and e["target_id"] in id_set
    ]
    deg: Counter[int] = Counter()
    for e in relations:
        deg[e["source_id"]] += 1
        deg[e["target_id"]] += 1

    fp, vec_map = store.get_any_vectors_for_ids(node_ids)
    use_embed = len(vec_map) >= max(2, len(nodes) // 2) and len(vec_map) > 0
    if use_embed:
        dim = len(next(iter(vec_map.values())))
        # Build neighbor map and mean embedding so unembedded nodes never collapse to [0.0]*dim
        adj: dict[int, list[int]] = {}
        for e in relations:
            adj.setdefault(e["source_id"], []).append(e["target_id"])
            adj.setdefault(e["target_id"], []).append(e["source_id"])
        mean_vec = [0.0] * dim
        for v in vec_map.values():
            for d_i, val in enumerate(v):
                mean_vec[d_i] += val
        inv_m = 1.0 / max(1, len(vec_map))
        mean_vec = [x * inv_m for x in mean_vec]
        feat_vecs = []
        for n in nodes:
            nid = n["id"]
            if nid in vec_map:
                feat_vecs.append(list(vec_map[nid]))
            else:
                nb_vecs = [vec_map[nb] for nb in adj.get(nid, ()) if nb in vec_map]
                if nb_vecs:
                    inv_nb = 1.0 / len(nb_vecs)
                    base_v = [sum(v[d_i] for v in nb_vecs) * inv_nb for d_i in range(dim)]
                else:
                    base_v = list(mean_vec)
                # Organic deterministic per-node spread so unembedded nodes don't form a ring or stack
                import random as _rnd

                _rng = _rnd.Random(int(nid) * 2654435761)
                for d_i in range(min(dim, 24)):
                    base_v[d_i] += _rng.gauss(0.0, 0.045)
                feat_vecs.append(base_v)
        proj_source = "embedding_pca"
    else:
        tok_lists = [tokenize(normalize_text(n["content"] + " " + " ".join(n["search_terms"]))) for n in nodes]
        df: Counter[str] = Counter()
        for tl in tok_lists:
            for t in set(tl):
                df[t] += 1
        vocab = [t for t, _ in df.most_common(128)]
        v_idx = {t: i for i, t in enumerate(vocab)}
        v_dim = max(3, len(vocab))
        n_docs = max(1, len(nodes))
        feat_vecs = []
        for tl in tok_lists:
            v = [0.0] * v_dim
            c = Counter(tl)
            for t, cnt in c.items():
                idx = v_idx.get(t)
                if idx is not None:
                    v[idx] = cnt * math.log(1.0 + n_docs / (1.0 + df[t]))
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            feat_vecs.append([x / norm for x in v])
        proj_source = "lexical_pca"

    pcs = _gram_pca_3d(feat_vecs)
    q_sim_map: dict[int, float] = {}
    if query and query.strip():
        q_norm = normalize_text(query)
        q_toks = set(tokenize(q_norm))
        for n in nodes:
            ct = set(tokenize(normalize_text(n["content"] + " " + " ".join(n["search_terms"]))))
            overlap = len(q_toks & ct) / max(1, len(q_toks))
            q_sim_map[n["id"]] = round(min(1.0, overlap + (0.35 if q_norm in normalize_text(n["content"]) else 0.0)), 4)

    topic_names = sorted({(n.get("topic") or "uncategorized") for n in nodes})
    topic_to_num = {t: i + 1 for i, t in enumerate(topic_names)}

    now_ep = time.time()
    raw_metrics: list[dict[str, float]] = []
    for idx, n in enumerate(nodes):
        c_ep = _parse_iso_epoch(n["created_at"])
        u_ep = _parse_iso_epoch(n["updated_at"])
        age_d = max(0.0, (now_ep - u_ep) / 86400.0)
        hl = _HALF_LIFE_DAYS.get(n["kind"])
        decay = 1.0 if hl is None else math.pow(0.5, age_d / hl)
        imp = 0.9 if n["kind"] in ("persona", "user_profile") else (0.65 if n["kind"] == "episode" else 0.35)
        qsim = q_sim_map.get(n["id"], 0.0)
        d_cnt = float(deg.get(n["id"], 0))
        act = round(min(1.0, 0.45 * imp + 0.30 * decay + 0.15 * min(1.0, d_cnt / 5.0) + 0.10 * qsim), 4)
        content_len = float(len(n["content"]))
        raw_metrics.append({
            "semantic_pc1": pcs[idx][0], "semantic_pc2": pcs[idx][1], "semantic_pc3": pcs[idx][2],
            "time_created": round(c_ep / 86400.0, 4), "time_updated": round(u_ep / 86400.0, 4),
            "age_days": round(age_d, 3), "importance": imp, "decay": round(decay, 4),
            "activation": act, "query_similarity": qsim, "association_degree": d_cnt,
            "token_count": float(max(1, int(content_len / 2.2))), "content_length": content_len,
            "kind_layer": float(_KIND_LAYER.get(n["kind"], 1)), "version_depth": float(n["version"]),
            "confidence_tier": 1.0 if n["source_client"] != "curator" else 0.8,
            "topic_cluster": float(topic_to_num.get(n.get("topic") or "uncategorized", 1)),
        })

    gov = load_governance(store)
    _ROBUST_KEYS = {"semantic_pc1", "semantic_pc2", "semantic_pc3"}
    norm_by_key = {
        k: (_normalize_robust_series if k in _ROBUST_KEYS else _normalize_series)([m[k] for m in raw_metrics])
        for k in raw_metrics[0]
    } if raw_metrics else {}
    points = []
    for idx, n in enumerate(nodes):
        nm = {k: norm_by_key[k][idx] for k in norm_by_key}
        sc = str(n["scope"] or "personal")
        tp = str(n["topic"] or "")
        mounted = is_scope_included(gov, sc) and (is_topic_included(gov, tp) if tp else True)
        sc_rule = (gov.get("scopes") or {}).get(sc) or {}
        points.append({
            "id": n["id"], "scope": sc, "scope_kind": classify_scope_kind(sc),
            "scope_display_name": str(sc_rule.get("display_name") or ""),
            "kind": n["kind"],
            "topic": tp or "uncategorized", "content": n["content"], "excerpt": n["content"][:140],
            "search_terms": n["search_terms"], "machine": n["machine"], "source_client": n["source_client"],
            "source_authority": n.get("source_authority") or "agent_inferred",
            "pinned": bool(n.get("pinned")), "mounted": bool(mounted),
            "edge_count": int(deg.get(n["id"], 0)),
            "version": n["version"], "suppressed": n["suppressed"], "updated_rev": n["updated_rev"],
            "created_at": n["created_at"], "updated_at": n["updated_at"],
            "x": nm.get("semantic_pc1", 0.5), "y": nm.get("semantic_pc2", 0.5), "z": nm.get("semantic_pc3", 0.5),
            "metrics": raw_metrics[idx], "normalized": nm, "metrics_normalized": nm,
        })

    relation_edges = [
        {
            "id": e["id"], "source_id": e["source_id"], "target_id": e["target_id"],
            "source": e["source_id"], "target": e["target_id"],
            "relation_type": e["relation_type"], "layer": "relation",
            "weight": e["weight"], "confirmed": e["confirmed"],
        }
        for e in relations
    ]
    semantic_edges: list[dict[str, Any]] = []
    existing_pairs = {(min(e["source_id"], e["target_id"]), max(e["source_id"], e["target_id"])) for e in relations}
    sem_thresh = 0.72 if use_embed else 0.35
    if 2 <= len(nodes) <= 400:
        for i in range(len(nodes)):
            vi = feat_vecs[i]
            top_k: list[tuple[float, int]] = []
            for j in range(len(nodes)):
                if i == j:
                    continue
                sim = sum(map(mul, vi, feat_vecs[j]))
                if sim >= sem_thresh:
                    if len(top_k) < 2:
                        heapq.heappush(top_k, (sim, j))
                    elif sim > top_k[0][0]:
                        heapq.heapreplace(top_k, (sim, j))
            for sim, j in top_k:
                a_id, b_id = nodes[i]["id"], nodes[j]["id"]
                pair = (min(a_id, b_id), max(a_id, b_id))
                if pair in existing_pairs:
                    continue
                existing_pairs.add(pair)
                semantic_edges.append({
                    "source_id": a_id, "target_id": b_id, "source": a_id, "target": b_id,
                    "relation_type": "semantic_neighbor", "layer": "semantic",
                    "similarity": round(float(sim), 4), "weight": round(float(sim), 4), "confirmed": False,
                })

    embed_coverage = round(len(vec_map) / len(nodes), 4) if nodes else 0.0
    return {
        "version": "memory-space-3d-v2",
        "projection_source": proj_source,
        "embedding_fingerprint": fp or "",
        "global_revision": store.global_revision(),
        "catalog": AXIS_CATALOG_3D,
        "axis_catalog": AXIS_CATALOG_3D,
        "presets": PRESETS_3D,
        "points": points,
        "nodes": points,
        "edges": relation_edges,
        "semantic_edges": semantic_edges,
        "stats": {
            "projection_source": proj_source if nodes else "empty",
            "embedding_coverage": embed_coverage,
            "cluster_count": len(topic_names),
            "node_count": len(points),
            "edge_count": len(relation_edges),
            "semantic_edge_count": len(semantic_edges),
        },
    }
