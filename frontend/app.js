/**
 * WorldQuant AI Agent – Frontend Logic
 * Connects UI controls to the FastAPI backend.
 */

const API = window.location.origin.replace(':3000', ':8000');

// ── DOM refs ──
const $  = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);

const promptInput     = $('#promptInput');
const btnRun          = $('#btnRun');
const numIdeas        = $('#numIdeas');
const resultsBody     = document.getElementById('resultsBody'); // Changed selector
const btnStartBb      = document.getElementById('btnBBStart');
const btnStopBb       = document.getElementById('btnBBStop');
const textBbStatus    = document.getElementById('bbStatus');
const statTotal       = $('#statTotal');
const statPassed      = $('#statPassed');
const statBlackbox    = $('#statBlackbox');
const settingsTag     = $('#settingsTag');
const filterBtns      = document.querySelectorAll('.filter-btn'); // Added

// Modal Elements
const alphaModal = document.getElementById('alphaModal');
const closeModal = document.querySelector('.close-modal');

let currentAlphas = [];
let currentFilter = 'All'; // All | Passed | Blackbox

// ── Workflow toggle ──
$$('.wf-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        $$('.wf-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
    });
});

// ── Settings tag live update ──
function updateSettingsTag() {
    const region  = $('#settRegion').value;
    const delay   = $('#settDelay').value;
    const universe = $('#settUniverse').value;
    settingsTag.textContent = `${region}/D${delay}/${universe}`;
}
['#settRegion', '#settDelay', '#settUniverse'].forEach(sel => {
    $(sel).addEventListener('change', updateSettingsTag);
});

// ── Gather settings ──
function gatherSettings() {
    return {
        language:          $('#settLanguage').value,
        instrument_type:   $('#settInstrumentType').value,
        region:            $('#settRegion').value,
        universe:          $('#settUniverse').value,
        delay:             $('#settDelay').value,
        neutralization:    $('#settNeutralization').value,
        decay:             $('#settDecay').value,
        truncation:        $('#settTruncation').value,
        pasteurization:    $('#settPasteurization').value,
        unit_handling:     $('#settUnitHandling').value,
        nan_handling:      $('#settNanHandling').value,
        test_period_years: $('#settTestYears').value,
        test_period_months:$('#settTestMonths').value,
    };
}

// ── Run alpha generation ──
btnRun.addEventListener('click', async () => {
    const prompt = promptInput.value.trim();
    if (!prompt) { promptInput.focus(); return; }

    const workflow = $('.wf-btn.active').dataset.wf;
    const body = {
        prompt,
        settings: gatherSettings(),
        workflow,
        num_ideas: parseInt(numIdeas.value) || 3,
    };

    btnRun.classList.add('loading');
    btnRun.innerHTML = '<span class="btn-icon">⏳</span> Running…';

    try {
        const res = await fetch(`${API}/api/run`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        const data = await res.json();
        currentAlphas = data; // Store fetched alphas
        renderResults(data);
        refreshStats();
    } catch (err) {
        console.error('Run error:', err);
        alert('Error running alpha generation. Check console.');
    } finally {
        btnRun.classList.remove('loading');
        btnRun.innerHTML = '<span class="btn-icon">▶</span> Run Alpha Generation';
    }
});

// ── Render results ──
function renderResults(alphas) {
    if (!alphas || alphas.length === 0) {
        resultsBody.innerHTML = '<tr class="empty-row"><td colspan="9">No results returned.</td></tr>'; // Adjusted colspan
        return;
    }
    resultsBody.innerHTML = alphas.map((a, index) => `
        <tr class="clickable-row" onclick="openAlphaModal(${index})">
            <td title="${escHtml(a.expression)}">${escHtml(a.expression.slice(0, 60))}…</td>
            <td>${a.region}</td>
            <td>${a.sharpe.toFixed(3)}</td>
            <td>${a.fitness.toFixed(3)}</td>
            <td>${a.turnover.toFixed(3)}</td>
            <td>${(a.returns * 100).toFixed(2)}%</td>
            <td>${a.margin.toFixed(4)}</td>
            <td><span class="tag-badge ${a.workflow_tag === 'Blackbox' ? 'blackbox' : 'user'}">${a.workflow_tag}</span></td>
            <td><span class="status-badge ${a.success ? 'pass' : 'fail'}">${a.success ? '✓ Pass' : '✗ Fail'}</span></td>
        </tr>
    `).join('');
}

function escHtml(str) {
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
}

// ── Load existing alphas ──
async function loadAlphas(filter) {
    let url = `${API}/api/alphas?limit=100`;
    if (filter === 'success') url += '&success_only=true';
    if (filter === 'blackbox') url += '&workflow=Blackbox';
    try {
        const res = await fetch(url);
        const data = await res.json();
        currentAlphas = data; // Store fetched alphas
        renderResults(data);
    } catch (e) { console.error(e); }
}

// ── Filter buttons ──
filterBtns.forEach(btn => { // Changed to use filterBtns ref
    btn.addEventListener('click', () => {
        filterBtns.forEach(b => b.classList.remove('active')); // Changed to use filterBtns ref
        btn.classList.add('active');
        loadAlphas(btn.dataset.filter);
    });
});

// ── Stats ──
async function refreshStats() {
    try {
        const res = await fetch(`${API}/api/stats`);
        const data = await res.json();
        statTotal.textContent   = data.total_alphas;
        statPassed.textContent  = data.successful_alphas;
        statBlackbox.textContent = data.blackbox_alphas;
    } catch (e) { console.error(e); }
}

// ── Blackbox ──
btnStartBb.addEventListener('click', async () => { // Changed ref
    await fetch(`${API}/api/blackbox/start`, { method: 'POST' });
    pollBBStatus();
});

btnStopBb.addEventListener('click', async () => { // Changed ref
    await fetch(`${API}/api/blackbox/stop`, { method: 'POST' });
    pollBBStatus();
});

async function pollBBStatus() {
    try {
        const res = await fetch(`${API}/api/blackbox/status`);
        const data = await res.json();
        textBbStatus.textContent = data.running // Changed ref
            ? `Running — ${data.total_simulated} simulated, ${data.total_passed} passed`
            : 'Status: Stopped'; // Changed message
    } catch (e) { console.error(e); }
}

// ── Modal Logic ──
let currentModalIndex = -1;
let currentPeriod = 'is';

window.openAlphaModal = function(index) {
    const a = currentAlphas[index];
    if (!a) return;
    currentModalIndex = index;
    currentPeriod = 'is';
    
    document.getElementById('modalExpression').textContent = a.expression;
    document.getElementById('modalError').textContent = a.error_message || 'None';
    document.getElementById('modalAlphaId').textContent = a.alpha_id || 'N/A';
    
    const wfSpan = document.getElementById('modalWorkflow');
    wfSpan.textContent = a.workflow_tag;
    wfSpan.className = 'tag-badge ' + (a.workflow_tag === 'Blackbox' ? 'blackbox' : 'user');
    
    document.getElementById('modalRegion').textContent = a.region;
    document.getElementById('modalSubmitted').textContent = a.submitted ? 'Yes' : 'No';
    
    document.getElementById('modalSharpe').textContent = (a.sharpe || 0).toFixed(3);
    document.getElementById('modalFitness').textContent = (a.fitness || 0).toFixed(3);
    document.getElementById('modalTurnover').textContent = (a.turnover || 0).toFixed(3);
    document.getElementById('modalReturns').textContent = ((a.returns || 0) * 100).toFixed(2) + '%';
    document.getElementById('modalMargin').textContent = (a.margin || 0).toFixed(4);
    document.getElementById('modalDrawdown').textContent = ((a.drawdown || 0) * 100).toFixed(2) + '%';

    // Alpha Tag
    const tagEl = document.getElementById('modalAlphaTag');
    const tag = a.alpha_tag || '—';
    tagEl.textContent = tag;
    tagEl.className = 'alpha-tag-badge';
    if (tag.toLowerCase().includes('needs improvement')) tagEl.classList.add('tag-needs-improvement');
    else if (tag.toLowerCase().includes('average')) tagEl.classList.add('tag-average');
    else if (tag.toLowerCase().includes('good')) tagEl.classList.add('tag-good');
    else if (tag.toLowerCase().includes('spectacular')) tagEl.classList.add('tag-spectacular');

    // Settings detail table
    const settSection = document.getElementById('modalSettingsSection');
    if (a.settings_detail) {
        settSection.style.display = 'block';
        const headerRow = document.getElementById('modalSettingsHeader');
        const dataRow = document.getElementById('modalSettingsRow');
        const settingsFieldMap = {
            instrumentType: 'Instrument Type',
            region: 'Region',
            universe: 'Universe',
            language: 'Language',
            decay: 'Decay',
            delay: 'Delay',
            truncation: 'Truncation',
            neutralization: 'Neutralization',
            pasteurization: 'Pasteurization',
            nanHandling: 'NaN Handling',
            unitHandling: 'Unit Handling',
        };
        headerRow.innerHTML = '';
        dataRow.innerHTML = '';
        for (const [key, label] of Object.entries(settingsFieldMap)) {
            if (a.settings_detail[key] !== undefined) {
                headerRow.innerHTML += `<th>${label}</th>`;
                dataRow.innerHTML += `<td>${a.settings_detail[key]}</td>`;
            }
        }
    } else {
        settSection.style.display = 'none';
    }

    // IS/OS Summary
    const summarySection = document.getElementById('modalSummarySection');
    if (a.is_summary || a.os_summary) {
        summarySection.style.display = 'block';
        // Reset tabs
        document.querySelectorAll('.period-tab').forEach(t => t.classList.remove('active'));
        document.querySelector('.period-tab[data-period="is"]').classList.add('active');
        renderSummary(a, 'is');
    } else {
        summarySection.style.display = 'none';
    }
    
    alphaModal.style.display = 'block';
};

function renderSummary(alpha, period) {
    const data = period === 'is' ? alpha.is_summary : alpha.os_summary;
    const aggDiv = document.getElementById('modalAggregateData');
    const yearlyBody = document.getElementById('modalYearlyBody');

    if (!data) {
        aggDiv.innerHTML = '<p style="color:#888;">No data available for this period.</p>';
        yearlyBody.innerHTML = '';
        return;
    }

    // Aggregate data
    const fmtPct = (v) => v != null ? (v * 100).toFixed(2) + '%' : '—';
    const fmtNum = (v) => v != null ? parseFloat(v).toFixed(2) : '—';
    const fmtPermil = (v) => v != null ? (v * 1000).toFixed(2) + '‰' : '—';

    aggDiv.innerHTML = `
        <div class="agg-card"><span class="agg-label">Sharpe</span><span class="agg-value">${fmtNum(data.sharpe)}</span></div>
        <div class="agg-card"><span class="agg-label">Turnover</span><span class="agg-value">${fmtPct(data.turnover)}</span></div>
        <div class="agg-card"><span class="agg-label">Fitness</span><span class="agg-value">${fmtNum(data.fitness)}</span></div>
        <div class="agg-card"><span class="agg-label">Returns</span><span class="agg-value">${fmtPct(data.returns)}</span></div>
        <div class="agg-card"><span class="agg-label">Drawdown</span><span class="agg-value">${fmtPct(data.drawdown)}</span></div>
        <div class="agg-card"><span class="agg-label">Margin</span><span class="agg-value">${fmtPermil(data.margin)}</span></div>
    `;

    // Yearly data
    const yearly = data.yearly || [];
    if (yearly.length === 0) {
        yearlyBody.innerHTML = '<tr><td colspan="9" style="text-align:center;color:#888;">No yearly data</td></tr>';
        return;
    }

    yearlyBody.innerHTML = yearly.map(y => `
        <tr>
            <td>${y.year || '—'}</td>
            <td>${fmtNum(y.sharpe)}</td>
            <td>${fmtPct(y.turnover)}</td>
            <td>${fmtNum(y.fitness)}</td>
            <td>${fmtPct(y.returns)}</td>
            <td>${fmtPct(y.drawdown)}</td>
            <td>${fmtPermil(y.margin)}</td>
            <td>${y.longCount != null ? y.longCount : (y.long_count != null ? y.long_count : '—')}</td>
            <td>${y.shortCount != null ? y.shortCount : (y.short_count != null ? y.short_count : '—')}</td>
        </tr>
    `).join('');
}

window.switchPeriod = function(period) {
    currentPeriod = period;
    document.querySelectorAll('.period-tab').forEach(t => t.classList.remove('active'));
    document.querySelector(`.period-tab[data-period="${period}"]`).classList.add('active');
    const a = currentAlphas[currentModalIndex];
    if (a) renderSummary(a, period);
};

window.deleteCurrentAlpha = async function() {
    const a = currentAlphas[currentModalIndex];
    if (!a) return;
    if (!confirm(`Delete alpha record #${a.id}?`)) return;

    try {
        const res = await fetch(`${API}/api/alphas/${a.id}`, { method: 'DELETE' });
        if (res.ok) {
            alphaModal.style.display = 'none';
            loadAlphas('all');
            refreshStats();
        } else {
            const err = await res.json();
            alert('Delete failed: ' + (err.detail || 'Unknown error'));
        }
    } catch (e) {
        alert('Delete failed: ' + e.message);
    }
};

closeModal.onclick = function() {
    alphaModal.style.display = 'none';
};

window.onclick = function(event) {
    if (event.target === alphaModal) {
        alphaModal.style.display = 'none';
    }
};

// ── WebSocket heartbeat ──
function connectWS() {
    const wsURL = API.replace('http', 'ws') + '/ws/progress';
    const ws = new WebSocket(wsURL);
    ws.onmessage = (e) => {
        const msg = JSON.parse(e.data);
        if (msg.blackbox) {
            const bb = msg.blackbox;
            textBbStatus.textContent = bb.running
                ? `Running — ${bb.total_simulated} sims, ${bb.total_passed} passed`
                : 'Idle';
        }
    };
    ws.onclose = () => setTimeout(connectWS, 5000);
    ws.onerror = () => ws.close();
}

// ── Knowledge RAG ──
document.addEventListener('DOMContentLoaded', () => {
    const btnUploadPdf = document.getElementById('btnUploadPdf');
    const ragPdfInput = document.getElementById('ragPdf');
    const btnAddUrl = document.getElementById('btnAddUrl');
    const ragUrlInput = document.getElementById('ragUrl');
    const ragStatus = document.getElementById('ragStatus');

    if (btnUploadPdf) {
        btnUploadPdf.addEventListener('click', async () => {
            const file = ragPdfInput.files[0];
            if (!file) {
                ragStatus.textContent = "Please select a PDF file first.";
                ragStatus.style.color = "#f87171";
                return;
            }
            
            const formData = new FormData();
            formData.append("file", file);
            formData.append("title", file.name);
            
            btnUploadPdf.textContent = "Uploading...";
            btnUploadPdf.disabled = true;
            try {
                const res = await fetch(`${API}/api/knowledge/upload-pdf`, {
                    method: 'POST',
                    body: formData
                });
                const data = await res.json();
                if (res.ok) {
                    ragStatus.textContent = `Success! Synthesized ${data.chunks_ingested} knowledge chunks.`;
                    ragStatus.style.color = "#4ade80";
                    ragPdfInput.value = "";
                } else {
                    ragStatus.textContent = `Error: ${data.detail}`;
                    ragStatus.style.color = "#f87171";
                }
            } catch (e) {
                ragStatus.textContent = "Upload failed.";
                ragStatus.style.color = "#f87171";
            } finally {
                btnUploadPdf.textContent = "Upload PDF";
                btnUploadPdf.disabled = false;
            }
        });
    }

    if (btnAddUrl) {
        btnAddUrl.addEventListener('click', async () => {
            const url = ragUrlInput.value.trim();
            if (!url) {
                ragStatus.textContent = "Please enter a valid URL.";
                ragStatus.style.color = "#f87171";
                return;
            }
            
            btnAddUrl.textContent = "Adding...";
            btnAddUrl.disabled = true;
            try {
                const res = await fetch(`${API}/api/knowledge/add-url`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ url: url })
                });
                const data = await res.json();
                if (res.ok) {
                    ragStatus.textContent = `Success! Extracted ${data.chunks_ingested} knowledge chunks.`;
                    ragStatus.style.color = "#4ade80";
                    ragUrlInput.value = "";
                } else {
                    ragStatus.textContent = `Error: ${data.detail}`;
                    ragStatus.style.color = "#f87171";
                }
            } catch (e) {
                ragStatus.textContent = "Add URL failed.";
                ragStatus.style.color = "#f87171";
            } finally {
                btnAddUrl.textContent = "Add URL";
                btnAddUrl.disabled = false;
            }
        });
    }

    // ── Sync Alphas ──
    const btnSync = document.getElementById('btnSyncAlphas');
    const syncStatus = document.getElementById('syncStatus');
    if (btnSync) {
        btnSync.addEventListener('click', async () => {
            const username = document.getElementById('syncUsername').value.trim();
            const password = document.getElementById('syncPassword').value.trim();
            if (!username || !password) {
                syncStatus.textContent = "Please enter both username and password.";
                syncStatus.style.color = "#f87171";
                return;
            }
            btnSync.textContent = "Syncing...";
            btnSync.disabled = true;
            syncStatus.textContent = "Authenticating and fetching alphas...";
            syncStatus.style.color = "#60a5fa";

            try {
                const res = await fetch(`${API}/api/alphas/sync`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ username, password })
                });
                const data = await res.json();
                if (res.ok) {
                    syncStatus.textContent = `✅ Synced ${data.synced} alphas (${data.skipped} skipped, ${data.total_fetched} total).`;
                    syncStatus.style.color = "#4ade80";
                    loadAlphas('all');
                    refreshStats();
                } else {
                    syncStatus.textContent = `Error: ${data.detail}`;
                    syncStatus.style.color = "#f87171";
                }
            } catch (e) {
                syncStatus.textContent = "Sync failed: " + e.message;
                syncStatus.style.color = "#f87171";
            } finally {
                btnSync.textContent = "Sync Alphas";
                btnSync.disabled = false;
            }
        });
    }
});

// ── Init ──
document.addEventListener('DOMContentLoaded', () => {
    loadAlphas('all');
    refreshStats();
    pollBBStatus();
    connectWS();
});
