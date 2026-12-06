/* ── Settings View ────────────────────────────────────────────────── */

const Settings = {
    async render(container) {
        destroyCharts();
        const cloud = !!(window.Auth && Auth.configured && Auth.configured());
        const [settings, categories, devices] = await Promise.all([
            App.api('/api/settings'),
            App.api('/api/categories'),
            cloud ? App.api('/v1/devices').catch(() => []) : Promise.resolve(null),
        ]);
        let marker = 0;
        const mark = () => String(++marker).padStart(2, '0');

        const parsedIdleTimeout = parseInt(settings.idle_timeout_minutes ?? '5', 10);
        const idleTimeout = Number.isFinite(parsedIdleTimeout) ? Math.min(120, Math.max(0, parsedIdleTimeout)) : 5;
        const ghostMode = String(settings.ghost_mode ?? '0') === '1';

        const catGroups = {};
        categories.forEach(c => {
            if (!catGroups[c.category]) catGroups[c.category] = [];
            catGroups[c.category].push(c.app_name);
        });

        const today = toLocalDateString();
        const weekAgoDate = new Date();
        weekAgoDate.setDate(weekAgoDate.getDate() - 7);
        const weekAgo = toLocalDateString(weekAgoDate);

        container.innerHTML = `
            <div class="fade-in study-view">
                <div class="page-bar">
                    ${App.backToIsleButton()}
                    <h1 class="page-heading">The Mayor's Study</h1>
                </div>

                <div class="study-room">
                    <div class="study-room__shelves" aria-hidden="true">
                        <span></span><span></span><span></span><span></span>
                    </div>

                    <div class="study-room__grid">
                        <section class="study-section study-section--tracking">
                            <div class="study-section__header">
                                <div class="study-section__heading">
                                    <span class="study-section__marker">${mark()}</span>
                                    <h2 class="study-section__title">TRACKING</h2>
                                </div>
                            </div>
                            <div class="study-panel study-panel--tracking">
                                <div class="study-panel__icon" aria-hidden="true">IDLE</div>
                                <div class="study-panel__body">
                                    <div class="study-row">
                                        <div>
                                            <div class="study-row__label">IDLE DETECTION</div>
                                            <div class="study-row__detail">Stop counting screen time after no keyboard or pointer activity.</div>
                                        </div>
                                    </div>
                                    <div class="study-form study-form--compact">
                                        <div class="pixel-modal__group">
                                            <label class="pixel-modal__label">IDLE TIMEOUT (min)</label>
                                            <input class="pixel-modal__input" type="number" id="idleTimeoutMinutes" min="0" max="120" value="${idleTimeout}">
                                        </div>
                                        <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Settings.saveIdleTimeout())">SAVE</button>
                                    </div>
                                    <div class="study-note">Use 0 minutes to disable idle detection.</div>
                                </div>
                            </div>
                        </section>

                        <section class="study-section study-section--privacy">
                            <div class="study-section__header">
                                <div class="study-section__heading">
                                    <span class="study-section__marker">${mark()}</span>
                                    <h2 class="study-section__title">PRIVACY</h2>
                                </div>
                            </div>
                            <div class="study-panel study-panel--privacy">
                                <div class="study-panel__icon" aria-hidden="true">HASH</div>
                                <div class="study-panel__body">
                                    <div class="study-row">
                                        <div>
                                            <div class="study-row__label">GHOST MODE</div>
                                            <div class="study-row__detail">Hash app names before they leave this Mac. The cloud sees opaque tokens; this dashboard still shows real names because it reads the local file.</div>
                                        </div>
                                        <label class="rule-board__toggle" aria-label="Toggle Ghost Mode">
                                            <input type="checkbox" id="ghostModeToggle" ${ghostMode ? 'checked' : ''} onchange="App.runAction(() => Settings.toggleGhostMode(this.checked))">
                                            <span class="rule-board__knob" aria-hidden="true"></span>
                                        </label>
                                    </div>
                                    <div class="study-note">Salt stays on this device. See <a href="/docs/privacy.md" target="_blank" rel="noopener">privacy policy</a> for trade-offs.</div>
                                </div>
                            </div>
                        </section>

                        <section class="study-section study-section--export">
                            <div class="study-section__header">
                                <div class="study-section__heading">
                                    <span class="study-section__marker">${mark()}</span>
                                    <h2 class="study-section__title">DATA EXPORT</h2>
                                </div>
                            </div>
                            <div class="study-panel study-panel--export">
                                <div class="study-panel__icon" aria-hidden="true">CSV</div>
                                <div class="study-panel__body">
                                    <div class="study-row">
                                        <div>
                                            <div class="study-row__label">EXPORT YOUR DATA</div>
                                            <div class="study-row__detail">Download a CSV or JSON dump of your sessions.</div>
                                        </div>
                                    </div>
                                    <div class="study-form study-form--export">
                                        <div class="pixel-modal__group">
                                            <label class="pixel-modal__label">START DATE</label>
                                            <input class="pixel-modal__input" type="date" id="exportStart" value="${weekAgo}">
                                        </div>
                                        <div class="pixel-modal__group">
                                            <label class="pixel-modal__label">END DATE</label>
                                            <input class="pixel-modal__input" type="date" id="exportEnd" value="${today}">
                                        </div>
                                        <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Settings.exportData('csv'))">EXPORT CSV</button>
                                        <button class="pixel-button" onclick="App.runAction(() => Settings.exportData('json'))">EXPORT JSON</button>
                                    </div>
                                    <div class="study-divider" aria-hidden="true"></div>
                                    <div class="study-row">
                                        <div>
                                            <div class="study-row__label">FULL ARCHIVE</div>
                                            <div class="study-row__detail">Download every row stored for this account in one JSON file.</div>
                                        </div>
                                        <button class="pixel-button" onclick="App.runAction(() => Settings.exportFull())">DOWNLOAD ARCHIVE</button>
                                    </div>
                                    ${cloud ? '' : `
                                    <div class="study-divider" aria-hidden="true"></div>
                                    <div class="study-row">
                                        <div>
                                            <div class="study-row__label">RESTORE FROM ARCHIVE</div>
                                            <div class="study-row__detail">Merge a full archive back in. Nothing here is overwritten, and restored history stays on this Mac.</div>
                                        </div>
                                        <label class="pixel-button study-file-button">
                                            CHOOSE FILE
                                            <input type="file" accept="application/json,.json" onchange="App.runAction(() => Settings.importArchive(this))">
                                        </label>
                                    </div>`}
                                </div>
                            </div>
                        </section>

                        ${cloud ? this.devicesSection(devices || [], mark()) + this.timezoneSection(settings, mark()) : ''}

                        <section class="study-section study-section--danger">
                            <div class="study-section__header">
                                <div class="study-section__heading">
                                    <span class="study-section__marker">${mark()}</span>
                                    <h2 class="study-section__title">DANGER ZONE</h2>
                                </div>
                            </div>
                            <div class="study-panel study-panel--danger">
                                <div class="study-panel__icon" aria-hidden="true">STOP</div>
                                <div class="study-panel__body">
                                    <div class="study-row">
                                        <div>
                                            <div class="study-row__label">DELETE ALL DATA</div>
                                            <div class="study-row__detail">Wipe every session, decree, and reward this account holds. This cannot be undone.</div>
                                        </div>
                                        <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => Settings.confirmDelete())">DELETE EVERYTHING</button>
                                    </div>
                                </div>
                            </div>
                        </section>

                        <section class="study-section study-section--wide study-section--categories">
                            <div class="study-section__header">
                                <div class="study-section__heading">
                                    <span class="study-section__marker">${mark()}</span>
                                    <h2 class="study-section__title">CATEGORIES</h2>
                                </div>
                                <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Settings.addCategory())">CATEGORIZE</button>
                            </div>
                            <p class="rule-board__copy">Assign residents to categories for decrees and the Chronicle breakdown.</p>
                            <div class="category-catalog">
                                ${Object.entries(catGroups).map(([cat, apps]) => {
                                    const categoryName = App.escapeHtml(cat);
                                    const appList = apps.slice(0, 8).map(app => App.escapeHtml(app)).join(', ');
                                    const overflow = apps.length > 8 ? `, +${apps.length - 8} more` : '';
                                    return `
                                        <div class="category-card" style="--category-card-color: ${App.categoryColor(cat)}">
                                            <div class="category-card__header">
                                                <span class="category-card__name">${categoryName}</span>
                                                <span class="category-card__count">${apps.length} apps</span>
                                            </div>
                                            <div class="category-card__apps">${appList}${overflow}</div>
                                        </div>
                                    `;
                                }).join('')}
                            </div>
                        </section>

                        <section class="study-section study-section--wide study-section--shortcuts">
                            <div class="study-section__header">
                                <div class="study-section__heading">
                                    <span class="study-section__marker">${mark()}</span>
                                    <h2 class="study-section__title">SHORTCUTS</h2>
                                </div>
                            </div>
                            <div class="kbd-scroll">
                                <div class="kbd-scroll__row">
                                    <span class="kbd-scroll__keys"><span class="kbd-scroll__key">←</span><span class="kbd-scroll__key">→</span></span>
                                    <span>Navigate dates</span>
                                </div>
                                <div class="kbd-scroll__row">
                                    <span class="kbd-scroll__keys"><span class="kbd-scroll__key">/</span></span>
                                    <span>Search residents</span>
                                </div>
                                <div class="kbd-scroll__row">
                                    <span class="kbd-scroll__keys"><span class="kbd-scroll__key">1</span>-<span class="kbd-scroll__key">8</span></span>
                                    <span>Switch tabs</span>
                                </div>
                                <div class="kbd-scroll__row">
                                    <span class="kbd-scroll__keys"><span class="kbd-scroll__key">Esc</span></span>
                                    <span>Close modals</span>
                                </div>
                            </div>
                        </section>

                        <section class="study-section study-section--wide study-section--about">
                            <div class="study-section__header">
                                <div class="study-section__heading">
                                    <span class="study-section__marker">${mark()}</span>
                                    <h2 class="study-section__title">ABOUT</h2>
                                </div>
                            </div>
                            <div class="about-study">
                                <div class="about-study__sigil" aria-hidden="true"><span></span></div>
                                <div>
                                    <div class="about-study__title">DETOX ISLE</div>
                                    <div class="about-study__copy">
                                        A private screen-time tracker for macOS.<br>
                                        Monitor polls every 2 seconds. Data stays on this Mac.<br>
                                        <a href="/docs/privacy.md" target="_blank" rel="noopener">Privacy policy</a>
                                        &nbsp;|&nbsp;
                                        <a href="/docs/terms.md" target="_blank" rel="noopener">Terms of service</a>
                                    </div>
                                </div>
                            </div>
                        </section>
                    </div>
                </div>
            </div>
        `;
    },

    async exportData(format) {
        const start = document.getElementById('exportStart').value;
        const end = document.getElementById('exportEnd').value;
        if (!start || !end) {
            App.toast('Please select both start and end dates', 'warning');
            return;
        }
        if (start > end) {
            App.toast('Start date must be before end date', 'warning');
            return;
        }

        const url = `/api/export/${format}?start=${start}&end=${end}`;

        if (format === 'csv') {
            const a = document.createElement('a');
            a.href = url;
            a.download = `detox-export-${start}-to-${end}.csv`;
            a.click();
            App.toast('CSV download started', 'success');
        } else {
            const a = document.createElement('a');
            a.href = url;
            a.download = `detox-export-${start}-to-${end}.json`;
            a.click();
            App.toast('JSON download started', 'success');
        }
    },

    async exportFull() {
        const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
        const a = document.createElement('a');
        a.download = `detox-full-export-${stamp}.json`;
        if (window.Auth && Auth.configured && Auth.configured()) {
            // The cloud needs the sign-in token, which a plain link can't send.
            const data = await App.api('/api/export/full');
            a.href = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: 'application/json' }));
            setTimeout(() => URL.revokeObjectURL(a.href), 10000);
        } else {
            a.href = '/api/export/full';
        }
        a.click();
        App.toast('Archive download started', 'success');
    },

    async importArchive(input) {
        const file = input.files && input.files[0];
        input.value = '';
        if (!file) return;
        let payload;
        try {
            payload = JSON.parse(await file.text());
        } catch (_) {
            throw new Error("That file isn't valid JSON.");
        }
        const tables = (payload && payload.tables) || {};
        const usageRows = ['app_usage', 'sessions', 'pickups']
            .reduce((sum, name) => sum + ((tables[name] || []).length), 0);
        const ok = await App.confirmDialog(
            'RESTORE THIS ARCHIVE?',
            `It holds ${usageRows.toLocaleString()} usage rows plus rules and settings. Rows you already have are skipped; nothing is overwritten.`,
            'RESTORE',
        );
        if (!ok) return;
        const result = await App.api('/api/import', { method: 'POST', body: payload });
        const added = result.imported || {};
        const usage = (added.app_usage || 0) + (added.sessions || 0) + (added.pickups || 0);
        const rules = (added.app_blocks || 0) + (added.category_blocks || 0) + (added.goals || 0);
        App.toast(`Restored ${usage.toLocaleString()} usage rows and ${rules} rules`, 'success');
        (result.skipped || []).forEach(note => App.toast(note, 'info'));
        this.render(document.getElementById('content'));
    },

    devicesSection(devices, marker) {
        const when = iso => {
            if (!iso) return 'never synced';
            const d = new Date(iso);
            return `last synced ${d.toLocaleDateString()} ${d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;
        };
        return `
            <section class="study-section study-section--devices">
                <div class="study-section__header">
                    <div class="study-section__heading">
                        <span class="study-section__marker">${marker}</span>
                        <h2 class="study-section__title">DEVICES</h2>
                    </div>
                </div>
                <div class="study-panel study-panel--devices">
                    <div class="study-panel__icon" aria-hidden="true">MACS</div>
                    <div class="study-panel__body">
                        ${devices.length ? devices.map(device => `
                            <div class="study-row">
                                <div>
                                    <div class="study-row__label">${App.escapeHtml(device.device_name || 'Unnamed Mac')}</div>
                                    <div class="study-row__detail">${App.escapeHtml(when(device.last_sync_at))}${device.agent_version ? ` · Detox ${App.escapeHtml(device.agent_version)}` : ''}</div>
                                </div>
                                <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => Settings.revokeDevice(${App.inlineArg(device.id)}, ${App.inlineArg(device.device_name || 'this Mac')}))">REVOKE</button>
                            </div>
                        `).join('<div class="study-divider" aria-hidden="true"></div>') : `
                            <div class="study-row__detail">No Macs are paired. Pair one from the Detox menu bar.</div>
                        `}
                    </div>
                </div>
            </section>
        `;
    },

    async revokeDevice(id, name) {
        const ok = await App.confirmDialog(
            'REVOKE THIS MAC?',
            `${name} stops syncing right away and has to be paired again. Its data already in the cloud stays.`,
            'REVOKE',
        );
        if (!ok) return;
        await App.api(`/v1/devices/${encodeURIComponent(id)}`, { method: 'DELETE' });
        App.toast(`${name} revoked`, 'success');
        this.render(document.getElementById('content'));
    },

    timezoneSection(settings, marker) {
        const manual = settings.timezone_source === 'manual';
        const current = settings.timezone || '';
        const zones = (Intl.supportedValuesOf ? Intl.supportedValuesOf('timeZone') : [current]).filter(Boolean);
        const autoLabel = !manual && current ? `Automatic (from your Mac: ${current})` : 'Automatic (from your Mac)';
        return `
            <section class="study-section study-section--timezone">
                <div class="study-section__header">
                    <div class="study-section__heading">
                        <span class="study-section__marker">${marker}</span>
                        <h2 class="study-section__title">TIME ZONE</h2>
                    </div>
                </div>
                <div class="study-panel study-panel--timezone">
                    <div class="study-panel__icon" aria-hidden="true">TIME</div>
                    <div class="study-panel__body">
                        <div class="study-row">
                            <div>
                                <div class="study-row__label">DAYS END AT MIDNIGHT IN</div>
                                <div class="study-row__detail">Decides which day usage, Sunlight and streaks count toward.</div>
                            </div>
                            <select class="pixel-modal__input" id="timezoneSelect" aria-label="Time zone" onchange="App.runAction(() => Settings.saveTimezone(this.value))">
                                <option value="auto" ${manual ? '' : 'selected'}>${App.escapeHtml(autoLabel)}</option>
                                ${zones.map(zone => `<option value="${App.escapeAttr(zone)}" ${manual && zone === current ? 'selected' : ''}>${App.escapeHtml(zone.replace(/_/g, ' '))}</option>`).join('')}
                            </select>
                        </div>
                    </div>
                </div>
            </section>
        `;
    },

    async saveTimezone(value) {
        await App.api('/api/settings', { method: 'POST', body: { timezone: value } });
        App.toast(value === 'auto' ? 'Time zone follows your Mac again' : `Time zone set to ${value}`, 'success');
        this.render(document.getElementById('content'));
    },

    async confirmDelete() {
        App.openModal(`
            <div class="pixel-modal">
                <h2 class="pixel-modal__title">DELETE EVERYTHING?</h2>
                <p class="rule-board__copy">Every session, decree, reward, and inventory item tied to this account will be erased. The Mayor cannot recover them. Type <code>DELETE</code> below to proceed.</p>
                <div class="pixel-modal__group">
                    <label class="pixel-modal__label">CONFIRMATION</label>
                    <input class="pixel-modal__input" type="text" id="deleteConfirm" placeholder="DELETE" autocomplete="off">
                </div>
                <div class="pixel-modal__actions">
                    <button class="pixel-button" onclick="this.closest('.modal-overlay').remove()">CANCEL</button>
                    <button class="pixel-button pixel-button--danger" onclick="App.runAction(() => Settings.runDelete())">DELETE</button>
                </div>
            </div>
        `, '#deleteConfirm');
    },

    async runDelete() {
        const value = document.getElementById('deleteConfirm').value.trim();
        if (value !== 'DELETE') {
            App.toast('Type DELETE exactly to proceed', 'warning');
            return;
        }
        await App.api('/api/data/delete', {
            method: 'POST',
            body: { confirmation: 'DELETE' },
        });
        document.querySelector('.modal-overlay')?.remove();
        App.toast('All data wiped. Reloading.', 'success');
        setTimeout(() => window.location.reload(), 800);
    },

    async toggleGhostMode(enabled) {
        await App.api('/api/settings', {
            method: 'POST',
            body: { ghost_mode: enabled ? '1' : '0' },
        });
        App.toast(enabled ? 'Ghost Mode on, app names hashed before leaving' : 'Ghost Mode off, app names sent in cleartext', 'success');
    },

    async saveIdleTimeout() {
        const input = document.getElementById('idleTimeoutMinutes');
        const minutes = Math.min(120, Math.max(0, parseInt(input.value, 10) || 0));
        await App.api('/api/settings', {
            method: 'POST',
            body: { idle_timeout_minutes: String(minutes) },
        });
        input.value = minutes;
        App.toast(minutes === 0 ? 'Idle detection disabled' : `Idle timeout set to ${minutes}m`, 'success');
    },

    async addCategory(prefillAppName = '') {
        const [appNames, categories] = await Promise.all([
            App.getAppSuggestions(),
            App.api('/api/categories'),
        ]);
        const categoryOptions = [...new Set([
            'Productivity',
            'Communication',
            'Social',
            'Entertainment',
            'Utilities',
            ...categories.map(c => c.category),
        ])];
        const existing = categories.find(c => c.app_name === prefillAppName);
        const selectedCategory = existing ? existing.category : 'Productivity';

        App.openModal(`
            <div class="pixel-modal">
                <h2 class="pixel-modal__title">CATEGORIZE RESIDENT</h2>
                <div class="pixel-modal__group">
                    <label class="pixel-modal__label">RESIDENT</label>
                    <input class="pixel-modal__input" type="text" id="catAppName" list="categoryAppOptions" placeholder="choose or type an app" value="${App.escapeAttr(prefillAppName)}">
                    ${App.appDatalist('categoryAppOptions', appNames)}
                </div>
                <div class="pixel-modal__group">
                    <label class="pixel-modal__label">CATEGORY</label>
                    <input class="pixel-modal__input" type="text" id="catCategory" list="categoryOptions" value="${App.escapeAttr(selectedCategory)}">
                    ${App.datalist('categoryOptions', categoryOptions)}
                </div>
                <div class="pixel-modal__actions">
                    <button class="pixel-button" onclick="this.closest('.modal-overlay').remove()">CANCEL</button>
                    <button class="pixel-button pixel-button--primary" onclick="App.runAction(() => Settings.saveCategory())">SAVE</button>
                </div>
            </div>
        `, '#catAppName');
    },

    async saveCategory() {
        const appName = document.getElementById('catAppName').value.trim();
        const category = document.getElementById('catCategory').value.trim();
        if (!appName || !category) return;

        await App.api('/api/categories', {
            method: 'POST',
            body: { app_name: appName, category },
        });
        App.invalidateAppSuggestions();
        document.querySelector('.modal-overlay').remove();
        App.toast(`${appName} categorized as ${category}`, 'success');
        if (App.currentTab === 'settings') {
            this.render(document.getElementById('content'));
        } else {
            App.refresh();
        }
    },
};
