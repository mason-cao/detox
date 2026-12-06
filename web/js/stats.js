/* ── Chronicle (stats) view ──────────────────────────────────────────── */

const Stats = {
    view: 'daily',

    async render(container) {
        destroyCharts();
        const date = App.currentDate;
        const weekStart = App.getWeekStart(date);

        const [daily, weekly, compare] = await Promise.all([
            App.api(`/api/stats/daily?date=${date}`),
            App.api(`/api/stats/weekly?week_start=${weekStart}`),
            this.view === 'weekly'
                ? App.api(`/api/stats/compare?end=${date}`).catch(() => null)
                : Promise.resolve(null),
        ]);

        container.innerHTML = `
            <div class="fade-in chronicle-view">
                <div class="page-bar">
                    ${App.backToIsleButton()}
                    <h1 class="page-heading">The Chronicle</h1>
                </div>
                <div class="chronicle-ledger chronicle-ledger--${this.view}">
                    <div class="chronicle-ledger__spine" aria-hidden="true">
                        <span></span><span></span><span></span><span></span>
                    </div>
                    <div class="chronicle-ledger__page">
                        <div class="chronicle-ledger__tools">
                            <div class="chronicle-toggle">
                                <button class="${this.view === 'daily' ? 'is-active' : ''}" onclick="Stats.view='daily'; Stats.render(document.getElementById('content'))">DAILY</button>
                                <button class="${this.view === 'weekly' ? 'is-active' : ''}" onclick="Stats.view='weekly'; Stats.render(document.getElementById('content'))">WEEKLY</button>
                            </div>
                            <div class="chronicle-datenav">
                                <button class="pixel-button" onclick="App.prevDate()">&#8249;</button>
                                <span>${App.formatDate(date)}</span>
                                <button class="pixel-button" onclick="App.nextDate()">&#8250;</button>
                            </div>
                        </div>
                        ${this.view === 'daily' ? this.renderDaily(daily) : this.renderWeekly(weekly) + this.renderCompare(compare)}
                    </div>
                </div>
            </div>
        `;
    },

    renderDaily(stats) {
        return `
            <div class="chronicle-map-strip" aria-hidden="true">
                <span>sunrise</span>
                <span>noon</span>
                <span>dusk</span>
            </div>
            <div class="chronicle-hero">
                <div class="chronicle-hero__label">TOTAL SCREEN TIME</div>
                <div class="chronicle-hero__value">${App.formatTime(stats.total_minutes)}</div>
            </div>
            <div class="chronicle-grid chronicle-grid--daily">
                <div class="chronicle-tile chronicle-tile--pickups">
                    <div class="chronicle-tile__stamp" aria-hidden="true">P</div>
                    <div class="chronicle-tile__label">PICKUPS</div>
                    <div class="chronicle-tile__value">${stats.pickups_count}</div>
                    <div class="chronicle-tile__detail">times today</div>
                </div>
                <div class="chronicle-tile chronicle-tile--pace">
                    <div class="chronicle-tile__stamp" aria-hidden="true">C</div>
                    <div class="chronicle-tile__label">CHECKING EVERY</div>
                    <div class="chronicle-tile__value">${stats.checking_every_minutes || '--'}</div>
                    <div class="chronicle-tile__detail">minutes</div>
                </div>
                <div class="chronicle-tile chronicle-tile--detox">
                    <div class="chronicle-tile__stamp" aria-hidden="true">D</div>
                    <div class="chronicle-tile__label">LONGEST DETOX</div>
                    <div class="chronicle-tile__value">${App.formatTime(stats.longest_detox_minutes)}</div>
                    <div class="chronicle-tile__detail">away from screen</div>
                </div>
                <div class="chronicle-tile chronicle-tile--session">
                    <div class="chronicle-tile__stamp" aria-hidden="true">S</div>
                    <div class="chronicle-tile__label">CONTINUOUS USE</div>
                    <div class="chronicle-tile__value">${App.formatTime(stats.continuous_use_minutes)}</div>
                    <div class="chronicle-tile__detail">longest session</div>
                </div>
                <div class="chronicle-tile chronicle-tile--first">
                    <div class="chronicle-tile__stamp" aria-hidden="true">AM</div>
                    <div class="chronicle-tile__label">FIRST PICKUP</div>
                    <div class="chronicle-tile__value">${stats.first_pickup || '--'}</div>
                </div>
                <div class="chronicle-tile chronicle-tile--last">
                    <div class="chronicle-tile__stamp" aria-hidden="true">PM</div>
                    <div class="chronicle-tile__label">LAST PICKUP</div>
                    <div class="chronicle-tile__value">${stats.last_pickup || '--'}</div>
                </div>
                <div class="chronicle-tile chronicle-tile--used">
                    <div class="chronicle-tile__stamp" aria-hidden="true">TOP</div>
                    <div class="chronicle-tile__label">MOST USED</div>
                    <div class="chronicle-tile__value chronicle-tile__value--name">${stats.most_used_app ? App.escapeHtml(stats.most_used_app) : '--'}</div>
                </div>
            </div>
        `;
    },

    renderWeekly(weekly) {
        setTimeout(() => this.renderWeeklyChart(weekly), 0);
        return `
            <div class="chronicle-map-strip chronicle-map-strip--weekly" aria-hidden="true">
                <span>mon</span>
                <span>wed</span>
                <span>sun</span>
            </div>
            <div class="chronicle-grid chronicle-grid--weekly">
                <div class="chronicle-tile chronicle-tile--average">
                    <div class="chronicle-tile__stamp" aria-hidden="true">AVG</div>
                    <div class="chronicle-tile__label">DAILY AVERAGE</div>
                    <div class="chronicle-tile__value">${App.formatTime(weekly.daily_average)}</div>
                </div>
                <div class="chronicle-tile chronicle-tile--total">
                    <div class="chronicle-tile__stamp" aria-hidden="true">SUM</div>
                    <div class="chronicle-tile__label">WEEKLY TOTAL</div>
                    <div class="chronicle-tile__value">${App.formatTime(weekly.weekly_total)}</div>
                </div>
                <div class="chronicle-tile chronicle-tile--shortest">
                    <div class="chronicle-tile__stamp" aria-hidden="true">LOW</div>
                    <div class="chronicle-tile__label">SHORTEST DAY</div>
                    <div class="chronicle-tile__value">${App.formatTime(weekly.shortest_day)}</div>
                </div>
                <div class="chronicle-tile chronicle-tile--longest">
                    <div class="chronicle-tile__stamp" aria-hidden="true">HIGH</div>
                    <div class="chronicle-tile__label">LONGEST DAY</div>
                    <div class="chronicle-tile__value">${App.formatTime(weekly.longest_day)}</div>
                </div>
            </div>

            <div class="chronicle-chart chronicle-chart--ledger">
                <div class="chronicle-chart__titlebar">
                    <h3>DAILY BREAKDOWN</h3>
                    <span>7 day log</span>
                </div>
                <div class="chart-wrapper" style="position: relative;">
                    <canvas id="weeklyStatsChart"></canvas>
                    <span class="effect-quill" data-role="quill" aria-hidden="true">
                        <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="#2b2138" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
                            <path d="M4 20l8-8 5-1 4-7-7 4-1 5-8 8z"/>
                            <path d="M14 10l1 1"/>
                        </svg>
                    </span>
                </div>
            </div>
        `;
    },

    // Less screen time is the good direction, so a drop reads as "down" in green.
    renderCompare(compare) {
        if (!compare) return '';
        setTimeout(() => this.renderCompareChart(compare), 0);
        const change = Math.abs(compare.change_minutes) < 0.5 ? 0 : compare.change_minutes;
        const direction = change < 0 ? 'down' : change > 0 ? 'up' : 'flat';
        const verb = direction === 'down' ? 'less' : direction === 'up' ? 'more' : 'the same';
        const amount = direction === 'flat' ? '' : App.formatTime(Math.abs(change));
        const percent = compare.change_percent === null || direction === 'flat'
            ? ''
            : ` (${compare.change_percent > 0 ? '+' : ''}${compare.change_percent}%)`;
        const range = `${App.formatDayShort(compare.this_week.start)}–${App.formatDayShort(compare.this_week.end)}`;
        // Seconds of use round to "0m"; leave those apps out, and call a change
        // under half a minute flat rather than "+0m".
        const rows = compare.apps.filter(app => Math.max(app.this_week, app.last_week) >= 1).map(app => {
            const delta = Math.abs(app.change_minutes) < 0.5 ? 0 : app.change_minutes;
            const cls = delta < 0 ? 'down' : delta > 0 ? 'up' : 'flat';
            const sign = delta > 0 ? '+' : delta < 0 ? '−' : '';
            return `
                <tr>
                    <th scope="row">${App.escapeHtml(app.app_name)}</th>
                    <td>${App.formatTime(app.last_week)}</td>
                    <td>${App.formatTime(app.this_week)}</td>
                    <td class="compare-delta compare-delta--${cls}">${sign}${App.formatTime(Math.abs(delta))}</td>
                </tr>`;
        }).join('');
        return `
            <div class="chronicle-chart chronicle-chart--ledger compare-card">
                <div class="chronicle-chart__titlebar">
                    <h3>VS. THE WEEK BEFORE</h3>
                    <span>${range}</span>
                </div>
                <p class="compare-card__headline compare-card__headline--${direction}">
                    ${direction === 'flat'
                        ? 'Same screen time as the 7 days before.'
                        : `${amount} ${verb} than the 7 days before${percent}.`}
                </p>
                <div class="chart-wrapper" style="position: relative; height: 200px;">
                    <canvas id="compareStatsChart" aria-label="Screen time per day, this week against the week before"></canvas>
                </div>
                ${rows ? `
                    <table class="compare-table">
                        <thead><tr><th scope="col">RESIDENT</th><th scope="col">WEEK BEFORE</th><th scope="col">LAST 7 DAYS</th><th scope="col">CHANGE</th></tr></thead>
                        <tbody>${rows}</tbody>
                    </table>
                ` : ''}
            </div>
        `;
    },

    renderCompareChart(compare) {
        const ctx = document.getElementById('compareStatsChart');
        if (!ctx || !chartsAvailable()) return;
        new Chart(ctx, {
            type: 'bar',
            data: {
                labels: compare.this_week.days.map(d => App.formatDayShort(d.date)),
                datasets: [{
                    label: 'Week before',
                    data: compare.last_week.days.map(d => d.minutes),
                    backgroundColor: 'rgba(43, 33, 56, 0.22)',
                    borderWidth: 0,
                }, {
                    label: 'Last 7 days',
                    data: compare.this_week.days.map(d => d.minutes),
                    backgroundColor: 'rgba(47, 126, 166, 0.55)',
                    borderWidth: 0,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: App.chartAnimation(600),
                plugins: { legend: { labels: { color: App.chartTickColor(), padding: 12 } } },
                scales: {
                    x: { grid: { display: false }, ticks: { color: App.chartTickColor() } },
                    y: { grid: { color: App.chartGridColor() }, ticks: { color: App.chartTickColor(), callback: v => App.formatTime(v) } },
                },
            },
        });
    },

    renderWeeklyChart(weekly) {
        const ctx = document.getElementById('weeklyStatsChart');
        if (!ctx || !chartsAvailable()) return;
        // Re-arm the quill keyframe so it sweeps every time a new chart renders.
        const quill = document.querySelector('[data-role="quill"]');
        if (quill && !App.prefersReducedMotion()) {
            quill.style.animation = 'none';
            void quill.offsetWidth;
            quill.style.animation = '';
        }
        new Chart(ctx, {
            type: 'bar',
            data: {
                labels: weekly.days.map(d => App.formatDayShort(d.date)),
                datasets: [{
                    label: 'Screen Time',
                    data: weekly.days.map(d => d.minutes),
                    backgroundColor: 'rgba(47, 126, 166, 0.35)',
                    borderColor: '#2f7ea6',
                    borderWidth: 0,
                    borderRadius: 0,
                    hoverBackgroundColor: 'rgba(47, 126, 166, 0.6)',
                }, {
                    label: 'Average',
                    data: weekly.days.map(() => weekly.daily_average),
                    type: 'line',
                    borderColor: '#e0708f',
                    borderWidth: 2,
                    borderDash: [5, 5],
                    pointRadius: 0,
                    fill: false,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: App.chartAnimation(760),
                plugins: {
                    legend: {
                        labels: { color: App.chartTickColor(), padding: 16 },
                    },
                },
                scales: {
                    x: { grid: { display: false }, ticks: { color: App.chartTickColor() } },
                    y: { grid: { color: App.chartGridColor() }, ticks: { color: App.chartTickColor(), callback: v => App.formatTime(v) } },
                },
            },
        });
    },
};
