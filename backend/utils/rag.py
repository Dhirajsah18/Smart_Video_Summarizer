import json
import math
import os
import re
from collections import Counter
from urllib import error as url_error
from urllib import request as url_request

MIN_CHUNK_SCORE_FOR_GROUNDED = 0.8
MIN_SENTENCE_SCORE_FOR_GROUNDED = 0.7
MIN_QUERY_COVERAGE = 0.2
MIN_SEMANTIC_SIMILARITY = 0.32

RAG_USE_EMBEDDINGS = str(os.getenv("RAG_USE_EMBEDDINGS", "true")).strip().lower() in {"1", "true", "yes", "on"}
RAG_EMBEDDING_MODEL = os.getenv("RAG_EMBEDDING_MODEL", "all-MiniLM-L6-v2").strip() or "all-MiniLM-L6-v2"
RAG_LLM_API_URL = os.getenv("RAG_LLM_API_URL", "").strip()
RAG_LLM_API_KEY = os.getenv("RAG_LLM_API_KEY", "").strip()
RAG_LLM_MODEL = os.getenv("RAG_LLM_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
RAG_LLM_TIMEOUT_SECONDS = max(3, int(os.getenv("RAG_LLM_TIMEOUT_SECONDS", "15")))

_EMBEDDING_MODEL_INSTANCE = None
_EMBEDDING_MODEL_UNAVAILABLE = False

STOPWORDS = {
    "a",
    "about",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "how",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "that",
    "the",
    "this",
    "to",
    "was",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "will",
    "with",
    "would",
    "you",
    "your",
}

LOW_SIGNAL_WORDS = {
    "okay",
    "yeah",
    "yes",
    "no",
    "uh",
    "um",
    "like",
    "just",
    "really",
    "basically",
    "actually",
    "video",
    "thing",
    "things",
    "first",
    "also",
    "talk",
    "talking",
    "said",
    "says",
}


def _tokenize(text):
    if not text:
        return []
    return re.findall(r"[a-zA-Z0-9']+", text.lower())


def _meaningful_tokens(text):
    return [
        token
        for token in _tokenize(text)
        if token not in STOPWORDS and token not in LOW_SIGNAL_WORDS and len(token) > 2
    ]


def _split_sentences(text):
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [part.strip() for part in parts if part and part.strip()]


def _trim_to_word_range(text, *, min_words=100, max_words=150, fallback_text=""):
    words = text.split()
    if not words:
        return ""

    if len(words) > max_words:
        text = " ".join(words[:max_words]).rstrip(",;:- ")
        if text and text[-1] not in ".!?":
            text += "."
        words = text.split()

    if len(words) >= min_words:
        return text

    sentences = _split_sentences(text)
    fallback_sentences = _split_sentences(fallback_text)
    if fallback_sentences:
        for sentence in fallback_sentences:
            if sentence not in sentences:
                sentences.append(sentence)

    if not sentences:
        return text

    expanded_words = []
    for sentence in sentences:
        expanded_words.extend(sentence.split())
        if len(expanded_words) >= min_words:
            break

    result = " ".join(expanded_words).strip()
    if result and result[-1] not in ".!?":
        result += "."
    return result or text


def _dedupe_sentences(sentences):
    seen = set()
    unique = []
    for sentence in sentences:
        normalized = re.sub(r"\s+", " ", sentence.strip().lower())
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        unique.append(sentence.strip())
    return unique


def _build_transcript_chunks(segments, chunk_word_limit=160, overlap_segments=1):
    prepared = [segment for segment in (segments or []) if (segment.get("text", "") or "").strip()]
    if not prepared:
        return []

    chunks = []
    index = 0
    while index < len(prepared):
        current_segments = []
        words = []
        start = float(prepared[index].get("start", 0.0))
        cursor = index

        while cursor < len(prepared):
            text = (prepared[cursor].get("text", "") or "").strip()
            segment_words = text.split()
            if current_segments and len(words) + len(segment_words) > chunk_word_limit:
                break
            current_segments.append(prepared[cursor])
            words.extend(segment_words)
            cursor += 1

        end = float(current_segments[-1].get("end", start))
        chunk_text = " ".join(item.get("text", "").strip() for item in current_segments).strip()
        chunk_tokens = _meaningful_tokens(chunk_text)
        chunks.append(
            {
                "start": start,
                "end": end,
                "text": chunk_text,
                "tokens": Counter(chunk_tokens),
                "bigrams": _bigrams(chunk_tokens),
            }
        )

        step = max(1, len(current_segments) - overlap_segments)
        index += step

    return chunks


def _bigrams(tokens):
    return {f"{tokens[i]} {tokens[i + 1]}" for i in range(len(tokens) - 1)}


def _get_embedding_model():
    global _EMBEDDING_MODEL_INSTANCE, _EMBEDDING_MODEL_UNAVAILABLE
    if not RAG_USE_EMBEDDINGS or _EMBEDDING_MODEL_UNAVAILABLE:
        return None
    if _EMBEDDING_MODEL_INSTANCE is not None:
        return _EMBEDDING_MODEL_INSTANCE
    try:
        from sentence_transformers import SentenceTransformer

        _EMBEDDING_MODEL_INSTANCE = SentenceTransformer(RAG_EMBEDDING_MODEL)
        return _EMBEDDING_MODEL_INSTANCE
    except Exception:
        _EMBEDDING_MODEL_UNAVAILABLE = True
        return None


def _cosine_similarity(vec_a, vec_b):
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _semantic_chunk_scores(question, chunks):
    model = _get_embedding_model()
    if model is None or not chunks:
        return None
    try:
        texts = [question] + [chunk["text"] for chunk in chunks]
        embeddings = model.encode(texts, normalize_embeddings=True)
        query_vec = embeddings[0]
        return [float(_cosine_similarity(query_vec, vec)) for vec in embeddings[1:]]
    except Exception:
        return None


def _synthesize_with_llm(question, chunks):
    if not (RAG_LLM_API_URL and RAG_LLM_API_KEY and chunks):
        return None

    context_block = "\n\n".join(
        f"[{int(c['start'])}s - {int(c['end'])}s] {c['text']}" for c in chunks
    )
    payload = {
        "model": RAG_LLM_MODEL,
        "temperature": 0.2,
        "max_tokens": 220,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You answer questions strictly using the provided video transcript excerpts. "
                    "If the transcript does not contain the answer, say so clearly. Keep answers concise (45-110 words)."
                ),
            },
            {
                "role": "user",
                "content": f"Transcript excerpts:\n{context_block}\n\nQuestion: {question}",
            },
        ],
    }

    req = url_request.Request(
        RAG_LLM_API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {RAG_LLM_API_KEY}",
        },
        method="POST",
    )
    try:
        with url_request.urlopen(req, timeout=RAG_LLM_TIMEOUT_SECONDS) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        choices = body.get("choices") or []
        if choices:
            content = (choices[0].get("message") or {}).get("content", "").strip()
            if content:
                return content
    except (url_error.URLError, TimeoutError, ValueError, KeyError):
        return None
    return None


def _score_chunk(chunk, query_tokens, query_bigrams=None):
    if not query_tokens:
        return 0

    overlap = sum(min(chunk["tokens"].get(token, 0), count) for token, count in query_tokens.items())
    density_bonus = len([token for token in query_tokens if token in chunk["tokens"]]) * 0.35
    bigram_bonus = 0.0
    if query_bigrams:
        chunk_bigrams = chunk.get("bigrams") or set()
        bigram_bonus = len(query_bigrams & chunk_bigrams) * 0.6
    return overlap + density_bonus + bigram_bonus


def _score_sentence(sentence, query_tokens):
    tokens = Counter(_meaningful_tokens(sentence))
    if not tokens:
        return 0
    overlap = sum(min(tokens.get(token, 0), count) for token, count in query_tokens.items())
    coverage = len([token for token in query_tokens if token in tokens]) * 0.3
    return overlap + coverage + min(len(sentence.split()) / 45, 1.0)


def _query_coverage_ratio(query_tokens, text):
    if not query_tokens:
        return 0.0
    text_tokens = set(_meaningful_tokens(text))
    if not text_tokens:
        return 0.0
    matched = sum(1 for token in query_tokens if token in text_tokens)
    return matched / max(1, len(query_tokens))


def _insufficient_evidence_answer(question):
    return {
        "question": question,
        "answer": (
            "I could not find enough clear evidence in this transcript to answer that reliably. "
            "Please ask about a specific part of the video, a timestamp, or use keywords that appear in the transcript."
        ),
        "sources": [],
        "word_count": 31,
        "grounded": False,
        "confidence": "low",
    }


def _query_expansion_tokens(question):
    question_lower = (question or "").lower()
    expanded = []
    if any(word in question_lower for word in {"difference", "different", "vs", "compare", "comparison"}):
        expanded.extend(["difference", "different", "compare", "comparison", "instead", "whereas"])
    if any(word in question_lower for word in {"what", "define", "meaning", "explain"}):
        expanded.extend(["means", "defined", "definition", "explains", "concept"])
    if any(word in question_lower for word in {"why", "reason"}):
        expanded.extend(["because", "reason", "therefore"])
    return expanded


def retrieve_relevant_chunks(question, transcript_segments, max_chunks=4):
    chunks = _build_transcript_chunks(transcript_segments)
    if not chunks:
        return []

    query_token_list = _meaningful_tokens(question) + _query_expansion_tokens(question)
    query_tokens = Counter(query_token_list)
    query_bigrams = _bigrams(_meaningful_tokens(question))
    semantic_scores = _semantic_chunk_scores(question, chunks)

    if not query_tokens and semantic_scores is None:
        return chunks[:max_chunks]

    scored = []
    for idx, chunk in enumerate(chunks):
        lexical = _score_chunk(chunk, query_tokens, query_bigrams=query_bigrams)
        sem = semantic_scores[idx] if semantic_scores is not None else 0.0
        chunk_copy = dict(chunk)
        chunk_copy["_lexical_score"] = lexical
        chunk_copy["_semantic_score"] = sem
        combined = lexical + (sem * 3.0 if semantic_scores is not None else 0.0)
        scored.append((combined, -chunk["start"], chunk_copy))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected = [item[2] for item in scored if item[0] > 0][:max_chunks]
    if not selected:
        selected = [item[2] for item in scored[:max_chunks]]

    return sorted(selected, key=lambda item: item["start"])


def _topic_from_text(text, max_words=6):
    tokens = _meaningful_tokens(text)
    if not tokens:
        return None
    topic = " ".join(tokens[:max_words]).strip()
    return topic if len(topic) >= 6 else None


def _extract_keyword_topics(summary, transcript_segments, max_topics=4):
    bucket = []
    bucket.extend(_meaningful_tokens(summary))
    for segment in transcript_segments[:60]:
        bucket.extend(_meaningful_tokens(segment.get("text", "")))

    counts = Counter(bucket)
    topics = []
    for token, _ in counts.most_common(20):
        if len(token) < 4:
            continue
        if token in LOW_SIGNAL_WORDS or token in STOPWORDS:
            continue
        topics.append(token)
        if len(topics) >= max_topics:
            break
    return topics


def generate_suggested_questions(summary, transcript_segments, time_key_points=None, max_questions=4):
    candidates = []

    for item in time_key_points or []:
        point = (item.get("point", "") or "").strip()
        if point:
            candidates.append(point)

    candidates.extend(_split_sentences(summary)[:4])

    if not candidates:
        for segment in transcript_segments or []:
            text = (segment.get("text", "") or "").strip()
            if text:
                candidates.append(text)
            if len(candidates) >= 4:
                break

    prompts = [
        "Can you explain {topic} in simple terms?",
        "What is the main takeaway about {topic}?",
        "How is {topic} used in practice?",
        "Why does {topic} matter here?",
    ]

    questions = []
    seen = set()
    for candidate, template in zip(candidates, prompts):
        topic = _topic_from_text(candidate)
        if not topic:
            continue
        question = template.format(topic=topic)
        normalized = question.lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        questions.append(question)
        if len(questions) >= max_questions:
            break

    if len(questions) < max_questions:
        keyword_topics = _extract_keyword_topics(summary, transcript_segments, max_topics=max_questions)
        for idx, topic in enumerate(keyword_topics):
            template = prompts[idx % len(prompts)]
            question = template.format(topic=topic)
            normalized = question.lower()
            if normalized in seen:
                continue
            seen.add(normalized)
            questions.append(question)
            if len(questions) >= max_questions:
                break

    if not questions:
        questions = [
            "Would you like to know more about the main topic of this video?",
            "What is the biggest takeaway from this video?",
        ]

    return questions


def answer_question_from_transcript(question, transcript_text, transcript_segments):
    normalized_question = (question or "").strip()
    if not normalized_question:
        raise ValueError("Question is required.")

    chunks = retrieve_relevant_chunks(normalized_question, transcript_segments, max_chunks=4)
    context_parts = []
    for chunk in chunks:
        context_parts.append(chunk["text"])

    if not context_parts and transcript_text:
        context_parts.append(transcript_text[:2500])

    if not context_parts:
        raise ValueError("Transcript is required to answer questions about the video.")

    core_token_list = _meaningful_tokens(normalized_question)
    core_query_tokens = Counter(core_token_list)
    query_bigrams = _bigrams(core_token_list)
    query_token_list = list(core_query_tokens.elements()) + _query_expansion_tokens(normalized_question)
    query_tokens = Counter(query_token_list)
    if not core_query_tokens:
        return _insufficient_evidence_answer(normalized_question)

    chunk_scores = [_score_chunk(chunk, core_query_tokens, query_bigrams=query_bigrams) for chunk in chunks]
    best_chunk_score = max(chunk_scores) if chunk_scores else 0.0
    best_semantic_score = max((chunk.get("_semantic_score", 0.0) for chunk in chunks), default=0.0)
    combined_context = " ".join(context_parts)
    coverage_ratio = _query_coverage_ratio(core_query_tokens, combined_context)
    used_semantic = any(chunk.get("_semantic_score", 0.0) > 0 for chunk in chunks)

    lexical_ok = best_chunk_score >= MIN_CHUNK_SCORE_FOR_GROUNDED and coverage_ratio >= MIN_QUERY_COVERAGE
    semantic_ok = best_semantic_score >= MIN_SEMANTIC_SIMILARITY
    if not (lexical_ok or semantic_ok):
        return _insufficient_evidence_answer(normalized_question)

    llm_answer = _synthesize_with_llm(normalized_question, chunks)
    if llm_answer:
        answer = llm_answer
        generation_mode = "llm"
    else:
        candidate_sentences = _dedupe_sentences(_split_sentences(combined_context))

        ranked_sentences = sorted(
            candidate_sentences,
            key=lambda sentence: _score_sentence(sentence, query_tokens),
            reverse=True,
        )

        selected_sentences = []
        word_total = 0
        for sentence in ranked_sentences:
            sentence_score = _score_sentence(sentence, query_tokens)
            if sentence_score < MIN_SENTENCE_SCORE_FOR_GROUNDED and not semantic_ok:
                continue
            selected_sentences.append(sentence)
            word_total += len(sentence.split())
            if word_total >= 85:
                break

        if not selected_sentences:
            return _insufficient_evidence_answer(normalized_question)

        answer = " ".join(selected_sentences).strip()
        answer = _trim_to_word_range(answer, min_words=45, max_words=120, fallback_text="")
        generation_mode = "extractive"

    source_chunks = [
        {
            "start": round(chunk["start"], 2),
            "end": round(chunk["end"], 2),
            "text": chunk["text"],
        }
        for chunk in chunks
    ]

    return {
        "question": normalized_question,
        "answer": answer,
        "sources": source_chunks,
        "word_count": len(answer.split()),
        "grounded": True,
        "confidence": "high" if (best_chunk_score >= (MIN_CHUNK_SCORE_FOR_GROUNDED + 0.9) or best_semantic_score >= 0.55) else "medium",
        "retrieval_mode": "hybrid-semantic" if used_semantic else "lexical",
        "generation_mode": generation_mode,
    }
