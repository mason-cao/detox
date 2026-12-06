/* ── App Blocker View ─────────────────────────────────────────────── */

const Blocker = {
    _pauseTimer: null,

    // Presets for the WHEN picker. Days: Monday = 0 ... Sunday = 6.
    SCHEDULE_PRESETS: {
        always: null,
        workhours: { days: [0, 1, 2, 3, 4], start: '09:00', end: '17:00' },
        evenings: { days: [0, 1, 2, 3, 4, 5, 6], start: '18:00', end: '23:00' },
        weekends: { days: [5, 6] },
    },
    DAY_LABELS: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],

    isCloud() {
        return !!(window.Auth && Auth.configured && Auth.configured());
    },

    describeSchedule(days, start, end) {
        if (!days) return '';
        const labels = { '01234': 'Weekdays', '56': 'Weekends', '0123456': 'Every day' };
        const dayLabel = labels[days] || days.split('').map(d => this.DAY_LABELS[Number(d)]).join(', ');
        if (start === null || start === undefined || end === null || end === undefined) return dayLabel;
        const hhmm = m => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
        return `${dayLabel} ${hhmm(start)}–${hhmm(end)}`;
    },

    scheduleFields() {
        return `
            <div class="pixel-modal__group">
                <label class="pixel-modal__label">WHEN</label>
                <select class="pixel-modal__input" id="scheduleKind" onchange="document.getElementById('scheduleCustom').hidden = this.value !== 'custom'">
                    <option value="always">All the time</option>
                    <option value="workhours">Weekdays 09:00–17:00</option>
                    <option value="evenings">Evenings 18:00–23:00</option>
                    <option value="weekends">Weekends</option>
                    <option value="custom">Custom…</option>
                </select>
            </div>
            <div id="scheduleCustom" class="schedule-custom" hidden>
                <div class="schedule-days" role="group" aria-label="Days">
                    ${this.DAY_LABELS.map((label, i) => `
                        <label class="schedule-day"><input type="checkbox" value="${i}" ${i < 5 ? 'checked' : ''}><span>${label}</span></label>
                    `).join('')}
                </div>
                <div class="pixel-modal__row">
                    <div class="pixel-modal__group">
                        <label class="pixel-modal__label" for="scheduleStart">FROM</label>
                        <input class="pixel-modal__input" type="time" id="scheduleStart" value="09:00">
                    </div>
                    <div class="pixel-modal__group">
                        <label class="pixel-modal__label" for="scheduleEnd">UNTIL</label>
                        <input class="pixel-modal__input" type="time" id="scheduleEnd" value="17:00">
                    </div>
                </div>
                <p class="schedule-hint">An end before the start runs overnight. Leave both empty for all day.</p>
            </div>
        `;
    },

    readSchedule() {
        const kind = document.getElementById('scheduleKind')?.value || 'always';
        if (kind !== 'custom') return this.SCHEDULE_PRESETS[kind] || null;
        const days = [...document.querySelectorAll('#scheduleCustom .schedule-day input:checked')]
            .map(input => Number(input.value));
        if (!days.length) throw new Error('Pick at least one day.');
        const start = document.getElementById('scheduleStart').value;
        const end = document.getElementById('scheduleEnd').value;
        if (!start && !end) return { days };
        if (!start || !end) throw new Error('Set both a start and an end time, or leave both empty.');
        return { days, start, end };
    },

    async render(container) {
        destroyCharts();
        if (this._pauseTimer) clearInterval(this._pauseTimer);
        const cloud = this.isCloud();
        const [blocks, settings, categories, categoryBlocks, pause, status] = await Promise.all([
            App.api('/api/blocks'),
            App.api('/api/settings'),
            App.api('/api/categories'),
            App.api('/api/category-blocks'),
            cloud ? Promise.resolve(null) : App.api('/api/pause'),
            cloud ? Promise.resolve({}) : App.api('/api/status').catch(() => ({})),
        ]);

        const whitelistMode = settings.whitelist_mode === '1';
        const blocked = blocks.filter(b => b.block_type === 'blocked');
        const blockedApps = blocked;
        const whitelisted = blocks.filter(b => b.block_type === 'whitelisted');
        const blockedCategories = new Map(categoryBlocks.map(block => [
            block.category_name,
            this.describeSchedule(block.schedule_days, block.schedule_start, block.schedule_end),
        ]));
        const categoryNames = [...new Set([
            'Social',
            'Entertainment',
            'Communication',
            ...categories.map(c => c.category),
        ].filter(Boolean))].sort((a, b) => a.localeCompare(b));

        const ruleEntry = (block, { allow = false } = {}) => {
            const appName = App.escapeHtml(block.app_name);
            const firstLetter = App.escapeHtml(block.app_name.charAt(0).toUpperCase());
            const symbolMarkup = typeof AppSymbols !== 'undefined'
                ? AppSymbols.badge({ app_name: block.app_name })
                : firstLetter;
            const when = allow ? '' : this.describeSchedule(block.schedule_days, block.schedule_start, block.schedule_end);
            const base = allow
                ? 'Gate stays open during lockdown and bedtime'
                : block.daily_limit_minutes
                    ? `Daily ration expires after ${App.formatTime(block.daily_limit_minutes)}`
                    : (when ? 'Banished' : 'Always banished');
            const detail = when ? `${base} · ${App.escapeHtml(when)}` : base;
            const portraitStyle = allow ? '' : ` style="background: ${App.appColor(block.app_name)}"`;

            return `
                <div class="rule-entry${allow ? ' rule-entry--allow' : ''}" data-app-name="${App.escapeAttr(block.app_name)}">
                    <div class="rule-entry__portrait"${portraitStyle}>
                        <span class="rule-entry__symbol">${symbolMarkup}</span>
                    </div>
                    <div>
                        <div class="rule-entry__name">${appName}</div>
                        <div class="rule-entry__detail">${detail}</div>
                    </div>
                    <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => Blocker.removeBlock(${App.inlineArg(block.app_name)}))">
                        ${allow ? 'REMOVE' : 'LIFT'}
                    </button>
                </div>
            `;
        };

        container.innerHTML = `
            <div class="fade-in rule-board-shell">
                <div class="page-bar">
                    ${App.backToIsleButton()}
                    <h1 class="page-heading">The Rule Board</h1>
                </div>

                <div class="rule-board-shell__chalk" aria-hidden="true">
                    <span></span><span></span><span></span>
                </div>

                ${whitelistMode ? `
                    <div class="lockdown-banner">
                        <div>
                            <div class="lockdown-banner__title">FULL LOCKDOWN</div>
                            <div class="lockdown-banner__detail">Non-whitelisted residents are being escorted home.</div>
                        </div>
                        <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => App.exitFocusMode())">EXIT</button>
                    </div>
                ` : ''}

                ${status.bedtime_lock_active ? `
                    <div class="lockdown-banner lockdown-banner--bedtime">
                        <div>
                            <div class="lockdown-banner__title">BEDTIME LOCK</div>
                            <div class="lockdown-banner__detail">Only whitelisted residents until ${App.escapeHtml(settings.wake_time || '07:00')}. Change it in the Charter.</div>
                        </div>
                    </div>
                ` : ''}

                <div class="rule-board-shell__frame">
                    ${pause ? this.pausePanel(pause) : ''}
                    <div class="rule-toggle-panel">
                        <div>
                            <div class="rule-toggle-panel__title">FULL LOCKDOWN</div>
                            <div class="rule-toggle-panel__detail">Close every resident except whitelisted ones.</div>
                        </div>
                        <label class="rule-board__toggle" aria-label="Toggle full lockdown">
                            <input type="checkbox" ${whitelistMode ? 'checked' : ''} onchange="App.runAction(() => Blocker.toggleWhitelist(event.target.checked))">
                            <span class="rule-board__knob" aria-hidden="true"></span>
                        </label>
                    </div>

                    <section class="rule-board-section rule-board-section--blocked">
                        <div class="rule-board-section__header">
                            <div>
                                <h2 class="rule-board-section__title">BLOCKED RESIDENTS</h2>
                                <p class="rule-board__copy">These residents are sent home on sight.</p>
                            </div>
                            <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Blocker.addBlock())">ADD</button>
                        </div>
                        ${blockedApps.length > 0 ? `
                            <div class="rule-list">
                                ${blockedApps.map(b => ruleEntry(b)).join('')}
                            </div>
                        ` : `
                            <div class="rule-empty">No residents are banished.</div>
                        `}
                    </section>

                    <section class="rule-board-section rule-board-section--allow">
                        <div class="rule-board-section__header">
                            <div>
                                <h2 class="rule-board-section__title">WHITELISTED RESIDENTS</h2>
                                <p class="rule-board__copy">These residents are always allowed, even in lockdown.</p>
                            </div>
                            <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Blocker.addWhitelist())">ADD</button>
                        </div>
                        ${whitelisted.length > 0 ? `
                            <div class="rule-list">
                                ${whitelisted.map(b => ruleEntry(b, { allow: true })).join('')}
                            </div>
                        ` : `
                            <div class="rule-empty">No residents are cleared for lockdown.</div>
                        `}
                    </section>

                    <section class="rule-board-section rule-board-section--categories">
                        <div class="rule-board-section__header">
                            <div>
                                <h2 class="rule-board-section__title">CATEGORY DECREES</h2>
                                <p class="rule-board__copy">Block every resident in a category at once.</p>
                            </div>
                        </div>
                        <div class="category-grid">
                            ${categoryNames.map(cat => {
                                const isBlocked = blockedCategories.has(cat);
                                const when = blockedCategories.get(cat);
                                const catArg = App.inlineArg(cat);
                                return `
                                <button type="button" class="category-tile${isBlocked ? ' category-tile--blocked' : ''}" onclick="App.runAction(() => Blocker.toggleCategory(${catArg}, ${!isBlocked}))">
                                    <div class="category-tile__rail" aria-hidden="true"></div>
                                    <div>
                                        <div class="category-tile__name">${App.escapeHtml(cat)}</div>
                                        <div class="category-tile__state">${isBlocked ? 'BLOCKED' : 'ALLOWED'}${when ? ` · ${App.escapeHtml(when)}` : ''}</div>
                                    </div>
                                    <div class="category-tile__dot"></div>
                                </button>`;
                            }).join('')}
                        </div>
                    </section>
                </div>
            </div>
        `;
        if (pause && (pause.state === 'waiting' || pause.state === 'active')) this._startPauseClock(pause);
    },

    /* ── Pause blocking, with friction ─────────────────────────────── */

    pausePanel(pause) {
        const clock = ts => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        const reason = pause.reason ? `<div class="pause-panel__reason">“${App.escapeHtml(pause.reason)}”</div>` : '';
        let body;
        switch (pause.state) {
        case 'active':
            body = `
                <div>
                    <div class="rule-toggle-panel__title">BLOCKING PAUSED</div>
                    <div class="rule-toggle-panel__detail">Every rule is lifted until ${clock(pause.ends_at)} (<span data-pause-countdown="${pause.ends_at}"></span> left).</div>
                    ${reason}
                </div>
                <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Blocker.endPause())">RESUME NOW</button>`;
            break;
        case 'waiting':
            body = `
                <div>
                    <div class="rule-toggle-panel__title">PAUSE REQUESTED</div>
                    <div class="rule-toggle-panel__detail">A ${pause.minutes}-minute pause unlocks in <span data-pause-countdown="${pause.ready_at}"></span>. Still sure?</div>
                    ${reason}
                </div>
                <button class="pixel-button" onclick="App.runAction(() => Blocker.endPause())">NEVER MIND</button>`;
            break;
        case 'ready':
            body = `
                <div>
                    <div class="rule-toggle-panel__title">PAUSE READY</div>
                    <div class="rule-toggle-panel__detail">Start it before ${clock(pause.expires_at)}, or it lapses.</div>
                    ${reason}
                </div>
                <div class="pause-panel__actions">
                    <button class="pixel-button" onclick="App.runAction(() => Blocker.endPause())">NEVER MIND</button>
                    <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => Blocker.startPause(${Number(pause.id)}))">START ${pause.minutes}-MIN PAUSE</button>
                </div>`;
            break;
        default: {
            const wait = pause.next_wait_seconds >= 60
                ? `${Math.round(pause.next_wait_seconds / 60)} min`
                : `${pause.next_wait_seconds} s`;
            const today = pause.pauses_today ? ` You've paused ${pause.pauses_today}× today.` : '';
            body = `
                <div>
                    <div class="rule-toggle-panel__title">PAUSE BLOCKING</div>
                    <div class="rule-toggle-panel__detail">Lifts every rule for a while. It takes a reason and a ${wait} wait, which doubles with each pause today.${today}</div>
                </div>
                <button class="pixel-button" onclick="App.runAction(() => Blocker.requestPause())">PAUSE…</button>`;
        }
        }
        return `<div class="rule-toggle-panel pause-panel pause-panel--${pause.state}">${body}</div>`;
    },

    _startPauseClock() {
        const tick = () => {
            const nodes = document.querySelectorAll('[data-pause-countdown]');
            if (!nodes.length) {
                clearInterval(this._pauseTimer);
                this._pauseTimer = null;
                return;
            }
            let due = false;
            nodes.forEach(node => {
                const left = Math.max(0, Math.round(Number(node.dataset.pauseCountdown) - Date.now() / 1000));
                node.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
                if (left === 0) due = true;
            });
            if (due && App.currentTab === 'blocker') {
                clearInterval(this._pauseTimer);
                this._pauseTimer = null;
                setTimeout(() => this.render(document.getElementById('content')), 600);
            }
        };
        tick();
        this._pauseTimer = setInterval(tick, 1000);
    },

    async requestPause() {
        const pause = await App.api('/api/pause');
        App.openModal(`
            <div class="pixel-modal">
                <h2 class="pixel-modal__title">PAUSE BLOCKING?</h2>
                <div class="pixel-modal__group">
                    <label class="pixel-modal__label" for="pauseMinutes">FOR</label>
                    <select class="pixel-modal__input" id="pauseMinutes">
                        ${pause.minute_choices.map(m => `<option value="${m}" ${m === 15 ? 'selected' : ''}>${m} minutes</option>`).join('')}
                    </select>
                </div>
                <div class="pixel-modal__group">
                    <label class="pixel-modal__label" for="pauseReason">WHY? (AT LEAST ${pause.reason_min_chars} CHARACTERS)</label>
                    <textarea class="pixel-modal__input" id="pauseReason" rows="3" maxlength="280" placeholder="What do you need it for?"></textarea>
                </div>
                <p class="schedule-hint">After you ask, there's a ${pause.next_wait_seconds}-second wait before the pause can start.</p>
                <div class="pixel-modal__actions">
                    <button class="pixel-button" onclick="this.closest('.modal-overlay').remove()">CANCEL</button>
                    <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => Blocker.submitPauseRequest())">ASK</button>
                </div>
            </div>
        `, '#pauseReason');
    },

    async submitPauseRequest() {
        const minutes = Number(document.getElementById('pauseMinutes').value);
        const reason = document.getElementById('pauseReason').value;
        await App.api('/api/pause/request', { method: 'POST', body: { minutes, reason } });
        document.querySelector('.modal-overlay')?.remove();
        App.toast('Pause requested. Wait it out, then decide.', 'info');
        this.render(document.getElementById('content'));
    },

    async startPause(id) {
        const state = await App.api('/api/pause/start', { method: 'POST', body: { id } });
        const until = new Date(state.ends_at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        App.toast(`Blocking paused until ${until}`, 'warning');
        this.render(document.getElementById('content'));
    },

    async endPause() {
        await App.api('/api/pause/end', { method: 'POST', body: {} });
        App.toast('Blocking is back on', 'success');
        this.render(document.getElementById('content'));
    },

    async toggleWhitelist(enabled) {
        if (enabled) {
            const result = await App.api('/api/focus-mode/enable', {
                method: 'POST',
                body: {},
            });
            App.setFocusModeActive(true);
            const suffix = result.allowed_app ? `; ${result.allowed_app} stays allowed` : '';
            App.toast(`Focus Mode enabled${suffix}`, 'warning');
            this.render(document.getElementById('content'));
            return;
        }

        if (await App.exitFocusMode({ refresh: false })) {
            this.render(document.getElementById('content'));
        }
    },

    async addBlock(prefillAppName = '') {
        const appNames = await App.getAppSuggestions();
        App.openModal(`
            <div class="pixel-modal">
                <h2 class="pixel-modal__title">BANISH A RESIDENT</h2>
                <div class="pixel-modal__group">
                    <label class="pixel-modal__label">RESIDENT</label>
                    <input class="pixel-modal__input" type="text" id="blockAppName" list="blockAppOptions" placeholder="choose or type an app" value="${App.escapeAttr(prefillAppName)}">
                    ${App.appDatalist('blockAppOptions', appNames)}
                </div>
                <div class="pixel-modal__group">
                    <label class="pixel-modal__label">DECREE</label>
                    <select class="pixel-modal__input" id="blockType" onchange="document.getElementById('limitFields').style.display = this.value === 'limit' ? 'grid' : 'none'">
                        <option value="always">Always banished</option>
                        <option value="limit">After time limit</option>
                    </select>
                </div>
                <div class="pixel-modal__row" id="limitFields" style="display: none;">
                    <div class="pixel-modal__group">
                        <label class="pixel-modal__label">HOURS</label>
                        <input class="pixel-modal__input" type="number" id="blockHours" min="0" max="23" value="1">
                    </div>
                    <div class="pixel-modal__group">
                        <label class="pixel-modal__label">MINUTES</label>
                        <input class="pixel-modal__input" type="number" id="blockMinutes" min="0" max="59" value="0">
                    </div>
                </div>
                ${this.scheduleFields()}
                <div class="pixel-modal__actions">
                    <button class="pixel-button" onclick="this.closest('.modal-overlay').remove()">CANCEL</button>
                    <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => Blocker.saveBlock())">BANISH</button>
                </div>
            </div>
        `, '#blockAppName');
    },

    async saveBlock() {
        const appName = document.getElementById('blockAppName').value.trim();
        if (!appName) return;
        const blockType = document.getElementById('blockType').value;
        let limit = null;
        if (blockType === 'limit') {
            const h = parseInt(document.getElementById('blockHours').value) || 0;
            const m = parseInt(document.getElementById('blockMinutes').value) || 0;
            limit = h * 60 + m;
            if (limit <= 0) return;
        }
        const schedule = this.readSchedule();
        const saved = await App.postWithConfirm(
            '/api/blocks',
            { app_name: appName, block_type: 'blocked', daily_limit_minutes: limit, schedule },
            { title: 'CLOSE THIS APP?', confirmLabel: 'BANISH' },
        );
        if (!saved) return;
        App.invalidateAppSuggestions();
        document.querySelector('.modal-overlay')?.remove();
        App.toast(`${appName} banished`, 'success');
        const content = document.getElementById('content');
        await this.render(content);
        this._celebrateAdd(content, appName);
    },

    async addWhitelist(prefillAppName = '') {
        const appNames = await App.getAppSuggestions();
        App.openModal(`
            <div class="pixel-modal">
                <h2 class="pixel-modal__title">WHITELIST A RESIDENT</h2>
                <div class="pixel-modal__group">
                    <label class="pixel-modal__label">RESIDENT</label>
                    <input class="pixel-modal__input" type="text" id="whitelistAppName" list="whitelistAppOptions" placeholder="choose or type an app" value="${App.escapeAttr(prefillAppName)}">
                    ${App.appDatalist('whitelistAppOptions', appNames)}
                </div>
                <div class="pixel-modal__actions">
                    <button class="pixel-button" onclick="this.closest('.modal-overlay').remove()">CANCEL</button>
                    <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Blocker.saveWhitelist())">ALLOW</button>
                </div>
            </div>
        `, '#whitelistAppName');
    },

    async saveWhitelist() {
        const appName = document.getElementById('whitelistAppName').value.trim();
        if (!appName) return;
        await App.api('/api/blocks', {
            method: 'POST',
            body: { app_name: appName, block_type: 'whitelisted' },
        });
        App.invalidateAppSuggestions();
        document.querySelector('.modal-overlay').remove();
        App.toast(`${appName} added to whitelist`, 'success');
        const content = document.getElementById('content');
        await this.render(content);
        this._celebrateAdd(content, appName);
    },

    async removeBlock(appName) {
        const content = document.getElementById('content');
        const node = content?.querySelector(`.rule-entry[data-app-name="${CSS.escape(appName)}"]`);
        await this._celebrateRemove(node);
        await App.api(`/api/blocks/${encodeURIComponent(appName)}`, { method: 'DELETE' });
        App.invalidateAppSuggestions();
        App.toast(`${appName} decree lifted`, 'info');
        this.render(content);
    },

    // Chalk-write the freshly added rule entry, dust at its leading edge.
    _celebrateAdd(content, appName) {
        const node = content?.querySelector(`.rule-entry[data-app-name="${CSS.escape(appName)}"]`);
        if (!node) return;
        node.classList.add('effect-chalk-write');
        setTimeout(() => node.classList.remove('effect-chalk-write'), 380);

        const host = content.querySelector('.fade-in') || content;
        if (!host.style.position) host.style.position = 'relative';
        const hostRect = host.getBoundingClientRect();
        const nodeRect = node.getBoundingClientRect();
        Effects.chalkDust(host, {
            x: nodeRect.left - hostRect.left + 24,
            y: nodeRect.top - hostRect.top + nodeRect.height / 2,
        });
    },

    // Chalk-erase the entry, then resolve so the caller can fire the DELETE.
    _celebrateRemove(node) {
        return new Promise(resolve => {
            if (!node || App.prefersReducedMotion()) return resolve();
            node.classList.add('effect-chalk-erase');
            setTimeout(() => { node.classList.remove('effect-chalk-erase'); resolve(); }, 320);
        });
    },

    async toggleCategory(category, block) {
        if (block) {
            App.openModal(`
                <div class="pixel-modal">
                    <h2 class="pixel-modal__title">BLOCK ${App.escapeHtml(category.toUpperCase())}?</h2>
                    <p class="schedule-hint">Every resident in ${App.escapeHtml(category)} gets sent home.</p>
                    ${this.scheduleFields()}
                    <div class="pixel-modal__actions">
                        <button class="pixel-button" onclick="this.closest('.modal-overlay').remove()">CANCEL</button>
                        <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => Blocker.saveCategoryBlock(${App.inlineArg(category)}))">BANISH ALL</button>
                    </div>
                </div>
            `, '#scheduleKind');
            return;
        } else {
            await App.api(`/api/category-blocks/${encodeURIComponent(category)}`, { method: 'DELETE' });
            App.toast(`${category} residents pardoned`, 'info');
        }
        this.render(document.getElementById('content'));
    },

    async saveCategoryBlock(category) {
        const schedule = this.readSchedule();
        document.querySelector('.modal-overlay')?.remove();
        const saved = await App.postWithConfirm(
            '/api/category-blocks',
            { category_name: category, schedule },
            { title: 'CLOSE THIS APP?', confirmLabel: 'BANISH ALL' },
        );
        if (!saved) return;
        App.toast(`${category} residents banished`, 'warning');
        this.render(document.getElementById('content'));
    },
};
