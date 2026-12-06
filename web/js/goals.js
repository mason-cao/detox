/* ── Goals & Limits View ──────────────────────────────────────────── */

const Goals = {
    async render(container) {
        destroyCharts();
        const [goals, settings] = await Promise.all([
            App.api('/api/goals'),
            App.api('/api/settings'),
        ]);
        const bedtimeLock = settings.bedtime_lock === '1';
        const wakeTime = settings.wake_time || '07:00';

        const dailyGoals = goals.filter(g => g.type === 'daily_total');
        const appGoals = goals.filter(g => g.type === 'app_limit');
        const bedtimeGoals = goals.filter(g => g.type === 'bedtime');

        container.innerHTML = `
            <div class="fade-in charter-view">
                <div class="page-bar">
                    ${App.backToIsleButton()}
                    <h1 class="page-heading">The Town Charter</h1>
                </div>

                <div class="charter-scroll">
                    <div class="charter-scroll__rod charter-scroll__rod--top" aria-hidden="true"></div>
                    <div class="charter-scroll__paper">
                        <div class="charter-scroll__crest" aria-hidden="true">
                            <span></span>
                            <span></span>
                            <span></span>
                        </div>

                        <div class="charter-section charter-section--daily">
                            <div class="charter-section__header">
                                <div class="charter-section__heading">
                                    <span class="charter-section__sigil" aria-hidden="true">DAY</span>
                                    <h2 class="charter-section__title">DAILY SCREEN-TIME DECREE</h2>
                                </div>
                                ${dailyGoals.length === 0 ? `<button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Goals.addDailyGoal())">ISSUE</button>` : ''}
                            </div>
                            ${dailyGoals.length > 0 ? dailyGoals.map(g => `
                                <div class="decree decree--daily">
                                    <div class="decree__seal" aria-hidden="true">D</div>
                                    <div class="decree__text">
                                        <div class="decree__kind">DAILY LIMIT</div>
                                        <div class="decree__body">${App.formatTime(g.target_minutes)} per day</div>
                                    </div>
                                    <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => Goals.removeGoal(${g.id}))">REPEAL</button>
                                </div>
                            `).join('') : `<div class="decree-empty">No daily decree. Issue one to be warned when you exceed it.</div>`}
                        </div>

                        <div class="charter-section charter-section--resident">
                            <div class="charter-section__header">
                                <div class="charter-section__heading">
                                    <span class="charter-section__sigil" aria-hidden="true">APP</span>
                                    <h2 class="charter-section__title">PER-RESIDENT DECREES</h2>
                                </div>
                                <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Goals.addAppLimit())">ADD</button>
                            </div>
                            ${appGoals.length > 0 ? appGoals.map(g => `
                                <div class="decree decree--resident">
                                    <div class="decree__seal" aria-hidden="true">R</div>
                                    <div class="decree__text">
                                        <div class="decree__kind">APP LIMIT</div>
                                        <div class="decree__body">${App.escapeHtml(g.app_name)}: ${App.formatTime(g.target_minutes)}/day</div>
                                    </div>
                                    <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => Goals.removeGoal(${g.id}))">REPEAL</button>
                                </div>
                            `).join('') : `<div class="decree-empty">No per-resident decrees in effect.</div>`}
                        </div>

                        <div class="charter-section charter-section--bedtime">
                            <div class="charter-section__header">
                                <div class="charter-section__heading">
                                    <span class="charter-section__sigil" aria-hidden="true">BELL</span>
                                    <h2 class="charter-section__title">BEDTIME BELL</h2>
                                </div>
                                ${bedtimeGoals.length === 0 ? `<button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Goals.addBedtime())">SET</button>` : ''}
                            </div>
                            ${bedtimeGoals.length > 0 ? bedtimeGoals.map(g => {
                                const hr = g.bedtime_hour;
                                const min = (g.bedtime_minute || 0).toString().padStart(2, '0');
                                const ampm = hr >= 12 ? 'PM' : 'AM';
                                const h12 = hr > 12 ? hr - 12 : (hr === 0 ? 12 : hr);
                                return `
                                <div class="decree decree--bedtime">
                                    <div class="decree__seal" aria-hidden="true">B</div>
                                    <div class="decree__text">
                                        <div class="decree__kind">BEDTIME</div>
                                        <div class="decree__body">${h12}:${min} ${ampm}</div>
                                    </div>
                                    <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => Goals.removeGoal(${g.id}))">REPEAL</button>
                                </div>
                                <div class="rule-toggle-panel bedtime-lock">
                                    <div>
                                        <div class="rule-toggle-panel__title">LOCK UNTIL MORNING</div>
                                        <div class="rule-toggle-panel__detail">From the bell until wake time, only whitelisted residents stay open. Pausing still works, with its wait.</div>
                                        <label class="bedtime-lock__wake">
                                            WAKE AT
                                            <input class="pixel-modal__input" type="time" id="wakeTime" value="${App.escapeAttr(wakeTime)}" onchange="App.runAction(() => Goals.saveWakeTime(this.value))">
                                        </label>
                                    </div>
                                    <label class="rule-board__toggle" aria-label="Lock apps from bedtime until wake time">
                                        <input type="checkbox" ${bedtimeLock ? 'checked' : ''} onchange="App.runAction(() => Goals.toggleBedtimeLock(event.target.checked))">
                                        <span class="rule-board__knob" aria-hidden="true"></span>
                                    </label>
                                </div>`;
                            }).join('') : `<div class="decree-empty">No bedtime bell set.</div>`}
                        </div>
                    </div>
                    <div class="charter-scroll__rod charter-scroll__rod--bottom" aria-hidden="true"></div>
                </div>
            </div>
        `;
    },

    async toggleBedtimeLock(enabled) {
        await App.api('/api/settings', { method: 'POST', body: { bedtime_lock: enabled ? '1' : '0' } });
        App.toast(enabled ? 'Bedtime lock on' : 'Bedtime lock off', enabled ? 'warning' : 'info');
    },

    async saveWakeTime(value) {
        if (!value) return;
        await App.api('/api/settings', { method: 'POST', body: { wake_time: value } });
        App.toast(`Wake time set to ${value}`, 'success');
    },

    addDailyGoal() {
        App.openModal(`
            <div class="pixel-modal">
                <h2 class="pixel-modal__title">ISSUE DAILY DECREE</h2>
                <div class="pixel-modal__row">
                    <div class="pixel-modal__group">
                        <label class="pixel-modal__label">HOURS</label>
                        <input class="pixel-modal__input" type="number" id="goalHours" min="0" max="23" value="2">
                    </div>
                    <div class="pixel-modal__group">
                        <label class="pixel-modal__label">MINUTES</label>
                        <input class="pixel-modal__input" type="number" id="goalMinutes" min="0" max="59" value="0">
                    </div>
                </div>
                <div class="pixel-modal__actions">
                    <button class="pixel-button" onclick="this.closest('.modal-overlay').remove()">CANCEL</button>
                    <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Goals.saveDailyGoal())">SAVE</button>
                </div>
            </div>
        `, '#goalHours');
    },

    async saveDailyGoal() {
        const hours = parseInt(document.getElementById('goalHours').value) || 0;
        const minutes = parseInt(document.getElementById('goalMinutes').value) || 0;
        const total = hours * 60 + minutes;
        if (total <= 0) return;

        await App.api('/api/goals', {
            method: 'POST',
            body: { type: 'daily_total', target_minutes: total },
        });
        document.querySelector('.modal-overlay').remove();
        App.toast(`Daily goal set to ${App.formatTime(total)}`, 'success');
        const content = document.getElementById('content');
        await this.render(content);
        this._celebrateSave(content);
    },

    async addAppLimit(prefillAppName = '') {
        const appNames = await App.getAppSuggestions();
        App.openModal(`
            <div class="pixel-modal">
                <h2 class="pixel-modal__title">ADD RESIDENT DECREE</h2>
                <div class="pixel-modal__group">
                    <label class="pixel-modal__label">RESIDENT</label>
                    <input class="pixel-modal__input" type="text" id="limitAppName" list="limitAppOptions" placeholder="choose or type an app" value="${App.escapeAttr(prefillAppName)}">
                    ${App.appDatalist('limitAppOptions', appNames)}
                </div>
                <div class="pixel-modal__row">
                    <div class="pixel-modal__group">
                        <label class="pixel-modal__label">HOURS</label>
                        <input class="pixel-modal__input" type="number" id="limitHours" min="0" max="23" value="1">
                    </div>
                    <div class="pixel-modal__group">
                        <label class="pixel-modal__label">MINUTES</label>
                        <input class="pixel-modal__input" type="number" id="limitMinutes" min="0" max="59" value="0">
                    </div>
                </div>
                <div class="pixel-modal__actions">
                    <button class="pixel-button" onclick="this.closest('.modal-overlay').remove()">CANCEL</button>
                    <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Goals.saveAppLimit())">SAVE</button>
                </div>
            </div>
        `, '#limitAppName');
    },

    async saveAppLimit() {
        const appName = document.getElementById('limitAppName').value.trim();
        const hours = parseInt(document.getElementById('limitHours').value) || 0;
        const minutes = parseInt(document.getElementById('limitMinutes').value) || 0;
        const total = hours * 60 + minutes;
        if (!appName || total <= 0) return;

        await App.api('/api/goals', {
            method: 'POST',
            body: { type: 'app_limit', app_name: appName, target_minutes: total },
        });
        App.invalidateAppSuggestions();
        document.querySelector('.modal-overlay').remove();
        App.toast(`Limit set: ${appName}: ${App.formatTime(total)}/day`, 'success');
        if (App.currentTab === 'goals') {
            const content = document.getElementById('content');
            await this.render(content);
            this._celebrateSave(content);
        } else {
            App.refresh();
        }
    },

    addBedtime() {
        App.openModal(`
            <div class="pixel-modal">
                <h2 class="pixel-modal__title">SET BEDTIME BELL</h2>
                <div class="pixel-modal__row">
                    <div class="pixel-modal__group">
                        <label class="pixel-modal__label">HOUR (24H)</label>
                        <input class="pixel-modal__input" type="number" id="bedHour" min="0" max="23" value="22">
                    </div>
                    <div class="pixel-modal__group">
                        <label class="pixel-modal__label">MINUTE</label>
                        <input class="pixel-modal__input" type="number" id="bedMinute" min="0" max="59" value="0">
                    </div>
                </div>
                <div class="pixel-modal__actions">
                    <button class="pixel-button" onclick="this.closest('.modal-overlay').remove()">CANCEL</button>
                    <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Goals.saveBedtime())">SAVE</button>
                </div>
            </div>
        `, '#bedHour');
    },

    async saveBedtime() {
        const hour = parseInt(document.getElementById('bedHour').value);
        const minute = parseInt(document.getElementById('bedMinute').value) || 0;
        if (isNaN(hour)) return;

        await App.api('/api/goals', {
            method: 'POST',
            body: { type: 'bedtime', bedtime_hour: hour, bedtime_minute: minute },
        });
        document.querySelector('.modal-overlay').remove();
        const ampm = hour >= 12 ? 'PM' : 'AM';
        const h12 = hour > 12 ? hour - 12 : (hour === 0 ? 12 : hour);
        App.toast(`Bedtime reminder set for ${h12}:${minute.toString().padStart(2,'0')} ${ampm}`, 'success');
        const content = document.getElementById('content');
        await this.render(content);
        this._celebrateSave(content);
    },

    async removeGoal(id) {
        await App.api(`/api/goals/${id}`, { method: 'DELETE' });
        App.toast('Goal removed', 'info');
        this.render(document.getElementById('content'));
    },

    _celebrateSave(content) {
        const host = content?.querySelector('.fade-in');
        if (!host) return;
        if (!host.style.position) host.style.position = 'relative';
        Effects.waxSeal(host, { x: host.clientWidth / 2, y: 80, text: '✓' });
    },
};
