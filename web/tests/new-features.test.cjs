const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function appStub(fixtures) {
    return {
        currentDate: '2026-12-05',
        currentTab: '',
        backToIsleButton: () => '',
        formatDate: value => value,
        getWeekStart: () => '2026-11-30',
        formatDayShort: value => value.slice(5),
        formatTime: minutes => `${minutes}m`,
        chartAnimation: () => false,
        chartTickColor: () => '#000',
        chartGridColor: () => '#000',
        escapeHtml: value => String(value ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'),
        escapeAttr(value) { return this.escapeHtml(value); },
        inlineArg: value => JSON.stringify(value),
        appColor: () => '#5b8fb9',
        api(route) {
            if (!(route in fixtures)) return Promise.reject(new Error(`no fixture for ${route}`));
            return Promise.resolve(fixtures[route]);
        },
    };
}

function load(file, name, fixtures, { cloud = false } = {}) {
    const context = {
        console,
        document: { querySelectorAll: () => [] },
        App: appStub(fixtures),
        Auth: { configured: () => cloud },
        Intl: { supportedValuesOf: () => ['Europe/Paris', 'America/New_York'] },
        destroyCharts() {},
        chartsAvailable: () => false,
        setTimeout() {},
        setInterval() { return 1; },
        clearInterval() {},
        toLocalDateString: () => '2026-12-05',
    };
    context.window = context;
    vm.createContext(context);
    vm.runInContext(`${fs.readFileSync(path.join(__dirname, `../js/${file}`), 'utf8')}\nglobalThis.${name} = ${name};`, context);
    return context[name];
}

const BASE = {
    '/api/blocks': [
        { app_name: 'YouTube', block_type: 'blocked', daily_limit_minutes: null, schedule_days: '01234', schedule_start: 540, schedule_end: 1020 },
    ],
    '/api/settings': { whitelist_mode: '0', wake_time: '06:30', bedtime_lock: '1' },
    '/api/categories': [{ category: 'Social', app_name: 'Instagram' }],
    '/api/category-blocks': [{ category_name: 'Social', schedule_days: '56', schedule_start: null, schedule_end: null }],
};

test('schedule labels', () => {
    const Blocker = load('blocker.js', 'Blocker', {});
    assert.equal(Blocker.describeSchedule('01234', 540, 1020), 'Weekdays 09:00–17:00');
    assert.equal(Blocker.describeSchedule('56', null, null), 'Weekends');
    assert.equal(Blocker.describeSchedule('024', 1320, 120), 'Mon, Wed, Fri 22:00–02:00');
    assert.equal(Blocker.describeSchedule(null, null, null), '');
});

test('rule board shows schedules, an active pause and the bedtime lock', async () => {
    const Blocker = load('blocker.js', 'Blocker', {
        ...BASE,
        '/api/pause': { state: 'active', id: 3, ends_at: 1765000000, minutes: 15, reason: 'tutorial <video>' },
        '/api/status': { bedtime_lock_active: true },
    });
    const node = { innerHTML: '' };
    await Blocker.render(node);
    assert.match(node.innerHTML, /BLOCKING PAUSED/);
    assert.match(node.innerHTML, /RESUME NOW/);
    assert.match(node.innerHTML, /tutorial &lt;video&gt;/);
    assert.match(node.innerHTML, /Weekdays 09:00–17:00/);
    assert.match(node.innerHTML, /BLOCKED · Weekends/);
    assert.match(node.innerHTML, /BEDTIME LOCK/);
});

test('rule board in the cloud has no pause panel', async () => {
    const Blocker = load('blocker.js', 'Blocker', BASE, { cloud: true });
    const node = { innerHTML: '' };
    await Blocker.render(node);
    assert.doesNotMatch(node.innerHTML, /PAUSE BLOCKING/);
});

test('weekly chronicle compares against the week before', async () => {
    const Stats = load('stats.js', 'Stats', {
        '/api/stats/daily?date=2026-12-05': { total_minutes: 0, pickups_count: 0 },
        '/api/stats/weekly?week_start=2026-11-30': { days: [], daily_average: 0, weekly_total: 0, shortest_day: 0, longest_day: 0 },
        '/api/stats/compare?end=2026-12-05': {
            this_week: { start: '2026-11-29', end: '2026-12-05', total_minutes: 300, days: [] },
            last_week: { start: '2026-11-22', end: '2026-11-28', total_minutes: 400, days: [] },
            change_minutes: -100,
            change_percent: -25,
            apps: [{ app_name: 'Slack', this_week: 100, last_week: 160, change_minutes: -60 }],
        },
    });
    Stats.view = 'weekly';
    const node = { innerHTML: '' };
    await Stats.render(node);
    assert.match(node.innerHTML, /100m less than the 7 days before \(-25%\)/);
    assert.match(node.innerHTML, /compare-delta--down/);
});

test('study shows restore locally, devices and time zone in the cloud', async () => {
    const local = load('settings.js', 'Settings', { '/api/settings': {}, '/api/categories': [] });
    const localNode = { innerHTML: '' };
    await local.render(localNode);
    assert.match(localNode.innerHTML, /RESTORE FROM ARCHIVE/);
    assert.doesNotMatch(localNode.innerHTML, /study-section--devices/);

    const cloud = load('settings.js', 'Settings', {
        '/api/settings': { timezone: 'Europe/Paris', timezone_source: 'manual' },
        '/api/categories': [],
        '/v1/devices': [{ id: 'abc', device_name: 'Work Mac', agent_version: '0.2.0', last_sync_at: null }],
    }, { cloud: true });
    const cloudNode = { innerHTML: '' };
    await cloud.render(cloudNode);
    assert.match(cloudNode.innerHTML, /Work Mac/);
    assert.match(cloudNode.innerHTML, /REVOKE/);
    assert.match(cloudNode.innerHTML, /<option value="Europe\/Paris" selected>/);
    assert.doesNotMatch(cloudNode.innerHTML, /RESTORE FROM ARCHIVE/);
    const markers = [...cloudNode.innerHTML.matchAll(/study-section__marker">(\d+)</g)].map(m => m[1]);
    assert.deepEqual(markers, markers.map((_, i) => String(i + 1).padStart(2, '0')));
});
