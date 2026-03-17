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
const resultsBody     = $('#resultsBody');
const bbStatus        = $('#bbStatus');
const btnBBStart      = $('#btnBBStart');
const btnBBStop       = $('#btnBBStop');
const statTotal       = $('#statTotal');
const statPassed      = $('#statPassed');
const statBlackbox    = $('#statBlackbox');
const settingsTag     = $('#settingsTag');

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
        resultsBody.innerHTML = '<tr class="empty-row"><td colspan="8">No results returned.</td></tr>';
        return;
    }
    resultsBody.innerHTML = alphas.map(a => `
        <tr>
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
        renderResults(data);
    } catch (e) { console.error(e); }
}

// ── Filter buttons ──
$$('.filter-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        $$('.filter-btn').forEach(b => b.classList.remove('active'));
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
btnBBStart.addEventListener('click', async () => {
    await fetch(`${API}/api/blackbox/start`, { method: 'POST' });
    pollBBStatus();
});

btnBBStop.addEventListener('click', async () => {
    await fetch(`${API}/api/blackbox/stop`, { method: 'POST' });
    pollBBStatus();
});

async function pollBBStatus() {
    try {
        const res = await fetch(`${API}/api/blackbox/status`);
        const data = await res.json();
        bbStatus.textContent = data.running
            ? `Running — ${data.total_simulated} simulated, ${data.total_passed} passed`
            : 'Idle';
    } catch (e) { console.error(e); }
}

// ── WebSocket heartbeat ──
function connectWS() {
    const wsURL = API.replace('http', 'ws') + '/ws/progress';
    const ws = new WebSocket(wsURL);
    ws.onmessage = (e) => {
        const msg = JSON.parse(e.data);
        if (msg.blackbox) {
            const bb = msg.blackbox;
            bbStatus.textContent = bb.running
                ? `Running — ${bb.total_simulated} sims, ${bb.total_passed} passed`
                : 'Idle';
        }
    };
    ws.onclose = () => setTimeout(connectWS, 5000);
    ws.onerror = () => ws.close();
}

// ── Init ──
document.addEventListener('DOMContentLoaded', () => {
    loadAlphas('all');
    refreshStats();
    pollBBStatus();
    connectWS();
});
