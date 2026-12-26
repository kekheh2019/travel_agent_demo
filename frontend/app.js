const entryPanel = document.getElementById("entryPanel");
const prefillForm = document.getElementById("prefillForm");
const backToEntryBtn = document.getElementById("backToEntryBtn");
const messageList = document.getElementById("messageList");
const composer = document.getElementById("composer");
const messageInput = document.getElementById("messageInput");
const sendBtn = document.getElementById("sendBtn");
const slotList = document.getElementById("slotList");
const stageLabel = document.getElementById("stageLabel");
const progressBar = document.getElementById("progressBar");
const progressText = document.getElementById("progressText");
const personaCard = document.getElementById("personaCard");
const personaBody = document.getElementById("personaBody");
const memoryTitle = document.getElementById("memoryTitle");
const memoryTabs = document.getElementById("memoryTabs");
const demandTab = document.getElementById("demandTab");
const personaTab = document.getElementById("personaTab");
const demandHead = document.getElementById("demandHead");
const newChatBtn = document.getElementById("newChatBtn");
const evalBtn = document.getElementById("evalBtn");
const exportBtn = document.getElementById("exportBtn");
const evalBar = document.getElementById("evalBar");
const overallComment = document.getElementById("overallComment");
const saveEvalBtn = document.getElementById("saveEvalBtn");
const backToChatBtn = document.getElementById("backToChatBtn");
const historyList = document.getElementById("historyList");
const toast = document.getElementById("toast");
const confirmBox = document.getElementById("confirmBox");
const confirmText = document.getElementById("confirmText");
const confirmOk = document.getElementById("confirmOk");
const confirmCancel = document.getElementById("confirmCancel");
let pendingDelete = null;
const peerStatus = document.getElementById("peerStatus");
const workspace = document.getElementById("workspace");
const panelToggle = document.getElementById("panelToggle");
const PANEL_KEY = "travel_agent_panel_open";
const SESSION_KEY = "travel_agent_session_id";

let sessionId = "";
let busy = false;
let evalMode = false;
let currentMessages = [];
let currentNotebook = {};
let currentReviewSlots = [];
let memoryView = "demand";
let personaReady = false;

initPanelToggle();

const startDateInput = document.getElementById("startDate");
const endDateInput = document.getElementById("endDate");
const daysInput = document.getElementById("daysInput");
const daysHint = document.getElementById("daysHint");
const originProvince = document.getElementById("originProvince");
const originCity = document.getElementById("originCity");
const destProvince = document.getElementById("destProvince");
const destCity = document.getElementById("destCity");
const extraNotes = document.getElementById("extraNotes");
const startPrefillBtn = document.getElementById("startPrefillBtn");
const prefillWaitHint = document.getElementById("prefillWaitHint");

initRegionSelectors();
startDateInput.addEventListener("change", refreshTripDays);
endDateInput.addEventListener("change", refreshTripDays);

document.querySelectorAll(".entry-card").forEach((card) => {
  card.addEventListener("click", () => {
    if (busy) return;
    if (card.dataset.mode === "new") {
      startSession("new");
    } else {
      entryPanel.classList.add("hidden");
      prefillForm.classList.remove("hidden");
    }
  });
});

backToEntryBtn.addEventListener("click", () => {
  if (busy) return;
  prefillForm.classList.add("hidden");
  entryPanel.classList.remove("hidden");
});

prefillForm.addEventListener("submit", (event) => {
  event.preventDefault();
  if (busy) return;
  const fields = collectPrefillFields();
  if (startDateInput.value && endDateInput.value && endDateInput.value < startDateInput.value) {
    showToast("结束时间不能早于出发时间");
    return;
  }
  const hasValue = Object.values(fields).some((value) => String(value).trim());
  if (!hasValue) {
    showToast("请至少填写一项前期需求");
    return;
  }
  startSession("prefill", fields);
});

composer.addEventListener("submit", async (event) => {
  event.preventDefault();
  await submitCurrentMessage();
});

messageInput.addEventListener("keydown", async (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    await submitCurrentMessage();
  }
});

newChatBtn.addEventListener("click", () => {
  startNewConversation();
});

evalBtn.addEventListener("click", () => {
  openEvalMode();
});

exportBtn.addEventListener("click", () => {
  exportCurrentReview();
});

saveEvalBtn.addEventListener("click", () => {
  saveCurrentReview();
});

backToChatBtn.addEventListener("click", () => {
  closeEvalMode();
});

confirmCancel.addEventListener("click", () => {
  closeConfirm();
});

confirmOk.addEventListener("click", () => {
  confirmDelete();
});

panelToggle.addEventListener("click", () => {
  const collapsed = workspace.classList.toggle("panel-collapsed");
  syncPanelToggle(!collapsed);
  localStorage.setItem(PANEL_KEY, collapsed ? "0" : "1");
});

demandTab.addEventListener("click", () => {
  memoryView = "demand";
  syncMemoryPane();
});

personaTab.addEventListener("click", () => {
  memoryView = "persona";
  syncMemoryPane();
});

/** 右侧栏同一时间只显示需求或画像，评价时固定看需求。 */
function syncMemoryPane() {
  const canSwitch = personaReady && !evalMode;
  if (!canSwitch) {
    memoryView = "demand";
  }
  const showingPersona = canSwitch && memoryView === "persona";
  memoryTitle.classList.toggle("hidden", canSwitch);
  memoryTabs.classList.toggle("hidden", !canSwitch);
  demandHead.classList.toggle("hidden", showingPersona);
  slotList.classList.toggle("hidden", showingPersona);
  personaCard.classList.toggle("hidden", !showingPersona);
  demandTab.classList.toggle("active", !showingPersona);
  personaTab.classList.toggle("active", showingPersona);
  demandTab.setAttribute("aria-selected", showingPersona ? "false" : "true");
  personaTab.setAttribute("aria-selected", showingPersona ? "true" : "false");
}

/** 右侧需求进度可以收起，也可以再打开。默认展开，方便验收。 */
function initPanelToggle() {
  const saved = localStorage.getItem(PANEL_KEY);
  const open = saved !== "0";
  workspace.classList.toggle("panel-collapsed", !open);
  syncPanelToggle(open);
}

function syncPanelToggle(open) {
  panelToggle.setAttribute("aria-expanded", open ? "true" : "false");
  panelToggle.title = open ? "收起需求进度" : "打开需求进度";
}

function collectPrefillFields() {
  refreshTripDays();
  return {
    start_date: formatDateText(startDateInput.value),
    end_date: formatDateText(endDateInput.value),
    days: daysInput.value.trim(),
    origin: formatPlace(originProvince.value, originCity.value),
    destination: formatPlace(destProvince.value, destCity.value),
    extra_notes: extraNotes.value.trim(),
  };
}

/** 把省市两级收成客人能看懂的地名，比如上海、成都。 */
function formatPlace(province, city) {
  if (city) return city;
  if (province) return province;
  return "";
}

/** 日期控件是 2027-01-05，展示时改成 2027/1/5。 */
function formatDateText(value) {
  if (!value) return "";
  const [year, month, day] = value.split("-").map((part) => String(Number(part)));
  if (!year || !month || !day) return value;
  return `${year}/${month}/${day}`;
}

/** 旅游天数按出发当天和结束当天都算进去，1月5日到1月10日就是 6 天。 */
function refreshTripDays() {
  const start = startDateInput.value;
  const end = endDateInput.value;
  if (!start || !end) {
    daysInput.value = "";
    daysHint.textContent = "选好起止日期后，会自动算出一共几天。";
    return;
  }
  const startTime = new Date(`${start}T00:00:00`);
  const endTime = new Date(`${end}T00:00:00`);
  const diff = Math.round((endTime - startTime) / 86400000) + 1;
  if (diff <= 0) {
    daysInput.value = "";
    daysHint.textContent = "结束时间需要晚于或等于出发时间。";
    return;
  }
  daysInput.value = String(diff);
  daysHint.textContent = `共 ${diff} 天`;
}

function initRegionSelectors() {
  const regions = window.CHINA_REGIONS || [];
  [originProvince, destProvince].forEach((select) => {
    regions.forEach((region) => {
      const option = document.createElement("option");
      option.value = region.name;
      option.textContent = region.name;
      select.appendChild(option);
    });
  });
  originProvince.addEventListener("change", () => fillCities(originProvince, originCity));
  destProvince.addEventListener("change", () => fillCities(destProvince, destCity));
}

function fillCities(provinceSelect, citySelect) {
  const province = provinceSelect.value;
  citySelect.innerHTML = "";
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = province ? "选择城市" : "先选省份";
  citySelect.appendChild(placeholder);
  const region = (window.CHINA_REGIONS || []).find((item) => item.name === province);
  if (!region) {
    citySelect.disabled = true;
    return;
  }
  region.cities.forEach((city) => {
    const option = document.createElement("option");
    option.value = city;
    option.textContent = city;
    citySelect.appendChild(option);
  });
  citySelect.disabled = false;
  if (region.cities.length === 1) {
    citySelect.value = region.cities[0];
  }
}

async function submitCurrentMessage() {
  const text = messageInput.value.trim();
  if (!text || !sessionId || busy) return;
  messageInput.value = "";
  autoResize();
  await sendMessage(text);
}

async function startSession(mode, prefillFields = null) {
  if (busy) return;
  setBusy(true, mode === "prefill" ? "正在整理前期需求…" : "正在接入对话…");
  setPrefillSubmitting(mode === "prefill");
  setEntrySubmitting(true);
  try {
    const data = await request("/api/sessions", {
      method: "POST",
      body: JSON.stringify({
        mode,
        prefill_fields: prefillFields,
      }),
    });
    sessionId = data.session_id;
    localStorage.setItem(SESSION_KEY, sessionId);
    showChatView();
    peerStatus.textContent = "正在整理出行需求";
    render(data);
    await refreshHistoryList();
    messageInput.focus();
  } catch (error) {
    showToast(error.message);
  } finally {
    setPrefillSubmitting(false);
    setEntrySubmitting(false);
    setBusy(false);
  }
}

/** 前期需求提交后，按钮和表单先锁住，避免连点出两段对话。 */
function setPrefillSubmitting(flag) {
  startPrefillBtn.disabled = flag;
  startPrefillBtn.textContent = flag ? "正在整理…" : "进入对话并核对";
  backToEntryBtn.disabled = flag;
  prefillWaitHint.classList.toggle("hidden", !flag);
  prefillForm.querySelectorAll("input, select, textarea").forEach((el) => {
    if (el.id === "daysInput") return;
    if (el.id === "originCity" || el.id === "destCity") {
      if (flag) {
        el.dataset.wasDisabled = el.disabled ? "1" : "0";
        el.disabled = true;
      } else {
        el.disabled = el.dataset.wasDisabled === "1";
      }
      return;
    }
    el.disabled = flag;
  });
}

function setEntrySubmitting(flag) {
  document.querySelectorAll(".entry-card").forEach((card) => {
    card.disabled = flag;
  });
}

async function sendMessage(text) {
  setBusy(true, "对方正在输入…");
  appendGuestPending(text);
  showTyping();
  try {
    const data = await request(`/api/sessions/${sessionId}/chat`, {
      method: "POST",
      body: JSON.stringify({ message: text }),
    });
    render(data);
    await refreshHistoryList();
  } catch (error) {
    showToast(error.message);
  } finally {
    hideTyping();
    setBusy(false);
    messageInput.focus();
  }
}

function render(data) {
  currentMessages = data.messages || [];
  currentNotebook = data.notebook || {};
  currentReviewSlots = [];
  renderMessages(currentMessages);
  renderNotebook(currentNotebook);
}

function renderMessages(messages) {
  messageList.innerHTML = "";
  messageList.appendChild(createTimeChip(evalMode ? "正在评价，不能继续聊天" : "开始咨询"));
  messages.forEach((item, index) => {
    const seq = item.seq ?? index;
    messageList.appendChild(createBubble(item.role, item.content, seq, item.comment || ""));
  });
  messageList.scrollTop = messageList.scrollHeight;
}

function appendGuestPending(text) {
  hideTyping();
  messageList.appendChild(createBubble("guest", text));
  messageList.scrollTop = messageList.scrollHeight;
}

function showTyping() {
  hideTyping();
  const row = createBubble("assistant", "正在输入...");
  row.classList.add("typing");
  row.id = "typingRow";
  messageList.appendChild(row);
  messageList.scrollTop = messageList.scrollHeight;
}

function hideTyping() {
  const typing = document.getElementById("typingRow");
  if (typing) typing.remove();
}

function createBubble(role, content, seq = 0, comment = "") {
  const isGuest = role === "guest";
  const row = document.createElement("div");
  row.className = `bubble-row ${isGuest ? "guest" : "assistant"}`;
  const avatar = document.createElement("div");
  avatar.className = `avatar ${isGuest ? "guest-avatar" : "advisor-avatar"}`;
  avatar.textContent = isGuest ? "我" : "满";
  const body = document.createElement("div");
  body.className = "bubble-eval";
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = content;
  body.appendChild(bubble);
  if (evalMode && !isGuest) {
    const input = document.createElement("textarea");
    input.className = "msg-comment";
    input.dataset.seq = String(seq);
    input.placeholder = "评价这句回话，可不填";
    input.value = comment;
    body.appendChild(input);
  }
  row.appendChild(avatar);
  row.appendChild(body);
  return row;
}

function createTimeChip(text) {
  const chip = document.createElement("div");
  chip.className = "time-chip";
  chip.textContent = text;
  return chip;
}

function renderNotebook(notebook, reviewSlots) {
  const known = notebook.known_count || 0;
  const total = notebook.total_count || 9;
  stageLabel.textContent = notebook.stage_label || "尚未开始";
  progressBar.style.width = `${Math.round((known / total) * 100)}%`;
  progressText.textContent = `${known} / ${total} 项已齐`;

  slotList.innerHTML = "";
  const slots = reviewSlots || notebook.slots || defaultSlots();
  slots.forEach((slot) => {
    const item = document.createElement("li");
    item.className = `slot-item ${slot.status}${slot.current ? " current" : ""}`;
    const statusText = {
      empty: "未收集",
      partial: "待补全",
      filled: "已记住",
    }[slot.status] || slot.status;
    item.innerHTML = `
      <div class="slot-title">
        <span>${slot.order}. ${slot.title}</span>
        <span class="slot-status">${statusText}</span>
      </div>
      <div class="slot-display">${slot.display || "还没问到"}</div>
      <div class="slot-meta">${[slot.source, slot.evidence ? "依据：" + slot.evidence : "", slot.missing_hint].filter(Boolean).join(" · ")}</div>
    `;
    if (evalMode) {
      const input = document.createElement("textarea");
      input.className = "slot-comment";
      input.dataset.slotId = String(slot.id);
      input.placeholder = "评价这项需求收集，可不填";
      input.value = slot.comment || "";
      item.appendChild(input);
    }
    slotList.appendChild(item);
  });

  if (notebook.persona) {
    personaReady = true;
    const persona = notebook.persona;
    personaBody.innerHTML = `
      <p><strong>出行类型：</strong>${persona.travel_type || "还不明确"}</p>
      <p><strong>更在意：</strong>${(persona.focus || []).join("、") || "还不明确"}</p>
      <p><strong>节奏：</strong>${persona.pace || "还不明确"}</p>
      <p><strong>消费感觉：</strong>${persona.budget_feel || "还不明确"}</p>
      <p><strong>特别提醒：</strong>${(persona.special_notes || []).join("、") || "暂无"}</p>
      <p><strong>依据：</strong>${(persona.evidence || []).join("；") || "暂无"}</p>
      <p><strong>跟进建议：</strong>${persona.sales_tip || "暂无"}</p>
    `;
  } else {
    personaReady = false;
    personaBody.innerHTML = "";
  }
  syncMemoryPane();
}

function defaultSlots() {
  const titles = [
    "出发时间、结束时间、行程天数",
    "出行人数、人群年龄",
    "想去的目的地及景点",
    "旅行偏好",
    "出发地、结束后的返程地",
    "往返大交通",
    "酒店标准、房间数量",
    "用车要求",
    "导游或人文景区讲解",
  ];
  return titles.map((title, index) => ({
    order: index + 1,
    title,
    status: "empty",
    display: "",
    source: "",
    missing_hint: "",
    current: false,
  }));
}

async function request(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "请求失败，请稍后重试");
  }
  return data;
}

function setBusy(flag, statusText) {
  busy = flag;
  if (sessionId) {
    messageInput.disabled = flag;
    sendBtn.disabled = flag;
  }
  if (statusText) {
    peerStatus.textContent = statusText;
  } else if (sessionId) {
    peerStatus.textContent = "正在整理出行需求";
  }
}

function showToast(text) {
  toast.textContent = text;
  toast.classList.remove("hidden");
  setTimeout(() => toast.classList.add("hidden"), 2600);
}

function autoResize() {
  messageInput.style.height = "40px";
  messageInput.style.height = `${Math.min(messageInput.scrollHeight, 120)}px`;
}

messageInput.addEventListener("input", autoResize);
renderNotebook({});
refreshHistoryList();
restoreLastSession();

function showChatView() {
  evalMode = false;
  entryPanel.classList.add("hidden");
  prefillForm.classList.add("hidden");
  messageList.classList.remove("hidden");
  composer.classList.remove("hidden");
  evalBar.classList.add("hidden");
  syncEvalButtons();
}

function showEntryView() {
  evalMode = false;
  messageList.classList.add("hidden");
  composer.classList.add("hidden");
  evalBar.classList.add("hidden");
  prefillForm.classList.add("hidden");
  entryPanel.classList.remove("hidden");
  peerStatus.textContent = "定制旅行顾问";
  renderNotebook({});
  syncEvalButtons();
}

function startNewConversation() {
  if (busy) return;
  setPrefillSubmitting(false);
  setEntrySubmitting(false);
  sessionId = "";
  currentMessages = [];
  localStorage.removeItem(SESSION_KEY);
  showEntryView();
  refreshHistoryList();
  showToast("已新建对话，左边还能看到以前的记录");
}

function syncEvalButtons() {
  const show = Boolean(sessionId);
  evalBtn.classList.toggle("hidden", !show);
  exportBtn.classList.toggle("hidden", !show);
  evalBtn.textContent = evalMode ? "评价中" : "评价";
  workspace.classList.toggle("evaluating", evalMode);
}

async function openEvalMode() {
  if (!sessionId || busy) return;
  try {
    const data = await request(`/api/sessions/${sessionId}/review`);
    evalMode = true;
    currentMessages = data.messages || [];
    currentNotebook = data.notebook || currentNotebook;
    currentReviewSlots = data.slots || [];
    overallComment.value = data.overall || "";
    composer.classList.add("hidden");
    evalBar.classList.remove("hidden");
    peerStatus.textContent = "正在评价这段对话";
    workspace.classList.remove("panel-collapsed");
    syncPanelToggle(true);
    memoryView = "demand";
    renderMessages(currentMessages);
    renderNotebook(currentNotebook, currentReviewSlots);
    syncEvalButtons();
  } catch (error) {
    showToast(error.message);
  }
}

function closeEvalMode() {
  if (!sessionId) return;
  showChatView();
  peerStatus.textContent = "正在整理出行需求";
  renderMessages(currentMessages);
  renderNotebook(currentNotebook);
  messageInput.focus();
}

function collectReviewPayload() {
  const comments = [];
  document.querySelectorAll(".msg-comment").forEach((input) => {
    comments.push({
      seq: Number(input.dataset.seq),
      comment: input.value.trim(),
    });
  });
  const slotComments = [];
  document.querySelectorAll(".slot-comment").forEach((input) => {
    slotComments.push({
      id: input.dataset.slotId,
      comment: input.value.trim(),
    });
  });
  return {
    overall: overallComment.value.trim(),
    comments,
    slot_comments: slotComments,
  };
}

async function saveCurrentReview() {
  if (!sessionId) return;
  try {
    const data = await request(`/api/sessions/${sessionId}/review`, {
      method: "PUT",
      body: JSON.stringify(collectReviewPayload()),
    });
    currentMessages = data.messages || [];
    currentNotebook = data.notebook || currentNotebook;
    currentReviewSlots = data.slots || [];
    overallComment.value = data.overall || "";
    renderMessages(currentMessages);
    renderNotebook(currentNotebook, currentReviewSlots);
    await refreshHistoryList();
    showToast("评价已保存");
  } catch (error) {
    showToast(error.message);
  }
}

async function exportCurrentReview() {
  if (!sessionId) {
    showToast("请先选择一段对话");
    return;
  }
  try {
    if (evalMode) {
      await request(`/api/sessions/${sessionId}/review`, {
        method: "PUT",
        body: JSON.stringify(collectReviewPayload()),
      });
    }
    const response = await fetch(`/api/sessions/${sessionId}/export`);
    if (!response.ok) {
      throw new Error("导出失败，请稍后重试");
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `chat-review-${sessionId.slice(0, 8)}.txt`;
    link.click();
    URL.revokeObjectURL(url);
    showToast("已导出 TXT");
  } catch (error) {
    showToast(error.message);
  }
}

function deleteSession(targetId, title) {
  if (busy) return;
  pendingDelete = { sessionId: targetId, title };
  confirmText.textContent = `确定删除「${title}」吗？删除后不能恢复。`;
  confirmBox.classList.remove("hidden");
}

function closeConfirm() {
  pendingDelete = null;
  confirmBox.classList.add("hidden");
}

async function confirmDelete() {
  if (!pendingDelete) return;
  const targetId = pendingDelete.sessionId;
  closeConfirm();
  try {
    await request(`/api/sessions/${targetId}`, { method: "DELETE" });
    if (sessionId === targetId) {
      sessionId = "";
      localStorage.removeItem(SESSION_KEY);
      showEntryView();
    }
    await refreshHistoryList();
    showToast("对话已删除");
  } catch (error) {
    showToast(error.message);
  }
}

async function refreshHistoryList() {
  try {
    const data = await request("/api/sessions");
    renderHistory(data.items || []);
  } catch (error) {
    historyList.innerHTML = `<p class="history-empty">${error.message}</p>`;
  }
}

function renderHistory(items) {
  historyList.innerHTML = "";
  if (!items.length) {
    historyList.innerHTML = `<p class="history-empty">还没有对话记录。</p>`;
    return;
  }
  items.forEach((item) => {
    const row = document.createElement("div");
    row.className = `history-item${item.session_id === sessionId ? " current" : ""}`;

    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "history-open";
    openBtn.innerHTML = `
      <strong>${item.title}</strong>
      <span>${item.preview}</span>
      <span>${formatHistoryTime(item.updated_at)} · ${item.known_count} / 9 项已齐</span>
      ${item.has_evaluation ? `<span class="history-eval">已评价</span>` : ""}
    `;
    openBtn.addEventListener("click", () => {
      if (evalMode) closeEvalMode();
      resumeSession(item.session_id);
    });

    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "history-delete";
    deleteBtn.textContent = "删除";
    deleteBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      deleteSession(item.session_id, item.title);
    });

    row.appendChild(openBtn);
    row.appendChild(deleteBtn);
    historyList.appendChild(row);
  });
}

function formatHistoryTime(value) {
  if (!value) return "";
  return value.replace("T", " ").slice(0, 16);
}

async function resumeSession(targetId) {
  if (busy) return;
  setBusy(true, "正在打开历史对话…");
  try {
    const data = await request(`/api/sessions/${targetId}`);
    sessionId = data.session_id;
    localStorage.setItem(SESSION_KEY, sessionId);
    showChatView();
    peerStatus.textContent = "正在整理出行需求";
    render(data);
    await refreshHistoryList();
    messageInput.focus();
  } catch (error) {
    showToast(error.message);
  } finally {
    setBusy(false);
  }
}

async function restoreLastSession() {
  const savedId = localStorage.getItem(SESSION_KEY);
  if (!savedId) return;
  try {
    const data = await request(`/api/sessions/${savedId}`);
    sessionId = data.session_id;
    showChatView();
    peerStatus.textContent = "正在整理出行需求";
    render(data);
    await refreshHistoryList();
  } catch (error) {
    localStorage.removeItem(SESSION_KEY);
  }
}
