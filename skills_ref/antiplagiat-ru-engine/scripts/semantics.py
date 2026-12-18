#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
semantics.py — двухступенчатый семантический и кросс-языковой детектор перефразирований.

  - Tier 1 (чистый Python 3.9+, всегда работает без сети):
      * Раздельный TF-IDF + cosine по леммам (отдельно для досье и отдельно для корпуса,
        чтобы термины темы не получали раздутый IDF).
      * Отсечение частых токенов (df / N > 0.25).
      * Редкие EN↔RU якоря (точные даты, дроби/%, аббревиатуры, транслит-словарь)
        с фильтром df <= 0.15 и порогом >=3 редких совпадений.
  - Tier 2 (опционально, fastembed ONNX `intfloat/multilingual-e5-small`):
      * Явный cache_dir = ~/.cache/fastembed (не /var/folders/.../T/ на macOS!).
      * local_files_only=True по умолчанию (никогда не зависает на скачивании внутри audit;
        загрузка выполняется явной командой `download_model()`).
      * Префикс "query: " с обеих сторон (симметричное STS-сравнение по статье E5).
      * Чанкинг абзацев >200 слов с перекрытием 40 слов (защита от обрезки 512 токенов).
      * Дисковый .npy-кеш эмбеддингов в ~/.cache/fastembed/emb_cache/ по sha256 файла.
      * Порог по умолчанию 0.90 (учёт анизотропии E5; только WARN).
"""
import hashlib
import math
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

DEFAULT_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
CACHE_DIR = Path("~/.cache/fastembed").expanduser()
EMB_CACHE_DIR = CACHE_DIR / "emb_cache"

ANCHOR_MAP = {
    "bis": "bis", "бмр": "bis",
    "imf": "imf", "мвф": "imf",
    "ecb": "ecb", "ецб": "ecb",
    "fed": "fed", "фрс": "fed",
    "cbdc": "cbdc", "цвцб": "cbdc",
    "stablecoin": "stablecoin", "stablecoins": "stablecoin",
    "стейблкоин": "stablecoin", "стейблкоины": "stablecoin", "стейблкоинов": "stablecoin",
    "tether": "tether", "usdt": "usdt", "usdc": "usdc", "circle": "circle",
    "mbridge": "mbridge", "enaira": "enaira", "ecny": "ecny", "e-cny": "ecny",
    "nigeria": "nigeria", "нигерия": "nigeria", "нигерии": "nigeria",
    "china": "china", "китай": "china", "китая": "china", "китае": "china",
    "bahamas": "bahamas", "багамские": "bahamas",
    "jamaica": "jamaica", "ямайка": "jamaica",
    "terrausd": "terrausd", "genius": "genius", "mica": "mica",
    "tbills": "tbills", "t-bills": "tbills", "векселях": "tbills", "векселей": "tbills",
}

TOKEN_RE = re.compile(r"[а-яёa-z0-9]+", re.I)


def _simple_tokens(text: str):
    return [t.replace("ё", "е") for t in TOKEN_RE.findall(text.lower()) if len(t) > 1]


def chunk_text(text: str, max_words: int = 200, overlap: int = 40):
    words = text.split()
    if len(words) <= max_words:
        return [text]
    chunks = []
    step = max(1, max_words - overlap)
    for i in range(0, len(words), step):
        ch = " ".join(words[i:i + max_words])
        chunks.append(ch)
        if i + max_words >= len(words):
            break
    return chunks


def split_ref_chunks(raw_text: str, min_words: int = 20, max_words: int = 200):
    out = []
    for raw_p in re.split(r"\n\s*\n", raw_text):
        p = " ".join(raw_p.split()).strip()
        if len(p.split()) < min_words:
            continue
        if p.startswith("#") or p.startswith("|"):
            continue
        for ch in chunk_text(p, max_words=max_words, overlap=40):
            if len(ch.split()) >= min_words:
                out.append(ch)
    return out


def extract_anchors(text: str):
    clean = re.sub(r"\[\d+(?:[;,–\s-]+\d+)*\]", " ", text)
    anchors = set()
    # Точные даты DD.MM.YYYY
    for d in re.findall(r"\b\d{2}\.\d{2}\.\d{4}\b", clean):
        anchors.add(f"date:{d}")
    # Дробные числа и проценты (игнорируем одиночные цифры 0-9)
    for num in re.findall(r"\b\d+[.,]\d+%?|\b\d{2,}%", clean):
        anchors.add("num:" + num.replace(",", "."))
    # Крупные многозначные числа (не годы 1900-2030)
    for num in re.findall(r"\b\d{3,}\b", clean):
        if not (1900 <= int(num) <= 2035):
            anchors.add(f"n:{num}")
    # Именованные экономические якоря
    for tok in re.findall(r"[а-яёa-z][а-яёa-z0-9-]{2,}", clean.lower()):
        mapped = ANCHOR_MAP.get(tok.replace("ё", "е"))
        if mapped:
            anchors.add(f"ent:{mapped}")
    return anchors


def is_english_rich(text: str) -> bool:
    lat = len(re.findall(r"[A-Za-z]", text))
    cyr = len(re.findall(r"[А-Яа-яЁё]", text))
    return lat >= 40 and (lat / max(1, lat + cyr)) >= 0.30


def run_tier1_tfidf(
    query_paras,
    ref_label: str,
    ref_chunks,
    tok_fn=None,
    cosine_threshold: float = 0.48,
    max_df_ratio: float = 0.25,
    top_k: int = 8,
):
    """Раздельный TF-IDF + cosine (чистый Python) + редкие EN↔RU якоря."""
    tok_fn = tok_fn or _simple_tokens
    n_ref = len(ref_chunks)
    if n_ref == 0 or not query_paras:
        return [], []

    df = Counter()
    ref_tfs = []
    for ch in ref_chunks:
        toks = tok_fn(ch)
        tf = Counter(toks)
        ref_tfs.append(tf)
        for t in tf:
            df[t] += 1

    idf = {}
    for t, c in df.items():
        if c / n_ref > max_df_ratio and n_ref >= 10:
            continue
        idf[t] = math.log((n_ref + 1) / (c + 1)) + 1.0

    # Инвертированный индекс + L2-нормы
    inv = defaultdict(list)
    ref_norms = []
    for idx, tf in enumerate(ref_tfs):
        sq = 0.0
        for t, cnt in tf.items():
            w_idf = idf.get(t)
            if w_idf is None:
                continue
            w = (1.0 + math.log(cnt)) * w_idf
            sq += w * w
            inv[t].append((idx, w))
        ref_norms.append(math.sqrt(sq) if sq > 0 else 1.0)

    tfidf_hits = []
    for ln, q_text in query_paras:
        if len(q_text.split()) < 25:
            continue
        q_tf = Counter(tok_fn(q_text))
        q_sq = 0.0
        scores = defaultdict(float)
        for t, cnt in q_tf.items():
            w_idf = idf.get(t)
            if w_idf is None:
                continue
            qw = (1.0 + math.log(cnt)) * w_idf
            q_sq += qw * qw
            for r_idx, rw in inv.get(t, ()):
                scores[r_idx] += qw * rw
        if q_sq <= 0 or not scores:
            continue
        q_norm = math.sqrt(q_sq)
        best_idx, best_dot = max(scores.items(), key=lambda kv: kv[1])
        cos = best_dot / (q_norm * ref_norms[best_idx])
        if cos >= cosine_threshold:
            tfidf_hits.append({
                "line": ln,
                "source": ref_label,
                "method": "tfidf",
                "score": round(cos, 3),
                "ref_preview": ref_chunks[best_idx][:140],
            })

    tfidf_hits.sort(key=lambda x: -x["score"])

    # Редкие EN↔RU якоря (только против англоязычных чанков)
    en_indices = [i for i, ch in enumerate(ref_chunks) if is_english_rich(ch)]
    anchor_hits = []
    if en_indices:
        anc_df = Counter()
        ref_ancs = {}
        for i in en_indices:
            a = extract_anchors(ref_chunks[i])
            ref_ancs[i] = a
            for x in a:
                anc_df[x] += 1
        n_en = max(1, len(en_indices))
        rare_ancs = {x for x, c in anc_df.items() if (c / n_en) <= 0.15 or n_en < 10}
        for ln, q_text in query_paras:
            qa = extract_anchors(q_text) & rare_ancs
            if len(qa) < 3:
                continue
            best_i, best_shared = None, set()
            for i in en_indices:
                shared = qa & ref_ancs[i]
                if len(shared) > len(best_shared):
                    best_shared = shared
                    best_i = i
            if len(best_shared) >= 3 and best_i is not None:
                anchor_hits.append({
                    "line": ln,
                    "source": ref_label,
                    "method": "en_ru_anchors",
                    "shared_count": len(best_shared),
                    "anchors": sorted(best_shared)[:8],
                    "ref_preview": ref_chunks[best_i][:140],
                })
        anchor_hits.sort(key=lambda x: -x["shared_count"])

    return tfidf_hits[:top_k], anchor_hits[:top_k]


def _setup_hf_env():
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    if os.environ.get("HTTPS_PROXY") and not os.environ.get("https_proxy"):
        os.environ["https_proxy"] = os.environ["HTTPS_PROXY"]
    if os.environ.get("HTTP_PROXY") and not os.environ.get("http_proxy"):
        os.environ["http_proxy"] = os.environ["HTTP_PROXY"]


def _maybe_prefix(texts, model_name: str):
    if "e5" in model_name.lower():
        return [f"query: {t}" for t in texts]
    return list(texts)


def download_model(model_name: str = DEFAULT_MODEL, cache_dir: Path = CACHE_DIR):
    """Явная одноразовая загрузка ONNX-модели fastembed в ~/.cache/fastembed."""
    _setup_hf_env()
    from fastembed import TextEmbedding
    cache_dir.mkdir(parents=True, exist_ok=True)
    emb = TextEmbedding(model_name=model_name, cache_dir=str(cache_dir), providers=["CPUExecutionProvider"])
    list(emb.embed(_maybe_prefix(["тестовая проверка загрузки модели"], model_name)))
    return str(cache_dir)


def _embed_with_cache(emb, texts, cache_key: str, model_name: str):
    import numpy as np
    EMB_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_model = re.sub(r"[^a-zA-Z0-9._-]", "_", model_name)
    npy_path = EMB_CACHE_DIR / f"{safe_model}_{cache_key}.npy"
    if npy_path.exists():
        arr = np.load(str(npy_path))
        if arr.shape[0] == len(texts):
            return arr
    prefixed = _maybe_prefix(texts, model_name)
    arr = np.asarray(list(emb.embed(prefixed)), dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    arr = arr / np.maximum(norms, 1e-12)
    np.save(str(npy_path), arr)
    return arr


def run_tier2_fastembed(
    query_paras,
    ref_label: str,
    ref_chunks,
    ref_sha: str,
    model_name: str = DEFAULT_MODEL,
    threshold: float = 0.78,
    allow_download: bool = False,
    top_k: int = 8,
):
    """Tier 2: локальные ONNX-эмбеддинги fastembed (с дисковым .npy-кешем и local_files_only)."""
    _setup_hf_env()
    try:
        import numpy as np
        from fastembed import TextEmbedding
    except ImportError:
        return None, "fastembed не установлен (используется Tier 1 TF-IDF)"

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        emb = TextEmbedding(
            model_name=model_name,
            cache_dir=str(CACHE_DIR),
            providers=["CPUExecutionProvider"],
            local_files_only=not allow_download,
        )
    except Exception as e:
        return None, f"модель {model_name} не загружена в {CACHE_DIR} ({type(e).__name__}: запускай download-model)"

    if not ref_chunks or not query_paras:
        return [], "ok"

    # Разбиваем длинные абзацы статьи на чанки <=200 слов
    q_items = []
    for ln, qt in query_paras:
        if len(qt.split()) < 25:
            continue
        for ch in chunk_text(qt, max_words=200, overlap=40):
            q_items.append((ln, ch))
    if not q_items:
        return [], "ok"

    ref_mat = _embed_with_cache(emb, ref_chunks, f"{ref_sha}_w200", model_name)
    q_prefixed = _maybe_prefix([ch for _, ch in q_items], model_name)
    q_mat = np.asarray(list(emb.embed(q_prefixed)), dtype=np.float32)
    q_mat = q_mat / np.maximum(np.linalg.norm(q_mat, axis=1, keepdims=True), 1e-12)

    sim = q_mat @ ref_mat.T
    best_per_line = {}
    for qi, (ln, _) in enumerate(q_items):
        ri = int(np.argmax(sim[qi]))
        sc = float(sim[qi, ri])
        if sc >= threshold:
            prev = best_per_line.get(ln)
            if prev is None or sc > prev["score"]:
                best_per_line[ln] = {
                    "line": ln,
                    "source": ref_label,
                    "method": "fastembed_onnx",
                    "score": round(sc, 4),
                    "ref_preview": ref_chunks[ri][:140],
                }
    hits = sorted(best_per_line.values(), key=lambda x: -x["score"])
    return hits[:top_k], "ok"


def analyze_semantics(
    query_paras,
    references,
    tok_fn=None,
    enable_tier2: bool = True,
    allow_download: bool = False,
    tfidf_threshold: float = 0.48,
    e5_threshold: float = 0.90,
):
    """references: список кортежей (label, raw_text, sha256_prefix)."""
    report = {"tier1_tfidf": [], "en_ru_anchors": [], "tier2_e5": [], "tier2_status": "disabled"}
    for label, raw_text, sha in references:
        chunks = split_ref_chunks(raw_text, min_words=20, max_words=200)
        if not chunks:
            continue
        t1, anc = run_tier1_tfidf(query_paras, label, chunks, tok_fn=tok_fn, cosine_threshold=tfidf_threshold)
        report["tier1_tfidf"].extend(t1)
        report["en_ru_anchors"].extend(anc)
        if enable_tier2:
            t2, status = run_tier2_fastembed(
                query_paras, label, chunks, ref_sha=sha,
                threshold=e5_threshold, allow_download=allow_download,
            )
            report["tier2_status"] = status
            if t2 is None:
                enable_tier2 = False  # не пытаться повторно на следующем файле
            else:
                report["tier2_e5"].extend(t2)
    report["tier1_tfidf"].sort(key=lambda x: -x["score"])
    report["tier2_e5"].sort(key=lambda x: -x["score"])
    return report


def sha256_short(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()[:16]
