import { initParticles } from "./particles.js";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const state = {
  view: "library",
  documents: [],
  stats: { documents: 0, vocabulary: 0, due: 0 },
  status: null,
  appVersion: null,
  updateInfo: null,
  updateBannerDismissed: false,
  currentDocument: null,
  selection: null,
  lookup: null,
  lookupSaved: false,
  lookupController: null,
  lookupDepth: "quick",
  candidateIndex: null,
  aiPending: null,
  deepError: null,
  documentHighlights: [],
  vocabularyItems: [],
  vocabFilter: "all",
  vocabSearch: "",
  review: {
    items: [],
    index: 0,
    initial: 0,
    reviewed: 0,
    dueCount: 0,
    nextDueAt: null,
    loading: true,
  },
};

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function icon(name, className = "") {
  return `<svg class="${className}" aria-hidden="true"><use href="#icon-${name}"></use></svg>`;
}

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch (_error) {
    throw new Error("无法连接本地应用，请确认阿语阅读台仍在运行。");
  }
  let data;
  try {
    data = await response.json();
  } catch (_error) {
    throw new Error(`应用返回了无法识别的内容（${response.status}）。`);
  }
  if (!response.ok || data.ok === false) {
    throw new Error(data.error || `请求失败（${response.status}）`);
  }
  return data;
}

function jsonOptions(method, payload) {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  };
}

function toast(message, type = "success", duration = 3600) {
  const stack = $("#toast-stack");
  const node = document.createElement("div");
  node.className = `toast ${type === "error" ? "is-error" : ""}`;
  node.innerHTML = `${icon(type === "error" ? "close" : "check")}<span>${esc(message)}</span>`;
  stack.appendChild(node);
  window.setTimeout(() => {
    node.classList.add("is-leaving");
    window.setTimeout(() => node.remove(), 320);
  }, duration);
}

function formatNumber(value) {
  return new Intl.NumberFormat("zh-CN").format(Number(value || 0));
}

function formatInterval(days) {
  if (!Number.isFinite(days)) return "";
  if (days < 1 / 24) return `${Math.max(1, Math.round(days * 24 * 60))} 分钟后`;
  if (days < 1) return `${Math.max(1, Math.round(days * 24))} 小时后`;
  if (days < 30) return `${Math.round(days)} 天后`;
  return `${(days / 30).toFixed(1).replace(/\.0$/, "")} 个月后`;
}

function formatDue(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  const diff = date.getTime() - Date.now();
  if (diff <= 0) return "现在到期";
  const days = diff / 86400000;
  if (days < 1 / 24) return `${Math.max(1, Math.ceil(diff / 60000))} 分钟后`;
  if (days < 1) return `${Math.max(1, Math.round(days * 24))} 小时后`;
  if (days < 30) return `${Math.ceil(days)} 天后`;
  return date.toLocaleDateString("zh-CN", { month: "short", day: "numeric" });
}

function updateShellCounts(stats) {
  state.stats = { ...state.stats, ...stats };
  const setText = (selector, value) => {
    const node = $(selector);
    if (node) node.textContent = formatNumber(value);
  };
  setText("#nav-vocab-count", state.stats.vocabulary);
  setText("#nav-due-count", state.stats.due);
}

async function refreshShellCounts() {
  try {
    const data = await api("/api/documents");
    state.documents = data.documents;
    updateShellCounts(data.stats);
  } catch (_error) {
    // A transient refresh failure should never interrupt reading or review.
  }
}

/* ─────────────────────────  Navigation  ───────────────────────── */

async function setView(view) {
  state.view = view;
  $$(".view").forEach((panel) => panel.classList.toggle("is-active", panel.dataset.viewPanel === view));
  const activeNav = view === "reader" ? "library" : view;
  $$(".nav-item").forEach((item) => item.classList.toggle("is-active", item.dataset.view === activeNav));
  if (view === "library") await loadDashboard();
  if (view === "vocabulary") await loadVocabulary();
  if (view === "review") await loadReviewQueue();
  if (view === "settings") await loadStatus();
}

/* ─────────────────────────  Library  ───────────────────────── */

async function loadDashboard() {
  try {
    const data = await api("/api/documents");
    state.documents = data.documents;
    updateShellCounts(data.stats);
    renderDocuments();
  } catch (error) {
    $("#document-list").innerHTML = emptyBlock("document", "书架暂时打不开", error.message);
    toast(error.message, "error");
  }
}

function renderDocuments() {
  const container = $("#document-list");
  if (!state.documents.length) {
    container.innerHTML = emptyBlock("document", "书架还是空的", "导入老师发的 Word 文稿，就能开始划词阅读。");
    return;
  }
  container.innerHTML = state.documents
    .map((doc, index) => {
      const progress = Math.round(Number(doc.progress || 0) * 100);
      const sequenceNumber = String(index + 1).padStart(2, "0");
      return `
        <article class="document-card" role="button" tabindex="0" data-open-doc="${doc.id}" style="animation-delay:${index * 55}ms">
          <div class="doc-cover">${sequenceNumber}</div>
          <div class="doc-main">
            <h3 class="doc-title">${esc(doc.title)}</h3>
            <div class="doc-meta">
              ${doc.is_demo ? "<span>示范文稿</span>" : `<span>${doc.source_type.toUpperCase()}</span>`}
              <span>${formatNumber(doc.word_count)} 个阿语词</span>
              ${doc.glossary_count ? `<span>${formatNumber(doc.glossary_count)} 条老师词表</span>` : ""}
              ${progress ? `<span>已读 ${progress}%</span>` : ""}
            </div>
            <div class="doc-progress"><span style="width:${progress}%"></span></div>
          </div>
          <div class="doc-actions">
            <button class="doc-action doc-rename" data-rename-doc="${doc.id}" aria-label="重命名 ${esc(doc.title)}" title="重命名">${icon("edit")}</button>
            ${
              doc.is_demo
                ? ""
                : `<button class="doc-action doc-delete" data-delete-doc="${doc.id}" aria-label="删除 ${esc(doc.title)}" title="删除文稿">${icon("trash")}</button>`
            }
            <span class="doc-open" aria-hidden="true">${icon("arrow-right")}</span>
          </div>
        </article>
      `;
    })
    .join("");
}

function emptyBlock(iconName, title, text) {
  return `
    <div class="empty-state">
      <div class="empty-orbit">${icon(iconName)}</div>
      <h3>${esc(title)}</h3>
      <p>${esc(text)}</p>
    </div>
  `;
}

async function uploadFile(file) {
  if (!file) return;
  const suffix = `.${file.name.split(".").pop().toLowerCase()}`;
  if (![".docx", ".pdf", ".ppt", ".pptx", ".png", ".jpg", ".jpeg", ".txt", ".md"].includes(suffix)) {
    toast("请选择 Word、PDF、PPTX、图片或文本文件。", "error");
    return;
  }
  if (file.size > 25 * 1024 * 1024) {
    toast("文件超过 25 MB，建议一次导入一篇文稿。", "error");
    return;
  }
  const form = new FormData();
  form.append("file", file);
  toast("正在读取原文和词表…", "success", 2200);
  try {
    const data = await api("/api/documents", { method: "POST", body: form });
    const doc = data.document;
    toast(
      doc.glossary_count
        ? `已导入，并识别到 ${doc.glossary_count} 条老师词表`
        : "文稿已导入，可以开始划词阅读",
      "success",
    );
    await refreshShellCounts();
    await openDocument(doc.id);
  } catch (error) {
    toast(error.message, "error", 5200);
  } finally {
    $("#file-input").value = "";
  }
}

async function deleteDocument(id) {
  const doc = state.documents.find((item) => Number(item.id) === Number(id));
  if (!doc) return;
  if (!window.confirm(`从书架删除《${doc.title}》？\n这份文稿导入的老师词表也会删除，生词卡不会受影响。`)) return;
  try {
    await api(`/api/documents/${id}`, { method: "DELETE" });
    toast("文稿已从书架移除");
    await loadDashboard();
  } catch (error) {
    toast(error.message, "error");
  }
}

async function renameDocument(id) {
  const doc = state.documents.find((item) => Number(item.id) === Number(id));
  if (!doc) return;
  const entered = window.prompt("重命名文稿", doc.title);
  if (entered === null) return;
  const title = entered.trim().replace(/\s+/g, " ");
  if (!title) {
    toast("文稿名称不能为空。", "error");
    return;
  }
  if (title === doc.title) return;
  if (title.length > 120) {
    toast("文稿名称请控制在 120 个字符以内。", "error");
    return;
  }
  try {
    await api(
      `/api/documents/${id}/title`,
      jsonOptions("PATCH", { title }),
    );
    toast("文稿已重命名");
    await loadDashboard();
  } catch (error) {
    toast(error.message, "error");
  }
}

/* ─────────────────────────  Reader  ───────────────────────── */

let progressTimer = 0;

async function openDocument(id) {
  const token = performance.now();
  state.currentDocument = { id, _token: token };
  $("#reader-doc-title").textContent = "正在打开文稿…";
  $("#reader-meta").innerHTML = "";
  $("#document-content").innerHTML = "";
  state.documentHighlights = [];
  resetLookup();
  state.view = "reader";
  $$(".view").forEach((panel) => panel.classList.toggle("is-active", panel.dataset.viewPanel === "reader"));
  $$(".nav-item").forEach((item) => item.classList.toggle("is-active", item.dataset.view === "library"));
  try {
    const data = await api(`/api/documents/${id}`);
    if (state.currentDocument?._token !== token) return;
    state.currentDocument = data.document;
    $("#reader-doc-title").textContent = data.document.title;
    $("#reader-meta").innerHTML = `
      <span class="meta-chip">${formatNumber(data.document.word_count)} 个阿语词</span>
      ${data.document.glossary_count ? `<span class="meta-chip">${formatNumber(data.document.glossary_count)} 条老师词表</span>` : ""}
      <span class="meta-chip">${data.document.is_demo ? "示范文稿" : data.document.source_type.toUpperCase()}</span>
    `;
    const content = $("#document-content");
    content.innerHTML = data.document.html;
    prepareDocumentBlocks();
    applyVocabularyHighlights(data.highlights || []);
    const stage = $("#paper-stage");
    window.requestAnimationFrame(() => {
      fitPptxBoxes();
      const range = Math.max(0, stage.scrollHeight - stage.clientHeight);
      stage.scrollTop = range * Number(data.document.progress || 0);
    });
    const doc = state.documents.find((item) => Number(item.id) === Number(data.document.id));
    if (doc) doc.last_opened_at = new Date().toISOString();
  } catch (error) {
    toast(error.message, "error", 5000);
    await setView("library");
  }
}

function prepareDocumentBlocks() {
  const content = $("#document-content");
  let index = 0;
  $$("p, h1, h2, h3, h4, blockquote, li", content).forEach((block) => {
    block.classList.add("source-paragraph");
    if (block.closest("td") && block.tagName === "P") {
      block.dataset.blockId = `b-${index++}`;
      return;
    }
    block.dataset.blockId = `b-${index++}`;
  });
  $$(".pdf-page-text", content).forEach((block) => {
    block.dataset.blockId = `b-${index++}`;
  });
}

function fitPptxBoxes() {
  const boxes = $$(
    ".pptx-text-box, .pptx-diagram-box, .pptx-ocr-block, .pptx-table-box",
    $("#document-content"),
  );
  for (const box of boxes) {
    let inner = box.querySelector(":scope > .pptx-fit-inner");
    if (!inner) {
      inner = document.createElement("div");
      inner.className = "pptx-fit-inner";
      while (box.firstChild) inner.appendChild(box.firstChild);
      box.appendChild(inner);
    }
    inner.style.transform = "none";
    const availableHeight = box.clientHeight;
    const requiredHeight = box.scrollHeight;
    if (!availableHeight || requiredHeight <= availableHeight + 1) continue;
    const scale = Math.max(0.28, Math.min(0.96, (availableHeight - 2) / requiredHeight));
    inner.style.transformOrigin = box.dir === "rtl" ? "top right" : "top left";
    inner.style.transform = `scale(${scale.toFixed(3)})`;
  }
}

const HIGHLIGHT_ARABIC_WORD = /[\u0621-\u063a\u0641-\u064a\u066e-\u06d3\u064b-\u065f\u0670\u0640\u06d6-\u06ed]+/g;
const ARABIC_DIACRITICS = /[\u064b-\u065f\u0670\u0640\u06d6-\u06ed]/g;

function normalizeHighlightForm(value) {
  return String(value || "")
    .normalize("NFC")
    .replace(ARABIC_DIACRITICS, "")
    .replace(/[أإآٱ]/g, "ا")
    .replace(/ى/g, "ي")
    .replace(/ئ/g, "ي")
    .replace(/ؤ/g, "و")
    .replace(/ة/g, "ه");
}

function highlightVariants(...forms) {
  const variants = new Set();
  for (const form of forms) {
    const normalized = normalizeHighlightForm(form);
    if (!normalized) continue;
    variants.add(normalized);
    if (normalized.startsWith("ال") && normalized.length > 4) {
      variants.add(normalized.slice(2));
    } else if (normalized.length > 2) {
      variants.add(`ال${normalized}`);
    }
  }
  return variants;
}

function applyVocabularyHighlights(items) {
  const content = $("#document-content");
  if (!content || !items?.length) return;

  for (const item of items) {
    const key = `${item.vocab_id}|${normalizeHighlightForm(item.selected_form)}`;
    if (state.documentHighlights.some((rule) => rule._key === key)) continue;
    state.documentHighlights.push({
      ...item,
      _key: key,
      _variants: highlightVariants(
        item.selected_form,
        item.lemma_diacritized,
        item.lemma,
        ...(item.extra_token_norms || []),
      ),
    });
  }

  const registry = new Map();
  for (const rule of state.documentHighlights) {
    for (const variant of rule._variants) {
      if (!registry.has(variant)) registry.set(variant, rule);
    }
  }
  if (!registry.size) return;

  const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      if (!node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
      if (node.parentElement?.closest(".vocab-highlight")) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  const textNodes = [];
  while (walker.nextNode()) textNodes.push(walker.currentNode);

  for (const node of textNodes) {
    const text = node.nodeValue;
    const matches = [];
    HIGHLIGHT_ARABIC_WORD.lastIndex = 0;
    let match;
    while ((match = HIGHLIGHT_ARABIC_WORD.exec(text))) {
      const rule = registry.get(normalizeHighlightForm(match[0]));
      if (rule) {
        matches.push({ start: match.index, end: match.index + match[0].length, rule });
      }
    }
    if (!matches.length) continue;

    const fragment = document.createDocumentFragment();
    let cursor = 0;
    for (const item of matches) {
      if (item.start < cursor) continue;
      fragment.append(document.createTextNode(text.slice(cursor, item.start)));
      const mark = document.createElement("mark");
      mark.className = "vocab-highlight";
      mark.dataset.vocabId = item.rule.vocab_id;
      mark.title = item.rule.meaning_zh
        ? `已收藏：${item.rule.meaning_zh}`
        : "已收藏到生词本";
      mark.textContent = text.slice(item.start, item.end);
      fragment.append(mark);
      cursor = item.end;
    }
    fragment.append(document.createTextNode(text.slice(cursor)));
    node.parentNode.replaceChild(fragment, node);
  }
}

function lookupMatchesSaved(lookup) {
  const variants = highlightVariants(
    lookup?.selection,
    lookup?.lemma,
    lookup?.lemma_diacritized,
  );
  return state.documentHighlights.some((rule) =>
    [...variants].some((variant) => rule._variants.has(variant)),
  );
}

function resetLookup() {
  state.selection = null;
  state.lookup = null;
  state.lookupSaved = false;
  state.lookupDepth = "quick";
  state.candidateIndex = null;
  state.aiPending = null;
  state.deepError = null;
  if (state.lookupController) state.lookupController.abort();
  showLookupState("empty");
  setLookupBadge("本地词形", false);
}

function showLookupState(name) {
  ["empty", "loading", "result"].forEach((key) => {
    $(`#lookup-${key}`).hidden = key !== name;
  });
}

function setLookupBadge(text, active = true) {
  const badge = $("#lookup-engine-badge");
  badge.innerHTML = `<i></i> ${esc(text)}`;
  badge.style.opacity = active ? "1" : "0.78";
}

const ARABIC_LETTER = /[\u0621-\u063a\u0641-\u064a\u066e-\u06d3]/;
const TRIM_PUNCTUATION = /^[\s،؛؟.!?…:：,«»"'“”()\[\]{}]+|[\s،؛؟.!?…:：,«»"'“”()\[\]{}]+$/g;
const SENTENCE_END = new Set([".", "!", "?", "؟", "۔", "…", "\n", "\r"]);

function sentenceAround(blockText, start, length) {
  const leftBound = Math.max(0, start - 240);
  let sentenceStart = start;
  for (let index = start - 1; index >= leftBound; index -= 1) {
    if (SENTENCE_END.has(blockText[index])) {
      sentenceStart = index + 1;
      break;
    }
  }
  const rightBound = Math.min(blockText.length - 1, start + length + 260);
  let sentenceEnd = blockText.length;
  for (let index = start + length; index <= rightBound; index += 1) {
    if (SENTENCE_END.has(blockText[index])) {
      sentenceEnd = index + 1;
      break;
    }
  }
  return blockText.slice(sentenceStart, sentenceEnd).replace(/\s+/g, " ").trim();
}

function rectangleOverlapArea(left, right) {
  const width = Math.max(
    0,
    Math.min(left.right, right.right) - Math.max(left.left, right.left),
  );
  const height = Math.max(
    0,
    Math.min(left.bottom, right.bottom) - Math.max(left.top, right.top),
  );
  return width * height;
}

function capturePdfWordSelection(selection, range, content) {
  const pageText = range.commonAncestorContainer.nodeType === Node.TEXT_NODE
    ? range.commonAncestorContainer.parentElement?.closest(".pdf-page-text")
    : range.commonAncestorContainer.closest?.(".pdf-page-text");
  if (!pageText) return null;
  const selectionRects = Array.from(range.getClientRects()).filter(
    (rect) => rect.width > 0 && rect.height > 0,
  );
  if (!selectionRects.length) return null;

  const selectedWords = [];
  for (const word of pageText.querySelectorAll(".pdf-word")) {
    if (!range.intersectsNode(word)) continue;
    const wordRect = word.getBoundingClientRect();
    const wordArea = Math.max(1, wordRect.width * wordRect.height);
    const covered = selectionRects.reduce(
      (total, rect) => total + rectangleOverlapArea(wordRect, rect),
      0,
    );
    if (covered / wordArea >= 0.55) selectedWords.push(word);
  }
  if (!selectedWords.length) return null;

  // Snap the native selection to complete PDF word boxes. This removes a
  // partially touched first letter from the next word.
  const firstWord = selectedWords[0];
  const lastWord = selectedWords[selectedWords.length - 1];
  if (firstWord.firstChild && lastWord.firstChild) {
    const snapped = document.createRange();
    snapped.setStart(firstWord.firstChild, 0);
    snapped.setEnd(lastWord.firstChild, lastWord.firstChild.nodeValue.length);
    selection.removeAllRanges();
    selection.addRange(snapped);
  }

  const surface = selectedWords
    .map((word) => word.textContent)
    .join(" ")
    .replace(TRIM_PUNCTUATION, "")
    .trim();
  if (!surface || !ARABIC_LETTER.test(surface)) return null;

  const blockText = pageText.textContent;
  let offset = 0;
  for (const word of pageText.querySelectorAll(".pdf-word")) {
    if (word === firstWord) break;
    offset += word.textContent.length + 1;
  }
  const context = sentenceAround(blockText, offset, surface.length) || surface;
  return {
    surface,
    sentence: context,
    documentId: state.currentDocument?.id || null,
  };
}

function captureSelection() {
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed || !selection.rangeCount) return;
  const range = selection.getRangeAt(0);
  const content = $("#document-content");
  if (!content.contains(range.commonAncestorContainer)) return;
  if (content.querySelector(".pdf-page-text")) {
    const pdfSelection = capturePdfWordSelection(selection, range, content);
    if (pdfSelection) {
      if (pdfSelection.surface.length > 500) {
        toast("一次选中的内容太长，请选一个词、搭配或一句话。", "error");
        return;
      }
      state.selection = pdfSelection;
      performLookup(state.selection);
      return;
    }
  }
  const raw = selection.toString().replace(/\u00a0/g, " ").trim();
  const surface = raw.replace(TRIM_PUNCTUATION, "").trim();
  if (!surface || !ARABIC_LETTER.test(surface)) return;
  if (surface.length > 500) {
    toast("一次选中的内容太长，请选一个词、搭配或一句话。", "error");
    return;
  }
  const startElement = range.startContainer.nodeType === Node.TEXT_NODE
    ? range.startContainer.parentElement
    : range.startContainer;
  const block = startElement?.closest("[data-block-id]");
  let context = surface;
  if (block && content.contains(block) && block.contains(range.endContainer)) {
    const blockText = block.textContent;
    try {
      const before = document.createRange();
      before.selectNodeContents(block);
      before.setEnd(range.startContainer, range.startOffset);
      const offset = before.toString().length;
      context = sentenceAround(blockText, offset, range.toString().length);
    } catch (_error) {
      const index = blockText.indexOf(surface);
      if (index >= 0) context = sentenceAround(blockText, index, surface.length);
    }
  }
  if (!context) context = surface;
  state.selection = { surface, sentence: context, documentId: state.currentDocument?.id || null };
  performLookup(state.selection);
}

async function performLookup(selection, options = {}) {
  if (state.lookupController) state.lookupController.abort();
  const controller = new AbortController();
  state.lookupController = controller;
  state.lookup = null;
  state.lookupSaved = false;
  state.lookupDepth = "quick";
  state.candidateIndex =
    options.candidateIndex === undefined || options.candidateIndex === null
      ? null
      : Math.max(0, Number.parseInt(options.candidateIndex, 10) || 0);
  state.aiPending = null;
  state.deepError = null;
  showLookupState("loading");
  setLookupBadge("本地分析中", true);
  try {
    const payload = {
      selection: selection.surface,
      document_id: selection.documentId,
    };
    if (state.candidateIndex !== null) {
      payload.candidate_index = state.candidateIndex;
    }
    const data = await api(
      options.rememberCandidate ? "/api/morphology/override" : "/api/lookup",
      {
      ...jsonOptions("POST", payload),
      signal: controller.signal,
      },
    );
    if (state.lookupController !== controller) return;
    state.lookup = data.result;
    state.candidateIndex = data.result.selected_candidate_index ?? 0;
    state.lookupSaved = lookupMatchesSaved(data.result);
    $("#lookup-result").scrollTop = 0;
    if (state.lookup.ai?.configured) {
      state.aiPending = "quick";
      renderLookupResult();
      await requestExplanation(selection, "quick", controller);
    } else {
      renderLookupResult();
    }
  } catch (error) {
    if (error.name === "AbortError") return;
    if (state.lookupController !== controller) return;
    setLookupBadge("分析中断", false);
    $("#lookup-result").innerHTML = `
      <div class="result-enter">
        <div class="ai-warning">${icon("close")}<span>${esc(error.message)}</span></div>
        <button class="btn btn-soft btn-block" data-lookup-retry>${icon("review")} 重新查询</button>
      </div>
    `;
    showLookupState("result");
  }
}

async function requestExplanation(selection, depth, controller, candidateIndex = state.candidateIndex) {
  const isDeep = depth === "deep";
  state.aiPending = depth;
  if (isDeep) {
    state.deepError = null;
    renderLookupResult();
  }
  try {
    const data = await api("/api/explain", {
      ...jsonOptions("POST", {
        selection: selection.surface,
        sentence: selection.sentence,
        document_id: selection.documentId,
        depth,
        candidate_index: candidateIndex,
      }),
      signal: controller.signal,
    });
    if (state.lookupController !== controller) return;
    const result = data.result;
    if (isDeep && (!result.ai?.used || result.ai?.error)) {
      state.aiPending = null;
      state.deepError = result.ai?.error || "深入讲解暂时没有返回。";
      renderLookupResult();
      toast(state.deepError, "error");
      return;
    }
    state.lookup = result;
    state.lookupDepth = depth;
    state.aiPending = null;
    state.deepError = null;
    renderLookupResult();
  } catch (error) {
    if (error.name === "AbortError") return;
    if (state.lookupController !== controller) return;
    state.aiPending = null;
    if (isDeep) {
      state.deepError = error.message;
      renderLookupResult();
      toast(error.message, "error");
    } else if (state.lookup) {
      state.lookup.ai = {
        ...(state.lookup.ai || {}),
        used: false,
        configured: true,
        error: error.message,
      };
      renderLookupResult();
    }
  }
}

async function requestDeepExplanation() {
  if (!state.selection || state.aiPending === "deep") return;
  if (state.lookupController) state.lookupController.abort();
  const controller = new AbortController();
  state.lookupController = controller;
  await requestExplanation(state.selection, "deep", controller, state.candidateIndex);
}

function requestSavedLookupRetry() {
  if (!state.selection) return;
  const depth = state.lookupDepth || "quick";
  if (depth === "deep") {
    requestDeepExplanation();
  } else {
    performLookup(state.selection, { candidateIndex: state.candidateIndex });
  }
}

const POS_SHORT = {
  noun: "名词",
  verb: "动词",
  adj: "形容词",
  adv: "副词",
  prep: "介词",
  conj: "连词",
  pron: "代词",
  part: "虚词",
  num: "数词",
};

function factChip(label, value, arabic = false) {
  if (!value) return "";
  return `<span class="fact-chip ${arabic ? "is-root" : ""}"><b>${esc(label)}</b><span>${esc(value)}</span></span>`;
}

function renderMorphology(lookup) {
  const candidates = lookup.morphology?.candidates || [];
  if (lookup.kind !== "word" || candidates.length < 2) return "";
  const selectedIndex = Number(lookup.selected_candidate_index ?? state.candidateIndex ?? 0);
  const options = candidates
    .map((candidate, index) => {
      const arabic = candidate.lemma_diacritized || candidate.lemma;
      const pos = candidate.pos_zh || POS_SHORT[candidate.pos] || candidate.pos || "";
      const selected = index === selectedIndex;
      return `
        <button type="button" class="morph-option ${selected ? "is-selected" : ""}"
          data-candidate-index="${index}" aria-pressed="${selected ? "true" : "false"}">
          <span class="morph-option-ar" dir="rtl" lang="ar">${esc(arabic)}</span>
          <span class="morph-option-meta">${esc(pos)}${candidate.root ? ` · ${esc(candidate.root)}` : ""}</span>
          <span class="morph-option-check">${selected ? icon("check") : ""}</span>
        </button>
      `;
    })
    .join("");
  return `
    <details class="morph-picker" ${selectedIndex > 0 ? "open" : ""}>
      <summary>
        <span>${lookup.override_applied ? `已记住词形候选 ${selectedIndex + 1}` : "词形不对？选择 CAMeL 候选"}</span>
        <small>${candidates.length} 项</small>
        ${icon("cheveron-down")}
      </summary>
      <div class="morph-options">
        <p>选择后，原形、词根、词性和 AI 解释都会按你的选择重新生成。</p>
        <div class="morph-option-list">${options}</div>
      </div>
    </details>
  `;
}

function renderLookupResult() {
  const lookup = state.lookup;
  if (!lookup) return;
  const resultNode = $("#lookup-result");
  const previousScroll = resultNode.scrollTop;
  const ai = lookup.ai || {};
  const isAi = Boolean(ai.used);
  const pendingDepth = state.aiPending;
  let badgeText = "本地结果";
  if (pendingDepth === "quick") badgeText = "快速讲解 · 生成中";
  else if (pendingDepth === "deep") badgeText = "深入讲解 · 生成中";
  else if (isAi) {
    badgeText = ai.cached
      ? ai.depth === "deep" ? "深入讲解 · 已缓存" : "快速讲解 · 已缓存"
      : ai.depth === "deep" ? "深入讲解 · AI" : "快速讲解 · AI";
  }
  setLookupBadge(badgeText, Boolean(lookup.meaning_zh) || isAi);
  const selected = lookup.selection || state.selection?.surface || "";
  const kind = lookup.kind || "word";
  const displayWord =
    kind === "word"
      ? lookup.lemma_diacritized || lookup.lemma || selected
      : selected;
  const sourceIsTeacher = ["teacher", "teacher_ai"].includes(lookup.source_kind);
  const sourceLabel = lookup.source_label || (lookup.meaning_zh ? "本地词库" : "本地词形分析");
  const confidenceMap = { high: "判断明确", medium: "需要结合语境", low: "有不确定性" };
  const confidence = lookup.confidence || "medium";
  const generalMeaning = lookup.dictionary_zh || "";
  const generalSource =
    lookup.general_meaning_source ||
    (generalMeaning && !isAi ? "local_dictionary" : "");
  const contextMeaning =
    lookup.context_meaning_zh ||
    (isAi || !generalMeaning ? lookup.meaning_zh : "") ||
    "";
  const lemma = lookup.lemma_diacritized || lookup.lemma || "";
  const facts = [];
  if (kind !== "sentence") {
    if (lookup.part_of_speech) facts.push(factChip("词性", lookup.part_of_speech));
    if (lookup.root) facts.push(factChip("词根", lookup.root, true));
  }
  const usageNotes = lookup.usage_notes || [];
  const collocations = lookup.collocations || [];
  const examples = lookup.examples || [];
  const caveats = lookup.caveats || [];
  const hasSentenceInfo = lookup.sentence_translation || lookup.grammar_note;
  const warnings = [];
  if (ai.error) warnings.push(`AI 讲解暂时没有返回：${ai.error} 已先显示可靠的本地结果。`);
  else if (!ai.configured && !lookup.meaning_zh) warnings.push("当前只完成了本地词形分析。老师词表和内置词库都未收录这个词，配置讲解模型后才能判断本句中的中文意思。");
  else if (!ai.configured && lookup.meaning_zh) warnings.push("当前显示的是本地词库释义。接入讲解模型后，还能判断本句语境、补充搭配和例句。");
  const pendingHtml = pendingDepth
    ? `
      <div class="ai-pending-card ${pendingDepth === "deep" ? "is-deep" : ""}">
        <span class="ai-pending-orbit"></span>
        <span class="ai-pending-copy">
          <strong>${pendingDepth === "deep" ? "正在生成深入讲解" : "正在生成快速解释"}</strong>
          <span>${pendingDepth === "deep" ? "补充搭配、例句、整句翻译与语法；本地结果可以先继续用。" : "默认只解释眼前的语境义、一条用法和一个例句。"}</span>
        </span>
      </div>
    `
    : "";
  const starHtml = lookup.meaning_zh
    ? `
      <button class="star-btn ${state.lookupSaved ? "is-saved" : ""}" data-lookup-save
        aria-label="${state.lookupSaved ? "已收藏到生词本" : "收藏到生词本"}"
        aria-pressed="${state.lookupSaved ? "true" : "false"}"
        title="${state.lookupSaved ? "已收藏" : "收藏到生词本"}">
        ${icon("star")}
      </button>
    `
    : "";
  const generalHtml = generalMeaning
    ? `
      <div class="meaning-block is-general">
        <div class="meaning-label">
          <span>${generalSource === "local_dictionary" ? "词典释义" : "常用释义"}</span>
          <span>${generalSource === "local_dictionary" ? "原义" : "AI 概括"}</span>
        </div>
        <h4>${esc(generalMeaning)}</h4>
      </div>
    `
    : "";
  const contextHtml = contextMeaning
    ? `
      <div class="meaning-block is-context">
        <div class="meaning-label">
          <span>${kind === "sentence" ? "整句理解" : "本句中的意思"}</span>
          <span>IN CONTEXT</span>
        </div>
        <h4>${esc(contextMeaning)}</h4>
      </div>
    `
    : "";
  let actions = "";
  if (lookup.meaning_zh) {
    const canDeepen =
      ai.configured &&
      isAi &&
      ai.depth === "quick" &&
      !ai.error &&
      pendingDepth !== "deep";
    actions = [
        ai.error
          ? `<button class="text-action" data-lookup-retry>重试快速解释</button>`
          : canDeepen
          ? `<button class="text-action" data-explain-deep>深入解释</button>`
          : "",
        !isAi && !ai.configured ? `<button class="text-action" data-go-settings>配置讲解</button>` : "",
      ].filter(Boolean).join("");
  } else if (ai.error) {
    actions = `
      <button class="text-action" data-lookup-retry>重试快速解释</button>
      <button class="text-action" data-go-settings>检查设置</button>
    `;
  } else if (!ai.configured) {
    actions = `<button class="text-action" data-go-settings>配置语境讲解</button>`;
  }

  resultNode.innerHTML = `
    <div class="result-enter">
      <div class="result-source-line">
        <span class="source-tag ${sourceIsTeacher ? "is-teacher" : ""}">${esc(sourceLabel)}</span>
        <span class="confidence is-${esc(confidence)}"><i></i>${esc(confidenceMap[confidence] || confidenceMap.medium)}</span>
      </div>

      <div class="result-word ${kind === "sentence" ? "is-sentence" : ""}">
        ${starHtml}
        <span class="arabic" dir="rtl" lang="ar">${esc(displayWord)}</span>
        ${facts.length ? `<div class="word-facts">${facts.join("")}</div>` : ""}
      </div>

      ${warnings.map((warning) => `<div class="ai-warning">${icon("sparkles")}<span>${esc(warning)}</span></div>`).join("")}

      ${renderMorphology(lookup)}

      ${
        generalHtml || contextHtml
          ? `${generalHtml}${contextHtml}`
          : `
            <div class="local-fallback">
              ${
                ai.configured
                  ? `老师词表和内置词库都没有收录${kind === "word" ? "这个单词" : "这段原文"}，因此这里不猜中文意思。已保留可靠的本地${kind === "word" ? "词形" : "选区"}信息，正在由 AI 结合本句补充。`
                  : `已识别出${kind === "word" ? "可能的原形、词根和词性" : "这段原文"}，但本地词库中没有可靠的中文释义。配置讲解模型后，它会结合当前句子给出解释。`
              }
            </div>
          `
      }

      ${pendingHtml}

      ${
        usageNotes.length
          ? `
            <section class="result-section">
              <div class="result-section-title">用法提醒</div>
              <ul class="usage-list">${usageNotes.map((note) => `<li>${esc(note)}</li>`).join("")}</ul>
            </section>
          `
          : ""
      }

      ${
        collocations.length
          ? `
            <section class="result-section">
              <div class="result-section-title">常用搭配</div>
              <div class="collocation-list">
                ${collocations
                  .map(
                    (item) => `
                      <div class="collocation">
                        <span class="ar" dir="rtl" lang="ar">${esc(item.arabic)}</span>
                        <span class="zh">${esc(item.chinese)}</span>
                      </div>
                    `,
                  )
                  .join("")}
              </div>
            </section>
          `
          : ""
      }

      ${
        examples.length
          ? `
            <section class="result-section">
              <div class="result-section-title">放回例句</div>
              ${examples
                .map(
                  (item) => `
                    <div class="example-card">
                      <span class="ar" dir="rtl" lang="ar">${esc(item.arabic)}</span>
                      <span class="zh">${esc(item.chinese)}</span>
                    </div>
                  `,
                )
                .join("")}
            </section>
          `
          : ""
      }

      ${
        hasSentenceInfo
          ? `
            <details class="sentence-panel" ${kind === "sentence" ? "open" : ""}>
              <summary>${icon("eye")} 展开整句理解与语法${icon("cheveron-down")}</summary>
              <div class="sentence-panel-body">
                ${lookup.sentence_translation ? `<p>${esc(lookup.sentence_translation)}</p>` : ""}
                ${lookup.grammar_note ? `<p class="grammar-note">${esc(lookup.grammar_note)}</p>` : ""}
              </div>
            </details>
          `
          : ""
      }

      ${
        caveats.length
          ? `<div class="caveat-box">${caveats.map((item) => esc(item)).join("<br>")}</div>`
          : ""
      }

      ${actions ? `<div class="result-actions">${actions}</div>` : ""}
    </div>
  `;
  showLookupState("result");
  resultNode.scrollTop = previousScroll;
}

async function saveCurrentLookup(button) {
  const lookup = state.lookup;
  if (!lookup || state.lookupSaved) return;
  const canonicalMeaning = lookup.dictionary_zh || lookup.meaning_zh || "";
  button.disabled = true;
  button.classList.add("is-saving");
  if (!button.classList.contains("star-btn")) {
    button.textContent = "正在收藏…";
  }
  try {
    const saved = await api(
      "/api/vocabulary",
      jsonOptions("POST", {
        selected: lookup.selection,
        lemma: lookup.lemma || lookup.selection,
        lemma_diacritized: lookup.lemma_diacritized || "",
        root: lookup.root || "",
        part_of_speech: lookup.part_of_speech || "",
        meaning_zh: canonicalMeaning,
        document_id: state.currentDocument?.id || null,
        sentence: state.selection?.sentence || "",
        usage: {
          notes: lookup.usage_notes || [],
          collocations: lookup.collocations || [],
          examples: lookup.examples || [],
          context_meaning_zh: lookup.context_meaning_zh || (lookup.ai?.used ? lookup.meaning_zh : ""),
        },
      }),
    );
    state.lookupSaved = true;
    applyVocabularyHighlights([
      {
        vocab_id: saved.id,
        selected_form: lookup.selection,
        lemma: lookup.lemma,
        lemma_diacritized: lookup.lemma_diacritized,
        meaning_zh: canonicalMeaning,
        status: "new",
      },
    ]);
    renderLookupResult();
    toast("已收藏，原文中的这个词已高亮");
    await refreshShellCounts();
  } catch (error) {
    toast(error.message, "error");
    renderLookupResult();
  }
}

/* ─────────────────────────  Vocabulary  ───────────────────────── */

let vocabSearchTimer = 0;

async function loadVocabulary() {
  const params = new URLSearchParams();
  if (state.vocabSearch) params.set("search", state.vocabSearch);
  if (state.vocabFilter !== "all") params.set("status", state.vocabFilter);
  try {
    const data = await api(`/api/vocabulary?${params.toString()}`);
    state.vocabularyItems = data.items;
    renderVocabStats(data.stats);
    renderVocabulary(data.items);
    updateShellCounts({
      vocabulary: data.stats.total,
      due: data.stats.due,
    });
  } catch (error) {
    $("#vocab-grid").innerHTML = emptyBlock("vocab", "生词本暂时打不开", error.message);
    toast(error.message, "error");
  }
}

function renderVocabStats(stats) {
  const cards = [
    { label: "全部词条", value: stats.total, icon: "vocab", tone: "mint" },
    { label: "现在到期", value: stats.due, icon: "clock", tone: "gold" },
    { label: "正在学习", value: stats.learning + stats.new, icon: "leaf", tone: "blue" },
    { label: "已经掌握", value: stats.mastered, icon: "check", tone: "coral" },
  ];
  $("#vocab-stats").innerHTML = cards
    .map(
      (card) => `
        <div class="stat-card">
          <span class="stat-icon is-${card.tone}">${icon(card.icon)}</span>
          <div class="stat-copy"><strong>${formatNumber(card.value)}</strong><span>${card.label}</span></div>
        </div>
      `,
    )
    .join("");
}

function renderVocabulary(items) {
  const grid = $("#vocab-grid");
  if (!items.length) {
    const filtered = state.vocabSearch || state.vocabFilter !== "all";
    grid.innerHTML = emptyBlock(
      filtered ? "search" : "vocab",
      filtered ? "没有符合条件的词" : "生词本还是空的",
      filtered
        ? "换个关键词或筛选条件试试。"
        : "阅读时选中一个词，点词卡右上角的星标。它会连同当时的原句一起留在这里。",
    );
    return;
  }
  const statusLabel = { new: "新词", learning: "学习中", mastered: "已掌握" };
  grid.innerHTML = items
    .map((item, index) => {
      const arabic = item.lemma_diacritized || item.lemma;
      const contextMeaning = item.usage?.context_meaning_zh || "";
      const facts = [
        item.pos ? `<span class="fact-chip"><b>词性</b><span>${esc(item.pos)}</span></span>` : "",
        item.root ? `<span class="fact-chip is-root"><b>词根</b><span>${esc(item.root)}</span></span>` : "",
        item.encounter_count > 1 ? `<span class="fact-chip"><b>遇见</b><span>${item.encounter_count} 次</span></span>` : "",
      ]
        .filter(Boolean)
        .join("");
      return `
        <article class="vocab-card" style="animation-delay:${Math.min(index, 8) * 40}ms">
          <div class="vocab-topline">
            <span class="vocab-status is-${esc(item.status)}"><i></i>${statusLabel[item.status] || esc(item.status)}</span>
            <button class="vocab-delete" data-delete-vocab="${item.id}" aria-label="删除 ${esc(item.lemma)}" title="从生词本删除">${icon("trash")}</button>
          </div>
          <span class="vocab-arabic" dir="rtl" lang="ar">${esc(arabic)}</span>
          <p class="vocab-meaning">${esc(item.meaning_zh)}</p>
          <div class="vocab-facts">${facts}</div>
          ${
            item.source_sentence || contextMeaning
              ? `
                <details class="vocab-context-details">
                  <summary><span>查看句中用法</span>${icon("cheveron-down")}</summary>
                  <div class="vocab-context-body">
                    ${
                      contextMeaning
                        ? `<div class="vocab-context-meaning"><b>本句中的意思</b><p>${esc(contextMeaning)}</p></div>`
                        : ""
                    }
                    ${
                      item.source_sentence
                        ? `<div class="vocab-context" dir="rtl" lang="ar">${esc(item.source_sentence)}</div>`
                        : ""
                    }
                  </div>
                </details>
              `
              : `<div class="vocab-context is-empty">还没有保存阅读原句</div>`
          }
          <div class="vocab-foot">
            <span>下次复习 · ${esc(formatDue(item.due_at))}</span>
            <span>${item.reps ? `已复习 ${item.reps} 次` : "尚未复习"}</span>
          </div>
        </article>
      `;
    })
    .join("");
}

async function deleteVocab(id) {
  const item = state.vocabularyItems?.find((entry) => Number(entry.id) === Number(id));
  if (!window.confirm(`从生词本删除“${item?.lemma || "这个词"}”？\n它的复习进度和相遇记录也会一起删除。`)) return;
  try {
    await api(`/api/vocabulary/${id}`, { method: "DELETE" });
    toast("已从生词本移除");
    await loadVocabulary();
  } catch (error) {
    toast(error.message, "error");
  }
}

/* ─────────────────────────  Review  ───────────────────────── */

async function loadReviewQueue() {
  state.review.loading = true;
  $("#review-stage").innerHTML = `
    <div class="review-card-wrap"><div class="review-card">
      <div class="lookup-loading">
        <div class="skeleton skeleton-arabic"></div>
        <div class="skeleton skeleton-title"></div>
        <div class="skeleton skeleton-line"></div>
      </div>
    </div></div>
  `;
  try {
    const data = await api("/api/review/queue");
    state.review = {
      items: data.items,
      index: 0,
      initial: data.items.length,
      reviewed: 0,
      dueCount: data.due_count,
      nextDueAt: data.next_due_at,
      loading: false,
    };
    renderReview();
  } catch (error) {
    state.review.loading = false;
    $("#review-stage").innerHTML = emptyBlock("review", "暂时无法读取复习队列", error.message);
    toast(error.message, "error");
  }
}

function renderReview() {
  const review = state.review;
  const stage = $("#review-stage");
  if (!review.items.length || review.index >= review.items.length) {
    const completed = review.reviewed > 0;
    $(".review-progress-copy strong").textContent = completed
      ? `${review.reviewed} / ${review.reviewed}`
      : "0 / 0";
    $("#review-progress-bar").style.width = completed ? "100%" : "0%";
    const nextCopy = review.nextDueAt ? `下一张将在 ${formatDue(review.nextDueAt)}到期。` : "生词本里暂时没有等待复习的卡片。";
    stage.innerHTML = `
      <div class="review-complete">
        <div class="complete-mark">${icon(completed ? "check" : "clock")}</div>
        <span class="tiny-label">${completed ? "SESSION COMPLETE" : "ALL CLEAR FOR NOW"}</span>
        <h2>${completed ? "这一轮，读进心里了。" : "今天没有到期卡片"}</h2>
        <p>${completed ? "你已经完成本轮回忆。每张卡的下次出现时间，都根据刚才的判断重新安排好了。" : nextCopy}</p>
        <div class="hero-actions" style="margin-top:0">
          <button class="btn btn-primary" data-go-view="library">${icon("library")} 回到阅读</button>
          <button class="btn btn-ghost" data-go-view="vocabulary">查看生词本</button>
        </div>
      </div>
    `;
    return;
  }
  const item = review.items[review.index];
  const reviewed = review.reviewed || 0;
  const total = Math.max(review.initial, reviewed + 1);
  $(".review-progress-copy strong").textContent = `${reviewed} / ${total}`;
  $("#review-progress-bar").style.width = `${(reviewed / total) * 100}%`;
  const arabic = item.lemma_diacritized || item.lemma;
  const isPhrase = arabic.includes(" ");
  const facts = [
    item.pos ? `<span class="fact-chip"><b>词性</b><span>${esc(item.pos)}</span></span>` : "",
    item.root ? `<span class="fact-chip is-root"><b>词根</b><span>${esc(item.root)}</span></span>` : "",
    item.reps ? `<span class="fact-chip"><b>已复习</b><span>${item.reps} 次</span></span>` : `<span class="fact-chip"><b>状态</b><span>初见</span></span>`,
  ]
    .filter(Boolean)
    .join("");
  stage.innerHTML = `
    <div class="review-card-wrap">
      <article class="review-card" data-review-card data-vocab-id="${item.id}">
        <div class="review-card-top">
          <span class="tiny-label">ACTIVE RECALL · 先回忆，再翻面</span>
          <span class="review-count">${String(review.index + 1).padStart(2, "0")} / ${String(review.initial).padStart(2, "0")}</span>
        </div>
        <div class="review-prompt">
          <div class="review-word ${isPhrase ? "is-phrase" : ""}" dir="rtl" lang="ar">${esc(arabic)}</div>
          <div class="review-hint">${icon("eye-off")} 先在心里说出意思与一个用法</div>
        </div>
        <div class="review-answer">
          <div class="review-answer-main">
            <strong>${esc(item.meaning_zh)}</strong>
            <div class="review-answer-meta">${facts}</div>
          </div>
          ${
            item.source_sentence
              ? `<div class="review-context" dir="rtl" lang="ar">${esc(item.source_sentence)}</div>`
              : ""
          }
        </div>
        <div class="review-controls">
          <button class="btn btn-primary reveal-btn" data-review-reveal>${icon("eye")} 翻面看释义</button>
          <div class="rating-row">
            <button class="rating-btn rating-again" data-rating="again"><strong>忘记了</strong><span>约 ${Math.max(1, Math.round((10 / 1440) * 24 * 60))} 分钟后</span></button>
            <button class="rating-btn rating-hard" data-rating="hard"><strong>有点模糊</strong><span>约半天后再见</span></button>
            <button class="rating-btn rating-good" data-rating="good"><strong>想起来了</strong><span>按节奏拉长间隔</span></button>
            <button class="rating-btn rating-easy" data-rating="easy"><strong>很熟悉</strong><span>更快进入长期记忆</span></button>
          </div>
        </div>
      </article>
    </div>
  `;
}

async function rateReview(rating, button) {
  const card = $("[data-review-card]");
  if (!card || button.disabled) return;
  const vocabId = card.dataset.vocabId;
  $$(".rating-btn", card).forEach((btn) => {
    btn.disabled = true;
    btn.style.opacity = btn === button ? "1" : "0.45";
  });
  try {
    const data = await api(`/api/review/${vocabId}`, jsonOptions("POST", { rating }));
    const wrapper = card.closest(".review-card-wrap");
    wrapper.style.transition = "opacity .22s ease, transform .3s ease";
    wrapper.style.opacity = "0";
    wrapper.style.transform = "translateY(-12px) scale(.985)";
    window.setTimeout(async () => {
      state.review.index += 1;
      state.review.reviewed += 1;
      await refreshShellCounts();
      renderReview();
    }, 230);
    const intervalText = formatInterval(data.result.interval_days);
    if (rating === "again") toast(`没关系，安排 ${intervalText}再见`, "success", 2200);
  } catch (error) {
    toast(error.message, "error");
    $$(".rating-btn", card).forEach((btn) => {
      btn.disabled = false;
      btn.style.opacity = "1";
    });
  }
}

/* ─────────────────────────  Settings  ───────────────────────── */

async function loadStatus() {
  try {
    const data = await api("/api/status");
    state.status = data.analyzer;
    state.appVersion = data.version || null;
    if (state.appVersion) {
      $("#settings-current-version").textContent = `v${state.appVersion}`;
    }
    applyAIStatus(data.ai);
    applyAnalyzerStatus(data.analyzer);
  } catch (error) {
    $("#engine-status").classList.add("is-offline");
    $("#engine-status strong").textContent = "状态检查失败";
    $("#engine-description").textContent = error.message;
  }
}

function updateDownloadUrl(info) {
  return info?.asset?.download_url || info?.release_url || "";
}

function renderUpdateResult(info, { manual = false } = {}) {
  state.updateInfo = info;
  const statusNode = $("#update-status");
  const downloadLink = $("#settings-download-update");
  if (info.status === "update_available") {
    const version = info.latest_version || "";
    statusNode.textContent = `发现新版本 v${version}，当前版本为 v${info.current_version}。`;
    const url = updateDownloadUrl(info);
    downloadLink.hidden = !url;
    if (url) downloadLink.href = url;
    if (manual || !state.updateBannerDismissed) {
      $("#update-banner-title").textContent = `发现新版本 v${version}`;
      $("#update-banner-text").textContent = "包含近期问题修复与功能改进，可直接下载安装包覆盖更新。";
      const bannerLink = $("#update-banner-download");
      bannerLink.href = url || info.release_url || "#";
      $("#update-banner").hidden = false;
    }
    return;
  }
  downloadLink.hidden = true;
  if (info.status === "up_to_date") {
    statusNode.textContent = `当前已是最新版本 v${info.current_version}。`;
    if (manual) toast("当前已是最新版本");
    return;
  }
  statusNode.textContent = info.message || "暂时无法检查更新。";
  if (manual) toast(statusNode.textContent, "error");
}

async function checkForUpdates({ manual = false } = {}) {
  const button = $("#check-update-btn");
  if (manual) {
    button.disabled = true;
    button.textContent = "正在检查…";
  }
  try {
    const info = await api(`/api/update/check${manual ? "?force=1" : ""}`);
    renderUpdateResult(info, { manual });
  } catch (error) {
    if (manual) toast(error.message, "error");
    else $("#update-status").textContent = "暂时无法检查更新，不影响本地使用。";
  } finally {
    if (manual) {
      button.disabled = false;
      button.textContent = "检查更新";
    }
  }
}

function applyAIStatus(ai) {
  const dot = $("#nav-ai-dot");
  dot.classList.toggle("is-online", Boolean(ai.configured));
  dot.title = ai.configured ? "AI 语境讲解已启用" : "AI 未配置";
  const badge = $("#settings-ai-badge");
  badge.textContent = ai.configured ? "已启用" : "未配置";
  badge.classList.toggle("is-online", Boolean(ai.configured));
  $("#ai-base-url").value = ai.base_url || "";
  $("#ai-quick-model").value = ai.quick_model || "";
  $("#ai-deep-model").value = ai.deep_model || "";
  const keyInput = $("#ai-api-key");
  keyInput.value = "";
  keyInput.placeholder = ai.has_key ? `已保存 ${ai.key_hint}，留空保持不变` : "sk-…";
  $("#key-status").textContent = ai.has_key ? `本机已保存 ${ai.key_hint}` : "仅保存在本机数据库";
}

function applyAnalyzerStatus(analyzer) {
  const box = $("#engine-status");
  box.classList.toggle("is-offline", !analyzer.available);
  $("strong", box).textContent = analyzer.available ? "词形引擎就绪" : "本地词形引擎未启用";
  $("span", box).textContent = analyzer.engine || "CAMeL Tools";
  const description = $("#engine-description");
  if (analyzer.available) {
    description.textContent = "词形分析完全在本机运行，负责给出原形、词根、词性以及前后缀分析候选。";
  } else {
    description.textContent = `首次运行需要安装 CAMeL Tools 与 MSA 数据。当前信息：${analyzer.error || "未安装"}`;
  }
}

async function saveAISettings({ quiet = false } = {}) {
  const payload = {
    base_url: $("#ai-base-url").value.trim(),
    quick_model: $("#ai-quick-model").value.trim(),
    deep_model: $("#ai-deep-model").value.trim(),
    api_key: $("#ai-api-key").value.trim(),
  };
  const data = await api("/api/settings/ai", jsonOptions("POST", payload));
  applyAIStatus(data.settings);
  if (!quiet) toast("讲解模型设置已保存");
  return data.settings;
}

async function handleAISettingsSubmit(event) {
  event.preventDefault();
  const button = $("#save-ai-btn");
  const original = button.textContent;
  button.disabled = true;
  button.textContent = "正在保存…";
  try {
    await saveAISettings();
  } catch (error) {
    toast(error.message, "error");
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}

async function handleAITest() {
  const button = $("#test-ai-btn");
  const result = $("#ai-test-result");
  button.disabled = true;
  result.className = "form-result";
  result.textContent = "先保存，再发送一条很短的测试…";
  try {
    await saveAISettings({ quiet: true });
    const data = await api("/api/settings/ai/test", { method: "POST" });
    result.className = "form-result is-success";
    result.textContent = `连接成功：${data.message || "模型已响应"}`;
    await loadStatus();
  } catch (error) {
    result.className = "form-result is-error";
    result.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

/* ─────────────────────────  Events  ───────────────────────── */

function openFilePicker() {
  $("#file-input").click();
}

function bindEvents() {
  $$("button[data-view]").forEach((button) => {
    button.addEventListener("click", () => setView(button.dataset.view));
  });
  $("#hero-import-btn").addEventListener("click", openFilePicker);
  $("#file-input").addEventListener("change", (event) => uploadFile(event.target.files[0]));
  $("#open-demo-btn").addEventListener("click", () => {
    const demo = state.documents.find((doc) => doc.is_demo);
    if (demo) openDocument(demo.id);
  });
  $("#reader-back-btn").addEventListener("click", () => setView("library"));

  $("#document-list").addEventListener("click", (event) => {
    const rename = event.target.closest("[data-rename-doc]");
    if (rename) {
      event.stopPropagation();
      renameDocument(rename.dataset.renameDoc);
      return;
    }
    const remove = event.target.closest("[data-delete-doc]");
    if (remove) {
      event.stopPropagation();
      deleteDocument(remove.dataset.deleteDoc);
      return;
    }
    const card = event.target.closest("[data-open-doc]");
    if (card) openDocument(card.dataset.openDoc);
  });
  $("#document-list").addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const card = event.target.closest("[data-open-doc]");
    if (card) {
      event.preventDefault();
      openDocument(card.dataset.openDoc);
    }
  });

  const documentContent = $("#document-content");
  let selectionTimer = 0;
  const scheduleSelection = () => {
    window.clearTimeout(selectionTimer);
    selectionTimer = window.setTimeout(captureSelection, 70);
  };
  documentContent.addEventListener("mouseup", scheduleSelection);
  documentContent.addEventListener("click", (event) => {
    const pdfWord = event.target.closest(".pdf-word");
    if (!pdfWord) return;
    const currentSelection = window.getSelection();
    if (currentSelection && !currentSelection.isCollapsed) return;
    const range = document.createRange();
    range.selectNodeContents(pdfWord);
    currentSelection.removeAllRanges();
    currentSelection.addRange(range);
    captureSelection();
  });
  documentContent.addEventListener("keyup", (event) => {
    if (event.shiftKey || event.key === "Shift") scheduleSelection();
  });

  $("#paper-stage").addEventListener(
    "scroll",
    () => {
      if (!state.currentDocument?.id) return;
      const stage = $("#paper-stage");
      const max = Math.max(1, stage.scrollHeight - stage.clientHeight);
      const progress = Math.min(1, Math.max(0, stage.scrollTop / max));
      state.currentDocument.progress = progress;
      window.clearTimeout(progressTimer);
      progressTimer = window.setTimeout(async () => {
        try {
          await api(`/api/documents/${state.currentDocument.id}/progress`, jsonOptions("PATCH", { progress }));
        } catch (_error) {
          // Reading progress is opportunistic; do not disturb the reader for a failed save.
        }
      }, 850);
    },
    { passive: true },
  );

  $("#lookup-result").addEventListener("click", (event) => {
    const candidate = event.target.closest("[data-candidate-index]");
    if (candidate && state.selection) {
      const candidateIndex = Number.parseInt(candidate.dataset.candidateIndex, 10) || 0;
      if (candidateIndex !== state.candidateIndex) {
        performLookup(state.selection, { candidateIndex, rememberCandidate: true });
      }
      return;
    }
    const save = event.target.closest("[data-lookup-save]");
    if (save) {
      saveCurrentLookup(save);
      return;
    }
    if (event.target.closest("[data-go-settings]")) {
      setView("settings");
      return;
    }
    if (event.target.closest("[data-explain-deep]")) {
      requestDeepExplanation();
      return;
    }
    if (event.target.closest("[data-lookup-retry]") && state.selection) {
      requestSavedLookupRetry();
    }
  });

  $("#vocab-search").addEventListener("input", (event) => {
    state.vocabSearch = event.target.value.trim();
    window.clearTimeout(vocabSearchTimer);
    vocabSearchTimer = window.setTimeout(loadVocabulary, 240);
  });
  $("#vocab-filters").addEventListener("click", (event) => {
    const chip = event.target.closest("[data-status]");
    if (!chip) return;
    state.vocabFilter = chip.dataset.status;
    $$(".filter-chip", $("#vocab-filters")).forEach((item) => item.classList.toggle("is-active", item === chip));
    loadVocabulary();
  });
  $("#vocab-grid").addEventListener("click", (event) => {
    const remove = event.target.closest("[data-delete-vocab]");
    if (remove) deleteVocab(remove.dataset.deleteVocab);
  });

  $("#review-stage").addEventListener("click", (event) => {
    const viewButton = event.target.closest("[data-go-view]");
    if (viewButton) {
      setView(viewButton.dataset.goView);
      return;
    }
    const reveal = event.target.closest("[data-review-reveal]");
    if (reveal) {
      reveal.closest(".review-card")?.classList.add("is-revealed");
      return;
    }
    const rating = event.target.closest("[data-rating]");
    if (rating) rateReview(rating.dataset.rating, rating);
  });
  document.addEventListener("keydown", (event) => {
    if (state.view !== "review" || ["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) return;
    const card = $("[data-review-card]");
    if (!card) return;
    if (event.code === "Space" && !card.classList.contains("is-revealed")) {
      event.preventDefault();
      card.classList.add("is-revealed");
      return;
    }
    const keyMap = { "1": "again", "2": "hard", "3": "good", "4": "easy" };
    const rating = keyMap[event.key];
    if (rating && card.classList.contains("is-revealed")) {
      const button = $(`[data-rating="${rating}"]`, card);
      if (button) rateReview(rating, button);
    }
  });

  $("#ai-settings-form").addEventListener("submit", handleAISettingsSubmit);
  $("#test-ai-btn").addEventListener("click", handleAITest);
  $("#check-update-btn").addEventListener("click", () => checkForUpdates({ manual: true }));
  $("#update-banner-dismiss").addEventListener("click", () => {
    state.updateBannerDismissed = true;
    $("#update-banner").hidden = true;
  });

  bindDragAndDrop();
  let pptxResizeTimer = 0;
  window.addEventListener("resize", () => {
    window.clearTimeout(pptxResizeTimer);
    pptxResizeTimer = window.setTimeout(fitPptxBoxes, 120);
  });
}

function bindDragAndDrop() {
  const overlay = $("#drag-overlay");
  const dropHint = $("#library-dropzone");
  let depth = 0;
  const hasFiles = (event) => Array.from(event.dataTransfer?.types || []).includes("Files");
  window.addEventListener("dragenter", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    depth += 1;
    overlay.classList.add("is-visible");
    dropHint?.classList.add("is-dragging");
  });
  window.addEventListener("dragover", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
  });
  window.addEventListener("dragleave", (event) => {
    if (!depth) return;
    depth = Math.max(0, depth - 1);
    if (!depth) {
      overlay.classList.remove("is-visible");
      dropHint?.classList.remove("is-dragging");
    }
  });
  window.addEventListener("drop", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    depth = 0;
    overlay.classList.remove("is-visible");
    dropHint?.classList.remove("is-dragging");
    const file = event.dataTransfer.files?.[0];
    if (file) uploadFile(file);
  });
}

async function init() {
  initParticles();
  bindEvents();
  await Promise.all([loadDashboard(), loadStatus()]);
  checkForUpdates();
}

init();

