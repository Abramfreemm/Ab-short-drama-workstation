/* Independent local workbench: plain browser JS, same-origin API only. */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const sizes = ['大远景', '远景', '全景', '中景', '近景', '特写', '大特写'];
  const angles = ['平视', '俯拍', '仰拍', '侧面', '过肩', '主观', '背面'];
  const movements = ['固定', '缓推', '后拉', '横移', '跟拍', '小弧环绕'];
  const subjectKinds = ['person', 'reaction', 'prop', 'speaker', 'listener', 'pair', 'environment'];
  const historyState = {data: null, pending: false};
  const state = {project: null, book: null, shot: null, preview: null, history: [], busy: false, proposal: null, generation: null};

  const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => (
    {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[char]
  ));
  const status = (text) => { $('connection').textContent = text; };
  const announce = (text) => {
    const box = $('message');
    box.hidden = !text;
    box.textContent = text || '';
  };
  const busy = (value) => {
    state.busy = value;
    document.querySelectorAll('button, select, input').forEach((el) => { el.disabled = value; });
    if (!value) syncButtons();
  };
  const syncButtons = () => {
    $('export-book').disabled = !state.book;
    $('export-project').disabled = !state.project;
    $('load-shot').disabled = !state.book;
    $('refresh').disabled = state.busy;
  };
  async function api(path, options = {}) {
    const init = {credentials: 'same-origin', ...options, headers: {...(options.headers || {})}};
    if (init.body && !init.headers['Content-Type']) init.headers['Content-Type'] = 'application/json';
    if (init.body && typeof init.body !== 'string') init.body = JSON.stringify(init.body);
    const response = await fetch(path, init);
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      const error = new Error(payload?.error?.message || `请求失败（${response.status}）`);
      error.status = response.status;
      throw error;
    }
    return payload;
  }
  function fillSelect(select, values, firstLabel = null) {
    select.replaceChildren();
    if (firstLabel !== null) {
      const option = document.createElement('option');
      option.value = '';
      option.textContent = firstLabel;
      select.append(option);
    }
    values.forEach(([value, label]) => {
      const option = document.createElement('option');
      option.value = value;
      option.textContent = label;
      select.append(option);
    });
  }
  function wireChoices() {
    fillSelect($('edit-size'), sizes.map((value) => [value, value]), '保持当前');
    fillSelect($('edit-angle'), angles.map((value) => [value, value]), '保持当前');
    fillSelect($('edit-movement'), movements.map((value) => [value, value]), '保持当前');
    fillSelect($('edit-subject-kind'), subjectKinds.map((value) => [value, value]), '不改主体');
  }
  async function loadProjects() {
    busy(true);
    announce('');
    try {
      const data = await api('/v1/projects');
      const select = $('project-select');
      select.replaceChildren(...data.projects.map((project) => {
        const option = document.createElement('option');
        option.value = project.id;
        option.textContent = project.title;
        return option;
      }));
      state.project = data.projects.find((item) => item.id === select.value) || null;
      if (!state.project) {
        $('script-view').textContent = '工作区没有项目';
        fillSelect($('book-select'), [], '请选择导演本');
        $('shot-text').textContent = '';
        $('history-list').replaceChildren();
        return;
      }
      const projectData = await api(`/v1/projects/${state.project.id}`);
      $('script-view').textContent = projectData.project.script;
      await loadBooks();
    } catch (error) {
      announce(error.message);
    } finally { busy(false); }
  }
  async function loadBooks() {
    if (!state.project) return;
    const data = await api(`/v1/projects/${state.project.id}/books`);
    const select = $('book-select');
    select.replaceChildren(...data.books.map((book) => {
      const option = document.createElement('option');
      option.value = book.book_id;
      option.textContent = `V${book.revision} · ${book.book_id.slice(0, 12)}`;
      return option;
    }));
    state.book = data.books.find((item) => item.book_id === select.value) || null;
    state.preview = null;
    $('preview-panel').hidden = true;
    $('receipt-panel').hidden = true;
    if (state.book) await loadHistory();
    else $('history-list').replaceChildren();
  }
  async function loadHistory() {
    if (!state.project || !state.book) return;
    const data = await api(`/v1/projects/${state.project.id}/books/${state.book.book_id}/history`);
    state.history = data.entries;
    const list = $('history-list');
    list.replaceChildren(...data.entries.slice().reverse().map((entry) => {
      const row = document.createElement('div');
      row.className = 'history-item';
      const text = document.createElement('div');
      text.className = 'history-text';
      text.innerHTML = `<strong>V${entry.revision} · ${escapeHtml(entry.action)}</strong><br><span class="muted">${entry.reason ? escapeHtml(entry.reason) : '基线计划'} · ${entry.shot_count} 镜</span>`;
      row.append(text);
      if (entry.revision < state.book.revision) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = `预览恢复 V${entry.revision}`;
        button.addEventListener('click', () => previewRestore(entry.revision));
        row.append(button);
      }
      return row;
    }));
    if (!data.entries.length) list.textContent = '尚无历史记录';
  }
  async function loadShot() {
    if (!state.project || !state.book) { announce('请先选择项目和导演本'); return; }
    const id = Number($('shot-id').value);
    if (!Number.isInteger(id) || id < 1) { announce('镜头编号必须是正整数'); return; }
    busy(true);
    announce('');
    try {
      const view = await api(`/v1/projects/${state.project.id}/books/${state.book.book_id}/shots/${id}`);
      state.shot = view;
      state.book.revision = view.revision;
      state.book.head = view.head;
      const design = view.shot;
      $('shot-meta').textContent = `C${design.shot_id} · G${design.group_id} · 第${design.episode}集 第${design.scene}场 · ${design.size}/${design.angle}/${design.movement} · ${design.end_ms - design.start_ms}ms${design.locked ? ' · 已锁' : ''}`;
      $('shot-text').textContent = view.pieces.map((piece) => `${piece.speaker ? `${piece.speaker}：` : ''}${piece.text}`).join('\n');
      $('edit-size').value = design.size;
      $('edit-angle').value = design.angle;
      $('edit-movement').value = design.movement;
      $('edit-duration').value = String(design.end_ms - design.start_ms);
      $('edit-reason').value = '';
      state.preview = null;
      $('preview-panel').hidden = true;
      $('receipt-panel').hidden = true;
    } catch (error) { announce(error.message); }
    finally { busy(false); }
  }
  function sheetForEdit() {
    if (!state.project || !state.book || !state.shot) throw new Error('请先读取一个镜头');
    const shotId = state.shot.shot.shot_id;
    const edit = {shot_id: shotId};
    const size = $('edit-size').value;
    const angle = $('edit-angle').value;
    const movement = $('edit-movement').value;
    const duration = $('edit-duration').value.trim();
    const subjectKind = $('edit-subject-kind').value;
    const subjectName = $('edit-subject-name').value.trim();
    if (size && size !== state.shot.shot.size) edit.size = size;
    if (angle && angle !== state.shot.shot.angle) edit.angle = angle;
    if (movement && movement !== state.shot.shot.movement) edit.movement = movement;
    if (duration && Number(duration) !== state.shot.shot.end_ms - state.shot.shot.start_ms) edit.duration_ms = Number(duration);
    if (subjectKind) edit.subject = subjectName ? {kind: subjectKind, name: subjectName} : {kind: subjectKind};
    if (Object.keys(edit).length === 1) throw new Error('请至少修改景别、角度、运动、时长或主体之一');
    return {
      expected_revision: state.shot.revision,
      expected_head: state.shot.head,
      reason: $('edit-reason').value.trim(),
      shots: [edit],
    };
  }
  async function submitPreview(sheet) {
    if (!sheet.reason) throw new Error('请填写本次修订的理由');
    busy(true);
    announce('');
    try {
      const preview = await api(`/v1/projects/${state.project.id}/books/${state.book.book_id}/previews`, {method: 'POST', body: sheet});
      state.preview = preview;
      const impact = preview.record.impact;
      const applicable = impact.conflicts.length === 0 && impact.blocked_groups.length === 0;
      const summary = applicable ? '可写入本机 SQLite（仍需下方确认）' : '不可采用：请先解决冲突或生产阻断';
      $('preview-summary').textContent = `V${preview.record.sheet.expected_revision} → V${preview.record.sheet.expected_revision + 1} · ${summary} · ${preview.changes.length} 个镜头影响`;
      $('preview-text').textContent = JSON.stringify({impact, changes: preview.changes}, null, 2);
      $('apply-preview').disabled = !applicable;
      $('preview-panel').hidden = false;
    } catch (error) { announce(error.message); }
    finally { busy(false); }
  }
  async function previewEdit(event) {
    event.preventDefault();
    try { await submitPreview(sheetForEdit()); } catch (error) { announce(error.message); }
  }
  async function previewLock(lock) {
    if (!state.project || !state.book || !state.shot) { announce('请先读取一个镜头'); return; }
    if (!$('edit-reason').value.trim()) { announce('请填写本次操作的理由'); return; }
    const sheet = {expected_revision: state.shot.revision, expected_head: state.shot.head, reason: $('edit-reason').value.trim()};
    sheet[lock ? 'lock' : 'unlock'] = [state.shot.shot.shot_id];
    await submitPreview(sheet);
  }
  async function previewRestore(revision) {
    if (!state.project || !state.book) return;
    busy(true);
    announce('');
    try {
      const current = await api(`/v1/projects/${state.project.id}/books/${state.book.book_id}/shots/1`);
      const sheet = {expected_revision: current.revision, expected_head: current.head, reason: `恢复 V${revision} 的内容（保留当前锁策略）`, restore: revision};
      await submitPreview(sheet);
    } catch (error) { announce(error.message); }
    finally { busy(false); }
  }
  async function applyPreview() {
    if (!state.preview || !state.project || !state.book) return;
    if (!confirm('确认采用这个预览并追加一个导演版本？此操作会写入本机 SQLite。')) return;
    busy(true);
    announce('');
    try {
      const operationId = crypto.randomUUID();
      const body = {preview: state.preview, operation_id: operationId, confirm_review: state.preview.review_id};
      const receipt = await api(`/v1/projects/${state.project.id}/books/${state.book.book_id}/apply`, {method: 'POST', body});
      $('receipt-text').textContent = JSON.stringify(receipt, null, 2);
      $('receipt-panel').hidden = false;
      state.preview = null;
      $('preview-panel').hidden = true;
      await loadProjects();
      status(`已写入 V${receipt.revision}`);
    } catch (error) { announce(error.message); }
    finally { busy(false); }
  }
  function setAgentState(payload) {
    state.proposal = payload;
    const ready = payload?.status === 'ready';
    $('agent-result').hidden = false;
    $('agent-state').textContent = payload?.error || payload?.message || payload?.status || '';
    $('agent-summary').textContent = ready ? `V${payload.expected_revision} → V${payload.expected_revision + 1} · ${payload.proposal?.summary || payload.proposal?.reason}` : '未生成可确认提案';
    $('agent-body').textContent = JSON.stringify(payload?.preview ? {proposal: payload.proposal, impact: payload.preview.record.impact, changes: payload.preview.changes} : {status: payload?.status, visible_context: payload?.visible_context}, null, 2);
    $('agent-apply-preview').disabled = !ready;
    $('agent-reject').disabled = !ready;
    $('agent-cancel').disabled = !['running', 'queued'].includes(payload?.status);
  }
  async function pollProposal(base, id) {
    for (let attempt = 0; attempt < 200; attempt += 1) {
      const found = await api(`${base}/agent-proposals/${id}`);
      setAgentState(found);
      if (!['running', 'queued'].includes(found.status)) return;
      await new Promise((resolve) => setTimeout(resolve, 300));
    }
    setAgentState({status: 'error', error: 'Agent 提案轮询超时，请刷新或重新发起'});
  }
  async function requestProposal(event) {
    event.preventDefault();
    if (!state.shot || !state.project || !state.book) { announce('请先读取一个镜头'); return; }
    const shot = state.shot;
    const body = {
      shot_id: shot.shot.shot_id,
      expected_revision: shot.revision,
      expected_head: shot.head,
      include_storyboard: $('agent-storyboard').checked,
      include_timing: $('agent-timing').checked,
      include_materials: $('agent-materials').checked,
      instruction: $('agent-instruction').value.trim(),
    };
    if (!body.instruction) { announce('请填写提案指令'); return; }
    busy(true);
    announce('');
    try {
      const base = `/v1/projects/${state.project.id}/books/${state.book.book_id}`;
      const created = await api(`${base}/agent-proposals`, {method: 'POST', body});
      setAgentState(created);
      $('agent-cancel').disabled = false;
      busy(false);
      await pollProposal(base, created.proposal_id);
    } catch (error) { announce(error.message); }
    finally { busy(false); }
  }
  async function cancelProposal() {
    if (!state.proposal?.proposal_id || !state.project || !state.book) return;
    try {
      const base = `/v1/projects/${state.project.id}/books/${state.book.book_id}`;
      const found = await api(`${base}/agent-proposals/${state.proposal.proposal_id}/cancel`, {method: 'POST'});
      setAgentState(found);
    } catch (error) { announce(error.message); }
  }
  async function rejectProposal() {
    if (!state.proposal?.proposal_id || !state.project || !state.book) return;
    try {
      const base = `/v1/projects/${state.project.id}/books/${state.book.book_id}`;
      const found = await api(`${base}/agent-proposals/${state.proposal.proposal_id}/reject`, {method: 'POST'});
      setAgentState(found);
    } catch (error) { announce(error.message); }
  }
  function sendProposalToPreview() {
    if (state.proposal?.status !== 'ready' || !state.proposal.preview) return;
    state.preview = state.proposal.preview;
    const impact = state.preview.record.impact;
    const applicable = impact.conflicts.length === 0 && impact.blocked_groups.length === 0;
    $('preview-summary').textContent = `V${state.preview.record.sheet.expected_revision} → V${state.preview.record.sheet.expected_revision + 1} · ${applicable ? '可写入本机 SQLite（仍需下方确认）' : '不可采用：请先解决冲突或生产阻断'} · ${state.preview.changes.length} 个镜头影响`;
    $('preview-text').textContent = JSON.stringify({impact, changes: state.preview.changes}, null, 2);
    $('apply-preview').disabled = !applicable;
    $('preview-panel').hidden = false;
    switchTab('edit');
  }
  async function loadGenerationCapabilities() {
    try {
      const data = await api('/v1/generation');
      const labels = data.capabilities.map((item) => `${item.kind}: ${item.enabled ? item.provider : '未配置/已禁用'}`);
      $('generation-capabilities').textContent = labels.join(' · ');
    } catch (error) { $('generation-capabilities').textContent = error.message; }
  }
  function generationPayload() {
    if (!state.project || !state.book) throw new Error('请先选择项目和导演本');
    const uploads = $('generation-uploads').value.split(',').map((value) => value.trim()).filter(Boolean);
    if (uploads.length && !$('generation-authorize-scope').checked) throw new Error('请明确授权将要上传的文件范围');
    const maxCost = Number($('generation-max-cost').value);
    if (!Number.isFinite(maxCost) || maxCost < 0) throw new Error('费用上限无效');
    if (maxCost > 0 && !$('generation-authorize-budget').checked) throw new Error('费用上限需要明确授权');
    return {
      kind: $('generation-kind').value,
      project_id: state.project.id,
      book_id: state.book.book_id,
      prompt: $('generation-prompt').value.trim(),
      uploads,
      approved_scope: uploads.join(','),
      max_cost: maxCost,
      approved_cost: maxCost,
      confirm_paid: maxCost > 0 ? $('generation-authorize-budget').checked : true,
    };
  }
  function setGeneration(record) {
    state.generation = record;
    const pending = record?.state === 'pending';
    $('generation-result').hidden = false;
    $('generation-state').textContent = record?.state || '';
    $('generation-body').textContent = JSON.stringify(record, null, 2);
    $('generation-submit').disabled = !pending;
    $('generation-reject').disabled = !pending;
    $('generation-cancel').disabled = !pending;
    $('generation-reconcile').disabled = !(record?.state === 'unknown' || record?.state === 'submitted' || record?.state === 'running');
  }
  async function createGeneration(event) {
    event.preventDefault();
    busy(true);
    announce('');
    try {
      const record = await api('/v1/generation/requests', {method: 'POST', body: generationPayload()});
      setGeneration(record);
    } catch (error) { announce(error.message); }
    finally { busy(false); }
  }
  async function generationAction(verb) {
    if (!state.generation) return;
    const action = verb === 'submit' ? '已授权并提交' : verb === 'reconcile' ? '核对远端回执' : verb === 'reject' ? '拒绝请求' : '取消请求';
    if (verb === 'submit' && !confirm('确认按已记录的授权提交给外部生成适配器？提交结果不确定时不要再次盲重试。')) return;
    if (!confirm(`确认${action}？`)) return;
    busy(true);
    announce('');
    try {
      const record = await api(`/v1/generation/requests/${state.generation.request_id}/${verb}`, {method: 'POST', body: {}});
      setGeneration(record);
    } catch (error) { announce(error.message); }
    finally { busy(false); }
  }
  function download(name, payload) {
    const blob = new Blob([JSON.stringify(payload, null, 2) + '\n'], {type: 'application/json'});
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = name;
    anchor.click();
    URL.revokeObjectURL(url);
  }
  async function exportBook() {
    if (!state.project || !state.book) return;
    try {
      const book = await api(`/v1/projects/${state.project.id}/books/${state.book.book_id}/export`);
      download(`jiang-theatre-${state.book.book_id.slice(0, 8)}-v${book.history.length + 1}.json`, book);
    } catch (error) { announce(error.message); }
  }
  async function exportProject() {
    if (!state.project) return;
    try {
      const project = await api(`/v1/projects/${state.project.id}`);
      download(`jiang-theatre-project-${state.project.id.slice(0, 8)}.json`, {kind: 'jiang-theatre-projects', schema_version: '1.0', active_id: project.project.id, projects: [project.project]});
    } catch (error) { announce(error.message); }
  }
  function switchTab(view) {
    $('tab-edit').setAttribute('aria-selected', String(view === 'edit'));
    $('tab-history').setAttribute('aria-selected', String(view === 'history'));
    $('tab-agent').setAttribute('aria-selected', String(view === 'agent'));
    $('tab-generation').setAttribute('aria-selected', String(view === 'generation'));
    $('panel-edit').hidden = view !== 'edit';
    $('panel-history').hidden = view !== 'history';
    $('panel-agent').hidden = view !== 'agent';
    $('panel-generation').hidden = view !== 'generation';
  }
  function bindEvents() {
    $('project-select').addEventListener('change', async () => {
      state.project = null;
      await loadProjects();
    });
    $('book-select').addEventListener('change', async () => {
      state.book = null;
      busy(true);
      try {
        const {books} = await api(`/v1/projects/${state.project.id}/books`);
        state.book = books.find((book) => book.book_id === $('book-select').value) || null;
        await loadHistory();
      } catch (error) { announce(error.message); }
      finally { busy(false); }
    });
    $('refresh').addEventListener('click', loadProjects);
    $('load-shot').addEventListener('click', loadShot);
    $('shot-id').addEventListener('keydown', (event) => { if (event.key === 'Enter') loadShot(); });
    $('edit-form').addEventListener('submit', previewEdit);
    $('lock-shot').addEventListener('click', () => previewLock(true));
    $('unlock-shot').addEventListener('click', () => previewLock(false));
    $('apply-preview').addEventListener('click', applyPreview);
    $('agent-form').addEventListener('submit', requestProposal);
    $('agent-cancel').addEventListener('click', cancelProposal);
    $('agent-reject').addEventListener('click', rejectProposal);
    $('agent-apply-preview').addEventListener('click', sendProposalToPreview);
    $('export-book').addEventListener('click', exportBook);
    $('export-project').addEventListener('click', exportProject);
    $('tab-edit').addEventListener('click', () => switchTab('edit'));
    $('tab-history').addEventListener('click', () => switchTab('history'));
    $('tab-agent').addEventListener('click', () => switchTab('agent'));
    $('tab-generation').addEventListener('click', () => switchTab('generation'));
    $('generation-form').addEventListener('submit', createGeneration);
    $('generation-submit').addEventListener('click', () => generationAction('submit'));
    $('generation-reconcile').addEventListener('click', () => generationAction('reconcile'));
    $('generation-reject').addEventListener('click', () => generationAction('reject'));
    $('generation-cancel').addEventListener('click', () => generationAction('cancel'));
  }
  window.addEventListener('DOMContentLoaded', async () => {
    wireChoices();
    bindEvents();
    try {
      const health = await api('/v1/health');
      status(`已连接 · v${health.version}`);
    } catch (error) { announce(error.message); return; }
    await loadProjects();
    await loadGenerationCapabilities();
  });
})();
